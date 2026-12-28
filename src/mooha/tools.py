"""The tools that an agent can use. They only reach the agent's folder and the chat's own notes, see bench.py."""
import os
from collections import namedtuple
from functools import lru_cache
from pathlib import Path

from mooha import Problem, documents, require

MAX_ENTRIES, MAX_BYTES = 200, 10_000_000
SKIPPED = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build"}  # not searched
# The function takes the workbench and then the arguments. The label is shown in the chat. The tool needs that the agent has a "folder",
# or that the user has turned on "can_change" or "can_browse" in its settings.
Tool = namedtuple("Tool", "function label parameters description needs", defaults=[""])
TOOLS: dict[str, Tool] = {}

def tool(label: str, needs: str = "", **properties):
    """Turn a function into a tool. Its docstring is the description that the model gets."""
    required = [name for name, about in properties.items() if "default" not in about]
    def add(function):
        TOOLS[function.__name__] = Tool(function, label, {"type": "object", "properties": properties, "required": required}, function.__doc__, needs)
        return function
    return add

def text(description: str, **more) -> dict:
    return {"type": "string", "description": description} | more

FILE, FOLDER = text("Path inside the folder, for example src/main.py"), text("Subfolder. Leave out for the whole folder.", default=".")

def decode(data: bytes) -> tuple[str, str]:
    """The text in a file and how it is encoded."""
    require(b"\0" not in data, "The file does not contain text.")
    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        return data.decode(encoding), encoding
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252"  # common in older Windows files

def load(path: str | Path, changed: int = 0) -> bytes:
    """What is in a file, or the text in a document such as a PDF."""
    if os.path.splitext(path)[1].lower() in documents.KINDS:
        return documents.text_in(Path(path), changed or os.stat(path).st_mtime_ns).encode()
    with open(path, "rb", 0) as file:
        require(os.fstat(file.fileno()).st_size <= MAX_BYTES, "The file is too large.")
        return file.read()

@tool("Looked in {path}", "folder", path=FOLDER)
def list_files(bench, path="."):
    """List the files and subfolders in a folder."""
    folder = bench.resolve(path)
    require(folder.is_dir(), "The folder does not exist.")
    names = [entry.name + "/" * entry.is_dir() for entry in sorted(os.scandir(folder), key=lambda entry: (entry.is_file(), entry.name.lower()))]
    return "\n".join(names[:MAX_ENTRIES] + ["[More are not shown]"] * (len(names) > MAX_ENTRIES)) or "[The folder is empty]"

@tool("Read {path}", path=FILE, start_line={"type": "integer", "description": "The first line to read", "default": 1})
def read_file(bench, path, start_line=1):
    """Read a file, one part at a time. Works for text, PDF, Word, PowerPoint and OpenDocument."""
    file, limit, shown = bench.resolve(path), bench.limit, []
    require(file.is_file(), "The file does not exist. Use list_files to see what there is.")
    lines = decode(load(file))[0].splitlines()
    first = end = max(start_line, 1) - 1
    require(first < max(len(lines), 1), f"The file only has {len(lines)} lines.")
    while end < len(lines) and (end == first or limit >= len(lines[end])):
        shown.append(lines[end][:limit] + (" [the line is cut off]" if len(lines[end]) > limit else ""))
        limit -= len(shown[-1]) + 1
        end += 1
    more = [f"[Lines {first + 1} to {end} of {len(lines)}. Continue with start_line={end + 1}.]"] if end < len(lines) else []
    return "\n".join(shown + more) or "[The file is empty]"

def files_in(folder: str | Path, shown: str = ""):
    """All files in a folder and its subfolders: the path, the name that the model sees and facts such as when it changed.
    Links are not followed, because they may lead out of the folder."""
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        return  # a locked folder should not stop the search
    for entry in entries:
        if entry.is_file(follow_symlinks=False):
            yield entry.path, shown + entry.name, entry.stat(follow_symlinks=False)
        elif entry.is_dir(follow_symlinks=False) and entry.name not in SKIPPED:
            yield from files_in(entry.path, f"{shown}{entry.name}/")

def lowered(path: str, changed: int, size: int) -> bytes:
    """What is in a file, in lower case, or nothing if it is not text."""
    try:
        data = load(path, changed)
    except (OSError, Problem):
        return b""
    return b"" if b"\0" in data else data.lower()

remembered = lru_cache(10_000)(lowered)  # a new size or time of change reads the file again

@tool("Searched for {query}", query=text("The exact text to look for"), path=FOLDER)
def search_files(bench, query, path="."):
    """Search the names and contents of files and documents, including subfolders. Upper and lower case do not matter."""
    start, wanted, found, shown = bench.resolve(path), query.lower(), [], Path(path).as_posix()
    require(start.exists() and wanted, "Give a text to search for, and a file or folder that exists.")
    quick = wanted.encode() if wanted.isascii() else b""  # comparing bytes rules out almost all files before they are decoded
    for file, name, about in [(start, shown, start.stat())] if start.is_file() else files_in(start, "" if shown == "." else f"{shown}/"):
        found += [name] if wanted in name.lower() else []
        data = (remembered if about.st_size < 20_000 else lowered)(file, about.st_mtime_ns, about.st_size)  # at most 200 MB is remembered
        if data and quick in data:
            lines = enumerate(decode(load(file, about.st_mtime_ns))[0].splitlines(), 1)
            found += [f"{name}:{number}: {line.strip()[:200]}" for number, line in lines if wanted in line.lower()]
        if len(found) > MAX_ENTRIES:
            return "\n".join([*found[:MAX_ENTRIES], "[More are not shown. Search for something more specific.]"])
    return "\n".join(found) or "[No matches]"

@tool("Made a plan:\n{steps}", steps={"type": "array", "items": {"type": "string"}, "description": "The steps in order"})
def make_plan(bench, steps):
    """Write a plan before you start on something that takes several steps. It replaces any earlier plan."""
    require(isinstance(steps, list) and steps, "Give the steps as a list of texts.")
    bench.note("plan.md", "".join(f"- [ ] {' '.join(str(step).split())}\n" for step in steps), "w")
    return "The plan is saved. Do one step at a time and tick it off with finish_step."

@tool("Finished a step: {result}", result=text("What was done, and how you know that it works"))
def finish_step(bench, result):
    """Tick off the next step in the plan. Only do this when the step is really done."""
    plan, truth = bench.recall("plan.md"), ""
    if bench.agent.folder and not bench.written and not bench.can("can_change"):  # models may claim that they have changed files even when they cannot
        truth = "No files have been changed, because you can only read them." + " If they have to be changed, use delegate to give that to an agent that can." * ("delegate" in bench.tools)
    require("- [ ] " in plan or truth, "The plan has no steps left.")
    require("- [ ] " in plan, truth)
    return bench.note("plan.md", plan.replace("- [ ] ", "- [x] ", 1), "w") + f"\n[{truth}]" * bool(truth)

@tool("Noted: {note}", note=text("A short note"))
def remember(bench, note):
    """Save something you need to remember later. The notes remain when older parts of the chat have been cleared."""
    return bench.note("notes.md", f"- {' '.join(note.split())}\n")

def fit(new: str, old: str) -> str:
    """The same line endings in the new text as in the old one."""
    new = new.replace("\r\n", "\n")
    return new.replace("\n", "\r\n") if "\r\n" in old else new

@tool("Wrote {path}", "can_change", path=FILE, content=text("The entire contents of the file"))
def write_file(bench, path, content):
    """Create a text file, or replace everything in it. Prefer edit_file for changing a file that exists."""
    return bench.write(path, lambda old: fit(content, old))

@tool("Changed {path}", "can_change", path=FILE, old_text=text("The text to remove, exactly as in the file"), new_text=text("The text to put there instead"))
def edit_file(bench, path, old_text, new_text):
    """Replace a part of a text file."""
    def change(old):
        wanted = fit(old_text, old)
        places = old.count(wanted) if wanted else 0
        require(places == 1, f"old_text is in {places} places in the file, but must be in exactly one. Read the file and include more lines.")
        return old.replace(wanted, fit(new_text, old))
    return bench.write(path, change)

@tool("Ran {command}", "can_change", command=text("The command, for example python -m pytest"))
def run_command(bench, command):
    """Run a command in the folder, for example to test code. It cannot take input."""
    if bench.agent.sandbox:
        bench.ask(f"{'online' if bench.agent.network else 'run'} {command}", command)
    return bench.execute(command)

@tool("Searched the web for {query}", "can_browse", query=text("What to search for"))
def search_web(bench, query):
    """Search the web. Read the best results with fetch_url before you answer."""
    from mooha import web  # takes time to load, so it waits until it is needed
    return web.search(bench, query)

@tool("Read {url}", "can_browse", url=text("The full address, starting with https://"),
      links={"type": "boolean", "description": "Also show where the links on the page lead", "default": False})
def fetch_url(bench, url, links=False):
    """Read a web page or a PDF on the web."""
    from mooha import web
    return web.read(bench, url, links)
