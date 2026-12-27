"""Lets a code editor such as Zed, a JetBrains program or Neovim use an agent, through the Agent Client Protocol."""
import asyncio
import json
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname
from uuid import uuid4

from mooha import require
from mooha.core import Agent, reply, save_chat, user_entry
from mooha.rpc import ABOUT, Connection, NotSupported
from mooha.tools import TOOLS

CHOICES = {"always": ("Always allow", "allow_always"), "yes": ("Allow", "allow_once"), "no": ("Deny", "reject_once")}
KINDS = {"write": "edit", "run": "execute", "unsandboxed": "execute", "fetch": "fetch"}

def written(text: str) -> dict:
    return {"type": "content", "content": {"type": "text", "text": text}}

def read_prompt(blocks: list[dict], folder: str) -> str:
    """What the user wrote, with the files that the user pointed out as paths in the folder."""
    def path(uri: str) -> str:
        file = Path(url2pathname(urlsplit(uri).path)) if uri.startswith("file:") else None
        return file.relative_to(folder).as_posix() if file and file.is_relative_to(folder) else unquote(uri)
    return "".join(block["text"] if block["type"] == "text" else path(block["uri"]) if block["type"] == "resource_link" else "" for block in blocks)

class Editor(Connection):
    seconds = None  # the user may think for as long as it takes

    def __init__(self, agent: Agent, id: str, home: Path):
        self.agent, self.id, self.home, self.sessions, self.replies = agent, id, home, {}, {}
        super().__init__(gone="The editor has closed.")

    def send(self, **message) -> None:
        sys.stdout.buffer.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        sys.stdout.buffer.flush()

    async def messages(self):
        while line := await asyncio.to_thread(sys.stdin.buffer.readline):  # Windows cannot wait for input in any other way
            yield json.loads(line)

    async def respond(self, method: str, params: dict):
        session = params.get("sessionId")
        match method:
            case "initialize":
                return {"protocolVersion": 1, "agentInfo": ABOUT}
            case "session/new":
                session = f"{datetime.now():%Y-%m-%d-%H%M%S}-{uuid4().hex[:4]}"
                # An agent without tools has never had a folder. It gets all of them, because the user is asked before anything changes.
                agent = replace(self.agent, folder=params["cwd"], tools=self.agent.tools or list(TOOLS), allow=[*self.agent.allow])
                self.sessions[session] = agent, []
                return {"sessionId": session}
            case "session/prompt":
                require(session in self.sessions and session not in self.replies, "The session does not exist or is busy.")
                task = self.replies[session] = asyncio.create_task(self.reply(session, params["prompt"]))
                await asyncio.wait([task])
                del self.replies[session]
                return {"stopReason": "cancelled" if task.cancelling() else task.result() or "end_turn"}
            case "session/cancel":
                return session in self.replies and self.replies[session].cancel()
        raise NotSupported(method)

    async def reply(self, session: str, prompt: list[dict]) -> None:
        agent, chat = self.sessions[session]
        def show(event: dict) -> None:
            title, _, rest = event.get("step", "").partition("\n")
            step = {"sessionUpdate": "tool_call", "toolCallId": uuid4().hex, "title": title, "status": "completed", "content": [written(rest)] if rest else []}
            text = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": event.get("text", "")}}
            self.send(method="session/update", params={"sessionId": session, "update": step if title else text})
        async def confirm(rule: str, detail: str) -> bool:
            kind = rule.partition(" ")[0]
            about = {"toolCallId": uuid4().hex, "title": rule, "kind": KINDS.get(kind, "other"), "status": "pending",
                     "content": [written(f"```{'diff' if kind == 'write' else ''}\n{detail}\n```")]}  # fmt: skip
            options = [{"optionId": id, "name": name, "kind": kind} for id, (name, kind) in CHOICES.items()]
            choice = (await self.ask("session/request_permission", sessionId=session, toolCall=about, options=options))["outcome"].get("optionId")
            agent.allow += [rule] if choice == "always" else []  # applies until the editor closes the agent
            return choice in ("always", "yes")
        chat.append(user_entry(read_prompt(prompt, agent.folder)))
        entry = await reply(chat, self.id, agent, self.home / "chats" / session, show, confirm)
        chat += [entry] if entry else []
        (self.home / "chats").mkdir(exist_ok=True)
        save_chat(chat, self.home / "chats" / f"{session}.json")  # so that the chat can also be read in the MooHa window

def main(agent: Agent, id: str, home: Path) -> None:
    async def talk():
        await Editor(agent, id, home).listener
    asyncio.run(talk())
