import asyncio
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient

from mooha import Problem, core
from mooha.core import Agent
from mooha.gui import server
from mooha.model import new_call
from mooha.tools import TOOLS

sys.modules.setdefault("webview", SimpleNamespace())  # the tests open no window
from mooha.gui.app import open_socket, use_folder  # noqa: E402

SETTINGS = {"name": "Zoë", "model": "m1", "system_prompt": "Hi", "temperature": 0.2}

@pytest.fixture
def call(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "HOME", tmp_path)
    client = TestClient(server.app, base_url="http://localhost")
    def call(action, status=200, **given):
        response = client.post(f"/api/{action}", json=given)
        assert response.status_code == status
        return [json.loads(line) for line in response.text.splitlines()] if action == "answer" else response.json()
    call.client = client
    return call

def test_agents_are_files(call, tmp_path):
    first, second = call("save_agent", **SETTINGS), call("save_agent", **SETTINGS)
    assert (first, second) == ("agent-zoe", "agent-zoe-2")
    Agent("a", "m1", "old", ["read_file"], max_steps=3).save(tmp_path / "agents/a.toml")
    call("save_agent", id="a", **SETTINGS)
    assert Agent.load(tmp_path / "agents/a.toml") == Agent("Zoë", "m1", "Hi", ["read_file"], 3, 0.2)
    call("delete", kind="agents", id="a")
    assert [agent["id"] for agent in call("get_all")["agents"]] == [second, first]

def test_tools_follow_the_settings(call, tmp_path):
    id = call("save_agent", **SETTINGS, folder=f'"{tmp_path}"', allow="run ls\n\n write * ", context="4096")
    load = lambda: Agent.load(tmp_path / f"agents/{id}.toml")  # noqa: E731
    assert (load().folder, load().allow, load().context) == (str(tmp_path), ["run ls", "write *"], 4096)
    assert "read_file" in load().tools and "write_file" not in load().tools
    call("save_agent", id=id, **SETTINGS, can_change=True)
    assert load().tools == list(TOOLS) and call("get_all")["agents"][0]["can_change"]
    (tmp_path / f"agents/{id}.toml").write_text((tmp_path / f"agents/{id}.toml").read_text(encoding="utf-8").replace('"write_file", ', ""), encoding="utf-8")
    call("save_agent", id=id, **SETTINGS, can_change=True)
    assert "write_file" not in load().tools  # a list written by hand is kept

@pytest.mark.parametrize("change", [
    {"temperature": 3}, {"temperature": "x"}, {"name": "  "}, {"model": ""}, {"folder": "agents"}, {"folder": "/missing"}, {"context": 100}, {"max_steps": ""},
    {"id": "../a"}, {"id": "missing"}])  # fmt: skip
def test_bad_settings_are_rejected(call, change):
    call("save_agent", 400, **SETTINGS | change)
    assert call("get_all")["agents"] == []

def test_chats_are_separate_and_latest_comes_first(call, tmp_path):
    first, second = (call("send", text=text)["id"] for text in ("one", "two"))
    (tmp_path / "chats/broken.json").write_text("{")
    os.utime(tmp_path / f"chats/{first}.json", (1, 1))
    assert [chat["title"] for chat in call("get_all")["chats"]] == ["two", "one"]
    os.utime(tmp_path / f"chats/{second}.json", (2, 2))
    call("send", text="more", id=first)
    assert [chat["title"] for chat in call("get_all")["chats"]] == ["one", "two"]
    assert [len(call("get_chat", id=id)) for id in (first, second)] == [2, 1]
    call("delete", kind="chats", id=first)
    for id in (first, "broken"):
        call("get_chat", 400, id=id)
    call("send", 400, text="  ")

def test_answer(call, monkeypatch):
    async def stream(agent, messages, tools):
        yield f"{agent.temperature}"
        if agent.thinking:
            raise Problem("down")
    monkeypatch.setattr(core, "stream", stream)
    agent_id, id = call("save_agent", **SETTINGS), call("send", text="question")["id"]
    entry = {"author": agent_id, "name": "Zoë", "text": "0.2", "steps": []}
    assert call("answer", id=id, agent_id=agent_id) == [{"text": "0.2"}, {"entry": entry}]
    call("save_agent", id=agent_id, **SETTINGS | {"temperature": 1.5, "thinking": True})  # applies at once
    assert call("answer", id=id, agent_id=agent_id) == [{"text": "1.5"}, {"error": "down"}]
    assert [entry["text"] for entry in call("get_chat", id=id)] == ["question", "0.2"]

@pytest.mark.parametrize("choice, content, allow", [("yes", "new", []), ("always", "new", ["write a.txt"]), ("no", "old", [])])
def test_user_decides(call, tmp_path, monkeypatch, choice, content, allow):
    (tmp_path / "a.txt").write_text("old")
    async def stream(agent, messages, tools):
        yield [] if messages[-1]["role"] == "tool" else [new_call("1", "write_file", '{"path": "a.txt", "content": "new"}')]
    async def run(given):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(server.app), base_url="http://localhost/api") as http:
            answer = asyncio.create_task(http.post("/answer", json=given))
            while given["id"] not in server.asked:
                await asyncio.sleep(0.01)
            await http.post("/decide", json={"id": given["id"], "choice": choice})
            return [json.loads(line) for line in (await asyncio.wait_for(answer, 5)).text.splitlines()]
    monkeypatch.setattr(core, "stream", stream)
    agent_id, id = call("save_agent", **SETTINGS, folder=str(tmp_path), can_change=True), call("send", text="question")["id"]
    events = asyncio.run(run({"id": id, "agent_id": agent_id}))
    assert events[0] == {"ask": "write a.txt", "detail": "@@ -1 +1 @@\n-old\n+new"} and "entry" in events[-1]
    assert (tmp_path / "a.txt").read_text() == content and Agent.load(tmp_path / f"agents/{agent_id}.toml").allow == allow
    assert [entry["kind"] for entry in call("get_log", id=id)] == ["model", "approval", "tool", "model"]
    (tmp_path / f"chats/{id}").mkdir()
    call("delete", kind="chats", id=id)
    assert not list((tmp_path / "chats").iterdir()) and not server.asked

@pytest.mark.parametrize("written, saved", [("half", ["question", "half"]), ("", ["question"])])
def test_stop_keeps_what_was_written(call, monkeypatch, written, saved):
    async def stream(agent, messages, tools):
        yield written
        await asyncio.sleep(60)
    async def run(given):
        transport = httpx.ASGITransport(server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost/api") as http:
            answer = asyncio.create_task(http.post("/answer", json=given))
            await asyncio.sleep(0.1)
            assert (await http.post("/answer", json=given)).status_code == 400  # only one at a time
            await http.post("/stop", json={"id": given["id"]})
            await asyncio.wait_for(answer, 5)
    monkeypatch.setattr(core, "stream", stream)
    id = call("send", text="question")["id"]
    asyncio.run(run({"id": id, "agent_id": call("save_agent", **SETTINGS)}))
    assert [entry["text"] for entry in call("get_chat", id=id)] == saved
    assert not server.running

def test_other_sites_are_kept_out(call):
    body = json.dumps({"text": "hi"})
    assert call.client.post("/api/send", content=body, headers={"content-type": "text/plain"}).status_code == 400
    assert call.client.post("/api/send", content=body, headers={"content-type": "application/json", "host": "evil.com"}).status_code == 400
    assert call.client.get("/server.py").status_code == 400
    assert call.client.get("/app.js").headers["content-type"].startswith("text/javascript")
    assert call("get_all")["chats"] == []

def test_desktop_app(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "HOME", None)
    (tmp_path / "start").mkdir()
    (tmp_path / "start/a.toml").write_text("start")
    use_folder(tmp_path / "home", tmp_path / "start")
    (tmp_path / "home/agents/a.toml").write_text("changed", encoding="utf-8")
    use_folder(tmp_path / "home", tmp_path / "start")  # the starter agent is only added once
    assert (server.HOME / "agents/a.toml").read_text(encoding="utf-8") == "changed"
    with open_socket() as first, open_socket() as second:
        assert first.getsockname()[1] != second.getsockname()[1]
