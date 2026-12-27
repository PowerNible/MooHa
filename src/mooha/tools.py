"""The tools that an agent can use. They only reach the agent's folder and the chat's own notes, see bench.py."""
import html
import inspect
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mooha import Problem, documents, require, sandbox

MAX_ENTRIES = 200
MAX_BYTES = 10_000_000
SKIPPED = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build"}  # not searched

@dataclass
class Tool:
    function: Callable  # takes the workbench and then the arguments
    label: str  # shown in the chat, with the arguments filled in
    parameters: dict
    description: str
    changes: bool = False  # can change something, so the user decides whether the agent may have the tool

TOOLS: dict[str, Tool] = {}

def tool(label: str, changes: bool = False, **properties):
    """Turn a function into a tool. Its docstring is the description that the model gets."""
    def add(function):
        given = inspect.signature(function).parameters
        required = [name for name in properties if given[name].default is inspect.Parameter.empty]
        parameters = {"type": "object", "properties": properties, "required": required}
        TOOLS[function.__name__] = Tool(function, label, parameters, inspect.getdoc(function), changes)
        return function
    return add

def text(description: str, **more) -> dict:
    return {"type": "string", "description": description, **more}

FILE = text("Path inside the folder, for example src/main.py")
FOLDER = text("Subfolder. Leave out for the whole folder.", default=".")

def load(path: str | Path) -> bytes:
    with open(path, "rb") as file:
        data = file.read(MAX_BYTES + 1)
    return data if len(data) <= MAX_BYTES else b"\0"  # files that are too large do not count as text

def decode(data: bytes) -> tuple[str, str]:
    """The text in a file and how it is encoded."""
    require(b"\0" not in data, "The file is too large or does not contain text.")
    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        return data.decode(encoding), encoding
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252"  # common in older Windows files

def read(file: Path) -> str:
    """The text in a file, which can also be a document such as a PDF."""
    return documents.text_in(file, file.stat().st_mtime_ns) if file.suffix.lower() in documents.KINDS else decode(load(file))[0]

@tool("Looked in {path}", path=FOLDER)
def list_files(bench, path="."):
    """List the files and subfolders in a folder."""
    folder = bench.resolve(path)
    require(folder.is_dir(), "The folder does not exist.")
    entries = sorted(os.scandir(folder), key=lambda entry: (entry.is_file(), entry.name.lower()))
    names = [entry.name + "/" * entry.is_dir() for entry in entries[:MAX_ENTRIES]]
    return "\n".join(names + ["[More are not shown]"] * (len(entries) > MAX_ENTRIES)) or "[The folder is empty]"

@tool("Read {path}", path=FILE, start_line={"type": "integer", "description": "The first line to read", "default": 1})
def read_file(bench, path, start_line=1):
    """Read a file, one part at a time. Works for text, PDF, Word, PowerPoint and OpenDocument."""
    file, limit = bench.resolve(path), bench.limit
    require(file.is_file(), "The file does not exist. Use list_files to see what there is.")
    lines = read(file).splitlines()
    first = end = max(start_line, 1) - 1
    require(first < max(len(lines), 1), f"The file only has {len(lines)} lines.")
    shown, length = [], 0
    while end < len(lines) and (end == first or length + len(lines[end]) <= limit):
        shown.append(lines[end][:limit] + (" [the line is cut off]" if len(lines[end]) > limit else ""))
        length += len(shown[-1]) + 1
        end += 1
    if end < len(lines):
        shown.append(f"[Lines {first + 1} to {end} of {len(lines)}. Continue with start_line={end + 1}.]")
    return "\n".join(shown) or "[The file is empty]"

def files_in(folder: str | Path, shown: str = ""):
    """All files in a folder and its subfolders, and the names that the model sees. Links are not followed, because they may lead out of the folder."""
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        return  # a locked folder should not stop the search
    for entry in entries:
        if entry.is_file(follow_symlinks=False):
            yield entry.path, shown + entry.name
        elif entry.is_dir(follow_symlinks=False) and entry.name not in SKIPPED:
            yield from files_in(entry.path, f"{shown}{entry.name}/")

@tool("Searched for {query}", query=text("The exact text to look for"), path=FOLDER)
def search_files(bench, query, path="."):
    """Search the names and contents of files and documents, including subfolders. Upper and lower case do not matter."""
    start, wanted, found = bench.resolve(path), query.lower(), []
    require(start.exists() and wanted, "Give a text to search for, and a file or folder that exists.")
    shown = Path(path).as_posix()
    for file, name in [(start, shown)] if start.is_file() else files_in(start, "" if shown == "." else f"{shown}/"):
        found += [name] if wanted in name.lower() else []
        try:
            data = read(Path(file)).encode() if os.path.splitext(file)[1].lower() in documents.KINDS else load(file)
        except (OSError, Problem):
            continue
        # The quick comparison of bytes rules out almost all files before they are decoded.
        if b"\0" not in data and (not wanted.isascii() or wanted.encode() in data.lower()):
            lines = enumerate(decode(data)[0].splitlines(), 1)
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
    plan = bench.recall("plan.md")
    require("- [ ] " in plan, "The plan has no steps left.")
    plan = plan.replace("- [ ] ", "- [x] ", 1)
    bench.note("plan.md", plan, "w")
    return plan

@tool("Noted: {note}", note=text("A short note"))
def remember(bench, note):
    """Save something you need to remember later. The notes remain when older parts of the chat have been cleared."""
    bench.note("notes.md", f"- {' '.join(note.split())}\n")
    return "Saved."

def fit(new: str, old: str) -> str:
    """The same line endings in the new text as in the old one."""
    new = new.replace("\r\n", "\n")
    return new.replace("\n", "\r\n") if "\r\n" in old else new

@tool("Wrote {path}", True, path=FILE, content=text("The entire contents of the file"))
async def write_file(bench, path, content):
    """Create a text file, or replace everything in it. Prefer edit_file for changing a file that exists."""
    return await bench.write(path, lambda old: fit(content, old))

@tool("Changed {path}", True, path=FILE, old_text=text("The text to remove, exactly as in the file"), new_text=text("The text to put there instead"))
async def edit_file(bench, path, old_text, new_text):
    """Replace a part of a text file."""
    def change(old):
        wanted = fit(old_text, old)
        places = old.count(wanted) if wanted else 0
        require(places == 1, f"old_text is in {places} places in the file, but must be in exactly one. Read the file and include more lines.")
        return old.replace(wanted, fit(new_text, old))
    return await bench.write(path, change)

@tool("Ran {command}", True, command=text("The command, for example python -m pytest"))
async def run_command(bench, command):
    """Run a command in the folder, for example to test code. It cannot take input."""
    if bench.agent.sandbox:
        await bench.ask(f"run {command}", command)
    output, code = await sandbox.run(command, bench.folder, await bench.place(command))
    return f"{output}\n[{'Stopped, because it took too long or wrote too much' if code is None else f'Exit code {code}'}]"

@tool("Fetched {url}", True, url=text("The full address, starting with https://"))
async def fetch_url(bench, url):
    """Fetch a web page as text."""
    import httpx
    async with httpx.AsyncClient(timeout=30) as web:
        for _ in range(5):
            host = httpx.URL(url).host
            require(host and url.startswith(("http://", "https://")), "Give a full address, for example https://example.com/page.")
            await bench.ask(f"fetch {host}", url)  # asks again if the page redirects to another host
            async with web.stream("GET", url) as response:
                if response.next_request:
                    url = str(response.next_request.url)
                    continue
                data = b""
                async for part in response.aiter_bytes():
                    data += part
                    require(len(data) <= MAX_BYTES, "The page is too large.")
                page = data.decode(response.charset_encoding or "utf-8", errors="replace")
                if "html" in response.headers.get("content-type", ""):
                    page = html.unescape(re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]+>", " ", page))
                    page = re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", page)).strip()
                return page if response.is_success else f"[Status {response.status_code}]\n{page}"
    raise Problem("The address redirects too many times.")
