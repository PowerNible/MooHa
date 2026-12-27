import asyncio
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient

from mooha import core
from mooha.core import Agent, Problem
from mooha.gui import server

sys.modules.setdefault("webview", SimpleNamespace())  # testerna öppnar inget fönster
from mooha.gui.app import open_socket, use_folder  # noqa: E402

SETTINGS = {"name": "Örjan", "model": "m1", "system_prompt": "Hej", "temperature": 0.2}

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
    assert (first, second) == ("agent-orjan", "agent-orjan-2")
    Agent("a", "m1", "gammal", ["read_file"], max_steps=3).save(tmp_path / "agents/a.toml")
    call("save_agent", id="a", **SETTINGS)
    assert Agent.load(tmp_path / "agents/a.toml") == Agent("Örjan", "m1", "Hej", ["read_file"], 3, 0.2)
    call("delete", kind="agents", id="a")
    assert [agent["id"] for agent in call("get_all")["agents"]] == [second, first]
    # En agent med mapp får verktyg.
    id = call("save_agent", **SETTINGS, folder=f'"{tmp_path}"')
    agent = Agent.load(tmp_path / f"agents/{id}.toml")
    assert (agent.folder, agent.tools) == (str(tmp_path), ["list_files", "read_file"])

@pytest.mark.parametrize("change", [
    {"temperature": 3}, {"temperature": "x"}, {"name": "  "}, {"model": ""}, {"folder": "agents"}, {"folder": "/saknas"},
    {"id": "../a"}, {"id": "saknas"}])  # fmt: skip
def test_bad_settings_are_rejected(call, change):
    call("save_agent", 400, **SETTINGS | change)
    assert call("get_all")["agents"] == []

def test_chats_are_separate_and_latest_comes_first(call, tmp_path):
    first, second = (call("send", text=text)["id"] for text in ("ett", "två"))
    (tmp_path / "chats/trasig.json").write_text("{")
    os.utime(tmp_path / f"chats/{first}.json", (1, 1))
    assert [chat["title"] for chat in call("get_all")["chats"]] == ["två", "ett"]
    os.utime(tmp_path / f"chats/{second}.json", (2, 2))
    call("send", text="mer", id=first)
    assert [chat["title"] for chat in call("get_all")["chats"]] == ["ett", "två"]
    assert [len(call("get_chat", id=id)) for id in (first, second)] == [2, 1]
    call("delete", kind="chats", id=first)
    for id in (first, "trasig"):
        call("get_chat", 400, id=id)
    call("send", 400, text="  ")

def test_answer(call, monkeypatch):
    async def stream(agent, messages, tools):
        yield {"text": f"{agent.temperature}"}
        yield {"calls": []}
        if agent.thinking:
            raise Problem("nere")
    monkeypatch.setattr(core, "stream", stream)
    agent_id, id = call("save_agent", **SETTINGS), call("send", text="fråga")["id"]
    entry = {"author": agent_id, "name": "Örjan", "text": "0.2", "log": [], "seconds": 0}
    assert call("answer", id=id, agent_id=agent_id) == [{"text": "0.2"}, {"entry": entry}]
    call("save_agent", id=agent_id, **SETTINGS | {"temperature": 1.5, "thinking": True})  # gäller direkt
    assert call("answer", id=id, agent_id=agent_id) == [{"text": "1.5"}, {"error": "nere"}]
    assert [entry["text"] for entry in call("get_chat", id=id)] == ["fråga", "0.2"]

@pytest.mark.parametrize("written, saved", [({"text": "halvt"}, ["fråga", "halvt"]), ({"text": ""}, ["fråga"]), ({"thinking": "hm"}, ["fråga", ""])])
def test_stop_keeps_what_was_written(call, monkeypatch, written, saved):
    async def stream(agent, messages, tools):
        yield written
        await asyncio.sleep(60)
    async def run(given):
        transport = httpx.ASGITransport(server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost/api") as http:
            answer = asyncio.create_task(http.post("/answer", json=given))
            await asyncio.sleep(0.1)
            assert (await http.post("/answer", json=given)).status_code == 400  # bara en i taget
            await http.post("/stop", json={"id": given["id"]})
            await asyncio.wait_for(answer, 5)
    monkeypatch.setattr(core, "stream", stream)
    id = call("send", text="fråga")["id"]
    asyncio.run(run({"id": id, "agent_id": call("save_agent", **SETTINGS)}))
    assert [entry["text"] for entry in call("get_chat", id=id)] == saved
    assert not server.running

def test_other_sites_are_kept_out(call):
    body = json.dumps({"text": "hej"})
    assert call.client.post("/api/send", content=body, headers={"content-type": "text/plain"}).status_code == 400
    assert call.client.post("/api/send", content=body, headers={"content-type": "application/json", "host": "ond.se"}).status_code == 400
    assert call.client.get("/server.py").status_code == 400
    assert call.client.get("/app.js").headers["content-type"].startswith("text/javascript")
    assert call("get_all")["chats"] == []

def test_desktop_app(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "HOME", None)
    (tmp_path / "start").mkdir()
    (tmp_path / "start/a.toml").write_text("start")
    use_folder(tmp_path / "hem", tmp_path / "start")
    (tmp_path / "hem/agents/a.toml").write_text("ändrad", encoding="utf-8")
    use_folder(tmp_path / "hem", tmp_path / "start")  # startagenten läggs bara in en gång
    assert (server.HOME / "agents/a.toml").read_text(encoding="utf-8") == "ändrad"
    with open_socket() as first, open_socket() as second:
        assert first.getsockname()[1] != second.getsockname()[1]
