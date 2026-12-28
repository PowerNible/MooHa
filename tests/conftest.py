import copy, json, threading
from socketserver import StreamRequestHandler, ThreadingTCPServer
from types import SimpleNamespace

import pytest

from mooha import core, servers
from mooha.tools import TOOLS

def use(name, /, **arguments):
    """An answer where the model uses a tool."""
    return [{"index": 0, "id": f"{name}-1", "function": {"name": name, "arguments": json.dumps(arguments)}}]

@pytest.fixture
def model(tmp_path, monkeypatch):
    """A model server that gives the answers in the list, one per question, and saves the questions in seen. An answer has pieces of text,
    tool calls and other events, or is an error with a status. MooHa keeps its files in a new folder."""
    class Server(StreamRequestHandler):
        def handle(self):
            length = 0
            path = self.rfile.readline().split()[1].decode()
            while (line := self.rfile.readline()).strip():
                length = int(line.split()[1]) if line.lower().startswith(b"content-length") else length
            body = json.loads(self.rfile.read(length) or "{}")
            model.seen.append(SimpleNamespace(path=path, messages=body.get("messages"), tools=[tool["function"]["name"] for tool in body.get("tools", [])]))
            answer = model.answers.pop(0)
            if isinstance(answer, tuple):
                return self.wfile.write(f"HTTP/1.1 {answer[0]} X\r\n\r\n{answer[1]}".encode())
            self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
            for piece in [*answer, None]:
                if piece == "wait":  # until the other side hangs up
                    return self.rfile.read(1)
                delta = {"content": piece} if isinstance(piece, str) else {"tool_calls": piece}
                event = piece if isinstance(piece, dict) else {"choices": [{"delta": delta}]}
                data = b"data: [DONE]\n\n" if piece is None else f"data: {json.dumps(event)}\n\n".encode()
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
            self.wfile.write(b"0\r\n\r\n")
    monkeypatch.setattr(core, "HOME", tmp_path / "home")
    with ThreadingTCPServer(("127.0.0.1", 0), Server) as server:
        server.handle_error = lambda *_: None  # MooHa may hang up in the middle of an answer
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, args=[0.01], daemon=True).start()
        model = SimpleNamespace(answers=[], seen=[], url=f"http://127.0.0.1:{server.server_address[1]}/v1")
        yield model
        server.shutdown()

@pytest.fixture
def ask(model):
    """Let an agent answer a question, or the next one in a chat. Returns what the model saw, and the reply is in ask."""
    def save(agent, **settings):
        tools = list(TOOLS) if "folder" in settings else []
        core.store_agent(core.HOME / f"agents/{agent}.toml", core.Agent(**core.BLANK | {"name": agent.upper(), "model": "m", "system_prompt": "Hi", "server": model.url, "tools": tools} | settings))
    def ask(text, *answers, id=None, agent="a", choice="no", team=None, **settings):
        def confirm(rule, detail):
            ask.asked.append((rule, detail))
            return choice(rule) if callable(choice) else choice
        save(agent, **settings)
        model.answers[:], model.seen[:], ask.events, ask.asked = answers, [], [], []
        ask.id = core.send(text, id)["id"] if text else id
        ask.entry = core.answer(ask.id, agent, lambda event: ask.events.append(copy.deepcopy(event)), confirm, team)
        assert not model.answers
        return model.seen
    ask.save = save
    return ask

@pytest.fixture(autouse=True)
def stop_servers():
    yield
    for server in servers.running.values():
        server.program.stop()
    servers.running.clear()
