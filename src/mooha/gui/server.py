"""The window, or a page in the browser where windows are not supported, and the server behind it. Each request has its own thread."""
import json, os
from contextlib import suppress
from hmac import compare_digest
from pathlib import Path
from queue import SimpleQueue
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Thread
from time import sleep

from mooha import Problem, Stopped, core, require
from mooha.model import list_models

PAGES = {"index.html": "text/html", "style.css": "text/css", "app.js": "text/javascript", "icon.svg": "image/svg+xml", "sv.json": "application/json"}
# A new password each time MooHa starts. Only the address that MooHa opens has it, never a page that the server gives out. Without it, any program that
# reaches the server, even one in the sandbox, could make an agent that runs commands on the computer, and answer its questions too.
KEY = os.urandom(32).hex()
asked: dict[str, SimpleQueue] = {}  # where the user's answer to a question goes, by the id of the chat

# The functions that the window can call. The arguments arrive as JSON.
def get_all() -> dict:
    """All agents, an empty agent to start from, and saved chats with the latest one first."""
    agents, chats = {path.stem: core.load_agent(path) for path in sorted((core.HOME / "agents").glob("*.toml"))}, []
    for file in os.scandir(core.HOME / "chats") if (core.HOME / "chats").is_dir() else ():
        with suppress(OSError, ValueError, TypeError):  # a broken file should not hide the others
            if file.name.endswith(".json"):
                chats.append((changed := file.stat().st_mtime_ns, file.name[:-5], core.load_title(file.path, changed)))
    return {"agents": [{"id": id} | core.switches(agent) | vars(agent) for id, agent in agents.items()], "blank": core.BLANK | {"can_change": False, "can_browse": False},
            "chats": [{"id": id, "title": title} for _, id, title in sorted(chats, reverse=True)]}

def get_log(id: str) -> list[dict]:
    """The latest part of the chat's log: what the model got and answered, what the tools did and how long everything took."""
    file = core.find("chats", id).with_suffix(".jsonl")
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()[-200:]] if file.exists() else []

def save_agent(**given) -> str:
    with core.changing:
        return core.save_agent(**given)

def stop(id: str) -> None:  # what has been written so far is saved
    if id in core.running:
        core.running[id].stop()

def decide(id: str, choice: str) -> None:
    """Answer a question from an agent: "yes", "no" or "always"."""
    if id in asked:
        asked.pop(id).put(choice)

ACTIONS = {"list_models": list_models, "get_all": get_all, "get_chat": core.load_chat, "get_log": get_log, "save_agent": save_agent,
           "send": core.send, "delete": core.delete, "stop": stop, "decide": decide, "undo": core.undo_changes}

def explain(error: Exception) -> str:
    return str(error) if isinstance(error, Problem) else "Something is wrong with the request."

class Request(StreamRequestHandler):  # http.server would take longer to load than all of MooHa
    def handle(self):
        with suppress(Stopped):
            try:
                self.serve()
            except Exception as error:
                self.respond(json.dumps(explain(error)).encode(), status="400 Bad Request")

    def serve(self) -> None:
        method, path, _ = self.rfile.readline().decode("latin-1").split()
        headers = {}
        while line := self.rfile.readline().decode("latin-1").strip():
            name, _, value = line.partition(":")
            headers[name.lower()] = value.strip()
        body = self.rfile.read(int(headers.get("content-length", 0)))
        # Only requests to this computer are let in, not from other websites.
        require(headers["host"].rpartition(":")[0] in ("localhost", "127.0.0.1"), "Open MooHa through localhost.")
        if method == "GET":
            kind = PAGES[name := path[1:] or "index.html"]  # nothing else is ever opened
            return self.respond((Path(__file__).parent / name).read_bytes(), kind)
        # Another website cannot send JSON here without the browser asking first.
        require(method == "POST" and headers["content-type"] == "application/json", "Send JSON.")
        require(compare_digest(headers.get("x-mooha-key", ""), KEY), "This page is not connected to MooHa. Use the address that MooHa opened or showed when it started.")
        action, given = path.removeprefix("/api/"), json.loads(body)
        self.answer(**given) if action == "answer" else self.respond(json.dumps(ACTIONS[action](**given)).encode())

    def write(self, data: bytes) -> None:
        try:
            self.wfile.write(data)
        except OSError:  # the window was closed, so nobody is waiting for the rest
            raise Stopped

    def respond(self, content: bytes, kind: str = "application/json", status: str = "200 OK") -> None:
        # no-cache makes changes visible when the page is reloaded.
        self.write(f"HTTP/1.0 {status}\r\nContent-Type: {kind}\r\nCache-Control: no-cache\r\n\r\n".encode() + content)

    def answer(self, id: str, agent_id: str, team: list[str] | None = None) -> None:
        """Let an agent reply, and lead a team if there is one. Writes one JSON line per event: "text", "step" and "ask", and finally "entry" or "error".
        A step that is a task for a subagent is followed by the events of the subagent, and then "done"."""
        def emit(event):
            self.write(json.dumps(event).encode() + b"\n")
        def confirm(rule, detail):
            choice = asked[id] = SimpleQueue()
            emit({"ask": rule, "detail": detail})
            with core.running[id].stoppable(lambda: choice.put("no")):
                return choice.get()
        def watch():
            with suppress(OSError):
                self.connection.recv(1)  # nothing more is sent, so this waits until the window is closed
            last or stop(id)
        last = {}
        self.respond(b"", "application/x-ndjson")
        Thread(target=watch, daemon=True).start()
        try:
            last["entry"] = core.answer(id, agent_id, emit, confirm, team)
        except Exception as error:
            last["error"] = explain(error)
        emit(last)

class Server(ThreadingTCPServer):
    allow_reuse_address, daemon_threads, request_queue_size = os.name != "nt", True, 50

def open_server() -> Server:
    """On the same port every time if possible, otherwise on any free one."""
    try:
        return Server(("127.0.0.1", 8765), Request)
    except OSError:
        return Server(("127.0.0.1", 0), Request)

class Api:  # what the page can ask the window for, through window.pywebview.api
    def pick_folder(self) -> str | None:
        import webview
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        return (webview.windows[0].create_file_dialog(kind) or [None])[0]

def main() -> None:
    server = open_server()
    url = f"http://127.0.0.1:{server.server_address[1]}/#key={KEY}"  # what comes after # is never sent to a server
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        import webview
    except ImportError:
        import webbrowser
        print(f"MooHa is running at {url}. Press Ctrl+C to quit.")
        webbrowser.open(url)
        with suppress(KeyboardInterrupt):
            while True:
                sleep(1)
        return
    webview.create_window("MooHa", url, width=1200, height=800, min_size=(420, 500), text_select=True, js_api=Api())
    # private_mode=False makes the window remember which agents are selected.
    webview.start(private_mode=False, storage_path=str(core.HOME / "webview"))
