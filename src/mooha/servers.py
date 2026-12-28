"""The programs that agents get help from: MCP servers, which offer tools, and language servers, which know what the names in the code
refer to and which errors the code has. They and code editors all speak JSON-RPC."""
import json, os, re
from contextlib import suppress
from functools import partial
from itertools import count
from queue import Empty, SimpleQueue
from threading import Thread
from urllib.parse import quote, unquote

from mooha import Problem, __version__, require, sandbox
from mooha.tools import FILE, MAX_ENTRIES, Tool, decode, files_in, load, text, tool

ABOUT = {"name": "MooHa", "version": __version__}  # how MooHa presents itself
running: dict[tuple, "Server"] = {}  # the servers keep running between replies, because they take time to start

class Connection:
    def __init__(self, input, output, gone: str):
        self.input, self.output, self.gone, self.open, self.ids, self.waiting = input, output, gone, True, count(1), {}

    def send(self, **message) -> None:
        with suppress(OSError, ValueError):  # if the other program is gone, listen finds out
            self.output.write(self.pack(json.dumps({"jsonrpc": "2.0", **message}).encode()))
            self.output.flush()

    def pack(self, data: bytes) -> bytes:
        return data + b"\n"  # one message per line

    def messages(self):
        return (json.loads(line) for line in self.input if line.lstrip().startswith(b"{"))  # anything else is output that should not be there

    def ask(self, bench, method: str, seconds: int | None = sandbox.SECONDS, **params):
        id, answer = next(self.ids), SimpleQueue()
        self.waiting[id] = answer.put
        try:
            require(self.open, self.gone)
            self.send(id=id, method=method, params=params)
            with bench.stoppable(lambda: answer.put({})):
                message = answer.get(timeout=seconds)
            require("error" not in message, message.get("error", {}).get("message", "Unknown error"))
            return message.get("result")
        except Empty:
            raise Problem(f"{method} was not answered in time.")
        finally:
            del self.waiting[id]

    def listen(self) -> None:
        for message in self.messages():
            if "method" in message:
                self.receive(message)
            elif message.get("id") in self.waiting:
                self.waiting[message["id"]](message)
        self.open = False
        for answer in [*self.waiting.values()]:
            answer({"error": {"message": self.gone}})

    def receive(self, message: dict) -> None:
        """A question from the other program. Servers get no settings, and yes to everything else."""
        if "id" in message:
            items = (message.get("params") or {}).get("items")
            self.send(id=message["id"], result=[None] * len(items) if items else {})

class Server(Connection):
    def __init__(self, command: str, bench, image: str):
        self.program, self.folder = sandbox.Program(command, bench.folder, image, stderr=sandbox.DEVNULL, **self.options), bench.folder
        place = f"in the sandbox {image}" if image else "on the computer"
        super().__init__(self.program.process.stdout, self.program.process.stdin, f"{command.split()[0]} has stopped. Check that it is installed {place}.")
        Thread(target=self.listen, daemon=True).start()
        try:
            self.begin(partial(self.ask, bench))
        except BaseException:
            self.program.stop()
            raise

def connect(kind: type[Server], command: str, bench, image: str) -> Server:
    key = kind, command, bench.folder, image
    if key not in running or not running[key].open:
        if image:
            sandbox.run("true", bench.folder, image, bench)  # gets the image if it is missing
        elif kind is LanguageServer:
            bench.ask(sandbox.OUTSIDE + command, command)
        running[key] = kind(command, bench, image)
    return running[key]

class ToolServer(Server):
    options = {"network": True}  # npx and uvx download the server, and many servers are there to reach something on the internet

    def begin(self, ask) -> None:
        server, cursor, self.tools = ask("initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo=ABOUT)["serverInfo"]["name"], {}, {}
        self.send(method="notifications/initialized")
        while cursor is not None:
            page = ask("tools/list", **cursor)
            for spec in page["tools"]:  # the name of the server comes first, so that two servers can have tools with the same name
                name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{server}__{spec['name']}")[:64]
                self.tools[name] = Tool(partial(self.use, name, spec["name"]), f"Used {name}", spec["inputSchema"], spec.get("description") or "", "can_change")
            cursor = {"cursor": page["nextCursor"]} if page.get("nextCursor") else None

    def use(self, name: str, original: str, bench, /, **given) -> str:  # / because the arguments may have the same names
        bench.ask(f"use {name}", json.dumps(given, ensure_ascii=False, indent=2))
        result = self.ask(bench, "tools/call", name=original, arguments=given)
        found = "\n".join(part.get("text") or part.get("resource", {}).get("text") or f"[{part['type']}]" for part in result["content"])
        require(not result.get("isError"), found)
        return found

SCRIPT = "tsc --lsp --stdio"
LANGUAGES = {ending: (name, command) for name, command, endings in (  # those for Python and TypeScript are in the sandbox from the start
    ("python", "pyright-langserver --stdio", ".py .pyi"), ("javascript", SCRIPT, ".js .mjs"), ("javascriptreact", SCRIPT, ".jsx"),
    ("typescript", SCRIPT, ".ts .mts"), ("typescriptreact", SCRIPT, ".tsx"), ("go", "gopls", ".go"), ("rust", "rust-analyzer", ".rs"),
    ("c", "clangd", ".c .h"), ("cpp", "clangd", ".cpp .hpp")) for ending in endings.split()}

class LanguageServer(Server):
    options = {"read_only": True}  # looking at code must never change it

    def pack(self, data: bytes) -> bytes:
        return b"Content-Length: %d\r\n\r\n%s" % (len(data), data)

    def messages(self):
        while head := self.input.readline():
            if head.startswith(b"Content-Length"):
                while self.input.readline().strip():  # other headers
                    pass
                yield json.loads(self.input.read(int(head.split()[1])) or "{}")

    def begin(self, ask) -> None:
        self.root, self.known = "file:///work" if self.program.container else self.folder.as_uri(), {}
        able = {"workspace": {"didChangeWatchedFiles": {"dynamicRegistration": True}, "configuration": True, "workspaceFolders": True},
                "textDocument": {"diagnostic": {}, "hover": {"contentFormat": ["plaintext"]}}}
        ask("initialize", processId=None, rootUri=self.root, capabilities=able, workspaceFolders=[{"uri": self.root, "name": self.folder.name}])
        self.send(method="initialized", params={})

    def refresh(self) -> None:
        """Tell the server which files have changed since the last time, whoever changed them."""
        now = {name: about.st_mtime_ns for _, name, about in files_in(self.folder) if os.path.splitext(name)[1] in LANGUAGES}
        changed = {name for name, _ in now.items() ^ self.known.items()}
        changes = [{"uri": f"{self.root}/{quote(name)}", "type": 1 if name not in self.known else 2 if name in now else 3} for name in changed]
        self.known = now
        self.send(method="workspace/didChangeWatchedFiles", params={"changes": changes})

    def place(self, found: dict) -> tuple[str, int]:
        """The file as the agent knows it, and the line."""
        path, root = unquote(found["uri"]), unquote(self.root) + "/"  # Windows writes the letter of the drive in different ways
        return path[len(root) :] if path.lower().startswith(root.lower()) else path, found["range"]["start"]["line"] + 1

def ask_language(bench, path: str, *versions: str, **questions) -> list:
    """Ask a file's language server about versions of the file, which may differ from the one on disk. The server comes first, then the answers."""
    name = bench.resolve(path).relative_to(bench.folder).as_posix()
    language, command = LANGUAGES.get(os.path.splitext(name)[1], ("", ""))
    require(command, "There is no language server for this kind of file. Use search_files instead.")
    server = connect(LanguageServer, command, bench, bench.agent.sandbox)
    server.refresh()
    about, answers = {"uri": f"{server.root}/{quote(name)}"}, [server]
    for content in versions:
        server.send(method="textDocument/didOpen", params={"textDocument": about | {"languageId": language, "version": 1, "text": content}})
        try:
            answers += [server.ask(bench, f"textDocument/{question}", textDocument=about, **more) for question, more in questions.items()]
        finally:
            server.send(method="textDocument/didClose", params={"textDocument": about})
    return answers

def new_errors(bench, path: str, old: str, new: str) -> str:
    """The errors that a change has caused in a file, or an empty text if there are none or no language server knows the file."""
    if os.path.splitext(path)[1] not in LANGUAGES:
        return ""
    try:
        before, after = ([(" ".join(error["message"].split()), error["range"]["start"]["line"] + 1) for error in found.get("items", []) if error.get("severity") == 1]
                         for found in ask_language(bench, path, old, new, diagnostic={})[1:])
    except Exception as error:  # the file is already saved, so this must not look like a failure
        return f"\n[Not checked for errors: {error}]"
    lines = [f"{path}:{line}: {message}" for message, line in after if message not in dict(before)][:20]
    return "\n".join(["\nThe change causes these errors. Fix them if they are real:", *lines]) if lines else ""

@tool("Looked up {name}", "folder", path=FILE, line={"type": "integer", "description": "The line where the name is"}, name=text("The name, exactly as in the code"))
def look_up(bench, path, line, name):
    """Find out what a name in the code is, where it is defined and everywhere it is used. More exact than search_files."""
    def lines_of(path):
        return [] if path.startswith("file:") else decode(load(bench.resolve(path)))[0].splitlines()
    code, whole = lines_of(path), re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
    places = [(abs(number - line), number, found.start()) for number, content in enumerate(code, 1) if (found := whole.search(content))]
    require(places, f"{path} does not contain the name {name}.")
    _, number, column = min(places)  # models often count lines wrong, so the nearest one is used
    where = {"position": {"line": number - 1, "character": len(code[number - 1][:column].encode("utf-16-le")) // 2}}
    server, about, defined, used = ask_language(bench, path, "\n".join(code), hover=where, definition=where, references=where | {"context": {"includeDeclaration": False}})
    parts = [about["contents"]["value"] if about else "The language server does not know this name."]
    for title, found in ("Defined", defined), ("Used", used):
        places = sorted(map(server.place, found if isinstance(found, list) else [found] if found else []))[:MAX_ENTRIES]
        files = {file: lines_of(file) for file, _ in places}
        shown = [f"{file}:{start}: {''.join(files[file][start - 1 : start]).strip()[:200]}" for file, start in places]
        shown = [line for line in shown if line not in parts]  # some servers also count the definition as a use
        parts += [f"\n{title}:", *shown] if shown else []
    return "\n".join(parts)
