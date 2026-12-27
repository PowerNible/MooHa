import asyncio
import json

import pytest

from mooha import acp, core
from mooha.core import Agent, load_chat
from mooha.model import new_call

@pytest.mark.parametrize("choice, content", [("yes", "new"), ("no", None), ("cancel", None)])
def test_an_editor_uses_an_agent(tmp_path, monkeypatch, choice, content):
    sent, seen, inbox = [], [], asyncio.Queue()
    folder = tmp_path / "the project"
    folder.mkdir()
    async def stream(agent, messages, tools):
        seen.append(messages[-1]["content"])
        yield "Done." if messages[-1]["role"] == "tool" else "I will write."
        yield [] if messages[-1]["role"] == "tool" else [new_call("1", "write_file", '{"path": "a.txt", "content": "new"}')]
    class Editor(acp.Editor):
        async def messages(self):
            while (message := await inbox.get()) is not None:
                yield message
        def send(self, **message):
            sent.append(json.loads(json.dumps(message)))
            if message.get("method") == "session/request_permission":
                if choice == "cancel":
                    inbox.put_nowait({"method": "session/cancel", "params": {"sessionId": message["params"]["sessionId"]}})
                else:
                    inbox.put_nowait({"id": message["id"], "result": {"outcome": {"outcome": "selected", "optionId": choice}}})
    async def answer(id, method, **params):
        inbox.put_nowait({"id": id, "method": method, "params": params})
        while not (found := [message for message in sent if message.get("id") == id and "method" not in message]):
            await asyncio.sleep(0.001)
        return found[0]
    async def talk():
        editor = Editor(Agent("A", "m", "", [], sandbox=""), "a", tmp_path)
        assert (await answer(11, "initialize", protocolVersion=1))["result"]["protocolVersion"] == 1
        assert (await answer(12, "session/load"))["error"]["code"] == -32601
        id = (await answer(13, "session/new", cwd=str(folder), mcpServers=[]))["result"]["sessionId"]
        prompt = [{"type": "text", "text": "Change "}, {"type": "resource_link", "name": "a.txt", "uri": (folder / "sub/a b.txt").as_uri()}]
        reason = (await asyncio.wait_for(answer(14, "session/prompt", sessionId=id, prompt=prompt), 5))["result"]["stopReason"]
        assert reason == ("cancelled" if choice == "cancel" else "end_turn") and seen[0] == "Change sub/a b.txt"
        inbox.put_nowait(None)
        await editor.listener
        assert load_chat(tmp_path / f"chats/{id}.json")[1]["text"] == ("I will write." if choice == "cancel" else "I will write.\n\nDone.")
    monkeypatch.setattr(core, "stream", stream)
    asyncio.run(asyncio.wait_for(talk(), 10))
    assert ((folder / "a.txt").read_text() if (folder / "a.txt").exists() else None) == content
    updates = [message["params"]["update"] for message in sent if message.get("method") == "session/update"]
    steps = [update["title"] for update in updates if update["sessionUpdate"] == "tool_call"]
    assert steps == {"yes": ["Wrote a.txt"], "no": ["Could not use write_file: The user said no. Do not try again, but ask what to do instead."], "cancel": []}[choice]
