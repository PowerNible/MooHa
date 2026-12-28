"""Lets a code editor such as Zed, a JetBrains program or Neovim use an agent, through the Agent Client Protocol."""
import os, sys
from pathlib import Path
from threading import Thread
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from mooha import core, require
from mooha.servers import ABOUT, Connection
from mooha.tools import TOOLS

OPTIONS = [{"optionId": id, "name": name, "kind": kind} for id, name, kind in (
    ("always", "Always allow", "allow_always"), ("yes", "Allow", "allow_once"), ("no", "Deny", "reject_once"))]
KINDS = {"write": "edit", "run": "execute", "online": "execute", "unsandboxed": "execute", "fetch": "fetch"}

def written(text: str) -> list[dict]:
    return [{"type": "content", "content": {"type": "text", "text": text}}] if text else []

class Editor(Connection):
    def __init__(self, agent_id: str):
        super().__init__(sys.stdin.buffer, sys.stdout.buffer, "The editor has closed.")
        self.agent_id, self.sessions = agent_id, {}  # the folder and the chat of each session

    def receive(self, message: dict) -> None:
        def work():
            try:
                answer = {"result": self.respond(message["method"], message.get("params") or {})}
            except Exception as error:
                answer = {"error": {"code": -32601 if isinstance(error, NotImplementedError) else -32603, "message": str(error)}}
            if "id" in message:  # nobody waits for an answer to the others, such as session/cancel
                self.send(id=message["id"], **answer)
        Thread(target=work).start()  # a reply takes long, and must not stop other messages

    def respond(self, method: str, params: dict):
        match method:
            case "initialize":
                return {"protocolVersion": 1, "agentInfo": ABOUT}
            case "session/new":
                self.sessions[session := os.urandom(8).hex()] = params["cwd"], None
                return {"sessionId": session}
            case "session/prompt":
                return {"stopReason": self.reply(params["sessionId"], params["prompt"])}
            case "session/cancel":
                return core.running[self.sessions[params["sessionId"]][1]].stop()
        raise NotImplementedError(f"MooHa does not have {method}.")

    def reply(self, session: str, prompt: list[dict]) -> str:
        require(session in self.sessions, "The session does not exist.")
        folder, chat = self.sessions[session]
        def read(block):  # files that the user pointed out become paths in the folder
            uri = block.get("uri", "")
            file = Path(url2pathname(urlsplit(uri).path)) if uri.startswith("file:") else None
            return block.get("text") or (file.relative_to(folder).as_posix() if file and file.is_relative_to(folder) else unquote(uri))
        def show(event):
            title, _, rest = event.get("step", "").partition("\n")
            update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": event.get("text", "")}} if not title else {
                "sessionUpdate": "tool_call", "toolCallId": os.urandom(8).hex(), "title": title, "status": "completed", "content": written(rest)}
            self.send(method="session/update", params={"sessionId": session, "update": update})
        def confirm(rule, detail):
            kind = rule.partition(" ")[0]
            about = {"toolCallId": os.urandom(8).hex(), "title": rule, "kind": KINDS.get(kind, "other"), "status": "pending",
                     "content": written(f"```{'diff' if kind == 'write' else ''}\n{detail}\n```")}
            answer = self.ask(core.running[chat], "session/request_permission", None, sessionId=session, toolCall=about, options=OPTIONS)
            return answer["outcome"].get("optionId")
        chat = core.send("".join(map(read, prompt)), chat)["id"]
        self.sessions[session] = folder, chat
        # An agent without a folder of its own gets all tools, because the user is asked before anything changes.
        agent = core.load_agent(core.find("agents", self.agent_id))
        tools = agent.tools if agent.folder else list(TOOLS)
        entry = core.answer(chat, self.agent_id, show, confirm, folder=folder, tools=tools)
        return "end_turn" if entry and "stopped" not in entry else "cancelled"
