"""Client for the Language Server Protocol, which knows what the names in the code refer to and which errors the code has."""
import asyncio
import json
import os
import re
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote, unquote

from mooha import require, rpc
from mooha.tools import FILE, MAX_ENTRIES, files_in, read, text, tool

PYTHON, SCRIPT = "pyright-langserver --stdio", "tsc --lsp --stdio"
LANGUAGES = {  # the name of the language and the program that knows it. Those for Python and TypeScript are in the sandbox from the start.
    ".py": ("python", PYTHON), ".pyi": ("python", PYTHON), ".js": ("javascript", SCRIPT), ".mjs": ("javascript", SCRIPT), ".jsx": ("javascriptreact", SCRIPT),
    ".ts": ("typescript", SCRIPT), ".mts": ("typescript", SCRIPT), ".tsx": ("typescriptreact", SCRIPT), ".go": ("go", "gopls"), ".rs": ("rust", "rust-analyzer"),
    ".c": ("c", "clangd"), ".h": ("c", "clangd"), ".cpp": ("cpp", "clangd"), ".hpp": ("cpp", "clangd")}  # fmt: skip

class Server(rpc.Connection):
    options = {"read_only": True}  # looking at code must never change it
    seconds = 30

    def send(self, **message) -> None:
        data = json.dumps({"jsonrpc": "2.0", **message}).encode()
        self.process.stdin.write(b"Content-Length: %d\r\n\r\n%s" % (len(data), data))

    async def messages(self):
        with suppress(asyncio.IncompleteReadError):  # the server has stopped
            while head := await self.process.stdout.readuntil(b"\r\n\r\n"):
                yield json.loads(await self.process.stdout.readexactly(int(re.search(rb"Content-Length: (\d+)", head)[1])))

    async def respond(self, method: str, params: dict):
        return [None] * len(params["items"]) if "items" in params else None  # no settings, and yes to everything else

    async def begin(self, folder: Path) -> None:
        self.folder, self.root, self.known = folder, "file:///work" if self.container else folder.as_uri(), {}
        able = {"workspace": {"didChangeWatchedFiles": {"dynamicRegistration": True}, "configuration": True, "workspaceFolders": True},
                "textDocument": {"diagnostic": {}, "hover": {"contentFormat": ["plaintext"]}}}  # fmt: skip
        await self.ask("initialize", processId=None, rootUri=self.root, capabilities=able, workspaceFolders=[{"uri": self.root, "name": folder.name}])
        self.send(method="initialized", params={})

    def refresh(self) -> None:
        """Tell the server which files have changed since the last time, whoever changed them."""
        now = {name: os.stat(path).st_mtime_ns for path, name in files_in(self.folder) if os.path.splitext(name)[1] in LANGUAGES}
        changes = [{"uri": f"{self.root}/{quote(name)}", "type": 1 if name not in self.known else 2 if name in now else 3}
                   for name in {name for name, _ in now.items() ^ self.known.items()}]  # fmt: skip
        self.known = now
        self.send(method="workspace/didChangeWatchedFiles", params={"changes": changes})

    def place(self, found: dict) -> tuple[str, int]:
        """The file as the agent knows it, and the line."""
        path, root = unquote(found["uri"]), unquote(self.root) + "/"  # Windows writes the letter of the drive in different ways
        return path[len(root) :] if path.lower().startswith(root.lower()) else path, found["range"]["start"]["line"] + 1

class Document:
    """A file that is open in the language server, with a text that may differ from the one on disk."""
    def __init__(self, bench, path: str, text: str):
        self.bench, self.name, self.text = bench, bench.resolve(path).relative_to(bench.folder).as_posix(), text

    async def __aenter__(self):
        language, command = LANGUAGES.get(Path(self.name).suffix, ("", ""))
        require(command, "There is no language server for this kind of file. Use search_files instead.")
        self.server = await rpc.connect(Server, command, self.bench.folder, await self.bench.place(command))
        self.about = {"uri": f"{self.server.root}/{quote(self.name)}"}
        self.server.refresh()
        self.server.send(method="textDocument/didOpen", params={"textDocument": self.about | {"languageId": language, "version": 1, "text": self.text}})
        return self

    async def __aexit__(self, *_):
        self.server.send(method="textDocument/didClose", params={"textDocument": self.about})

    async def errors(self) -> list[dict]:
        found = await self.server.ask("textDocument/diagnostic", textDocument=self.about)
        return [error for error in found.get("items", []) if error.get("severity") == 1]

async def new_errors(bench, path: str, old: str, new: str) -> str:
    """The errors that a change has caused in a file, or an empty text if there are none or no language server knows the file."""
    if Path(path).suffix not in LANGUAGES:
        return ""
    try:
        async with Document(bench, path, old) as document:
            before = {error["message"] for error in await document.errors()}
            document.server.send(method="textDocument/didChange", params={"textDocument": document.about | {"version": 2}, "contentChanges": [{"text": new}]})
            errors = [error for error in await document.errors() if error["message"] not in before]
    except Exception as error:  # the file is already saved, so this must not look like a failure
        return f"\n[Not checked for errors: {error}]"
    lines = [f"{path}:{error['range']['start']['line'] + 1}: {' '.join(error['message'].split())}" for error in errors[:20]]
    return "\n".join(["\nThe change causes these errors. Fix them if they are real:", *lines]) if lines else ""

@tool("Looked up {name}", path=FILE, line={"type": "integer", "description": "The line where the name is"}, name=text("The name, exactly as in the code"))
async def look_up(bench, path, line, name):
    """Find out what a name in the code is, where it is defined and everywhere it is used. More exact than search_files."""
    code, whole = read(bench.resolve(path)), re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
    lines = code.splitlines()
    places = [(abs(number - line), number, found.start()) for number, content in enumerate(lines, 1) if (found := whole.search(content))]
    require(places, f"{path} does not contain the name {name}.")
    _, number, column = min(places)  # models often count lines wrong, so the nearest one is used
    async with Document(bench, path, code) as document:
        where = {"textDocument": document.about, "position": {"line": number - 1, "character": len(lines[number - 1][:column].encode("utf-16-le")) // 2}}
        about = await document.server.ask("textDocument/hover", **where)
        defined = await document.server.ask("textDocument/definition", **where)
        used = await document.server.ask("textDocument/references", **where, context={"includeDeclaration": False})
        parts, files = [about["contents"]["value"] if about else "The language server does not know this name."], {}
        for title, found in ("Defined", defined), ("Used", used):
            shown = []
            for file, start in sorted(map(document.server.place, found if isinstance(found, list) else [found] if found else []))[:MAX_ENTRIES]:
                if file not in files:
                    files[file] = [] if file.startswith("file:") else read(bench.resolve(file)).splitlines()
                shown.append(f"{file}:{start}: {files[file][start - 1].strip()[:200] if start <= len(files[file]) else ''}")
            shown = [line for line in shown if line not in parts]  # some servers also count the definition as a use
            parts += [f"\n{title}:", *shown] if shown else []
    return "\n".join(parts)
