import asyncio
import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from mooha.agent import AgentConfig, load_config, save_config
from mooha.gui import server

SETTINGS = {"name": "Örjan", "model": "m1", "system_prompt": 'Rad 1\n"åäö" \\', "temperature": 0.2}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "AGENTS_DIR", tmp_path)
    monkeypatch.setattr(server, "CHATS_DIR", tmp_path / "chats")
    return TestClient(server.app, base_url="http://localhost")


def test_create_agent_saves_a_file(client, tmp_path):
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    config = load_config(tmp_path / f"{agent_id}.toml")
    assert config.system_prompt == SETTINGS["system_prompt"]
    assert config.temperature == 0.2


def test_same_name_does_not_overwrite(client):
    first = client.post("/api/agents", json=SETTINGS).json()["id"]
    second = client.post("/api/agents", json=SETTINGS).json()["id"]
    assert first != second


def test_update_keeps_hidden_fields(client, tmp_path):
    save_config(AgentConfig("a", "m1", "gammal", ["read_file"], max_steps=3), tmp_path / "a.toml")
    assert client.put("/api/agents/a", json=SETTINGS).status_code == 200
    config = load_config(tmp_path / "a.toml")
    assert (config.tools, config.max_steps) == (["read_file"], 3)
    assert config.system_prompt == SETTINGS["system_prompt"]


def test_folder_gives_the_agent_tools(client, tmp_path):
    agent_id = client.post("/api/agents", json=SETTINGS | {"folder": f'"{tmp_path}"'}).json()["id"]
    config = load_config(tmp_path / f"{agent_id}.toml")
    assert (config.folder, config.tools) == (str(tmp_path), ["list_files", "read_file"])
    for bad in (str(tmp_path / "saknas"), "agents"):
        assert client.put(f"/api/agents/{agent_id}", json=SETTINGS | {"folder": bad}).status_code == 400


def test_reply_uses_saved_settings(client, monkeypatch):
    seen = []

    async def fake_chat(model, messages, tools=None):
        seen.append((model.name, model.temperature, model.thinking))
        yield "h"
        yield "ej"

    monkeypatch.setattr("mooha.models.ChatModel.stream", fake_chat)
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    chat_url = "/api/chats/" + client.post("/api/chats", json={"text": "fråga"}).json()["id"]
    lines = client.post(f"{chat_url}/replies/{agent_id}").text.splitlines()
    entry = {"author": agent_id, "name": "Örjan", "text": "hej", "steps": []}
    assert [json.loads(line) for line in lines] == [{"text": "h"}, {"text": "ej"}, {"entry": entry}]
    client.put(f"/api/agents/{agent_id}", json=SETTINGS | {"temperature": 1.5, "thinking": True})
    client.post(f"{chat_url}/messages", json={"text": "fråga"})
    client.post(f"{chat_url}/replies/{agent_id}")

    assert seen == [("m1", 0.2, False), ("m1", 1.5, True)]
    assert [e["text"] for e in client.get(chat_url).json()] == ["fråga", "hej", "fråga", "hej"]


def test_chats_are_separate_and_latest_comes_first(client, tmp_path):
    first, second = (client.post("/api/chats", json={"text": t}).json()["id"] for t in ("ett", "två"))
    os.utime(tmp_path / "chats" / f"{first}.json", (1, 1))
    assert [c["title"] for c in client.get("/api/chats").json()] == ["två", "ett"]
    os.utime(tmp_path / "chats" / f"{second}.json", (2, 2))
    client.post(f"/api/chats/{first}/messages", json={"text": "mer"})
    assert [c["title"] for c in client.get("/api/chats").json()] == ["ett", "två"]
    assert len(client.get(f"/api/chats/{second}").json()) == 1

    client.delete(f"/api/chats/{first}")
    assert client.get(f"/api/chats/{first}").status_code == 404
    assert [c["id"] for c in client.get("/api/chats").json()] == [second]


def test_question_is_kept_when_the_model_fails(client, monkeypatch):
    async def broken(model, messages, tools=None):
        yield "halvt"
        raise httpx.ConnectError("nere")

    monkeypatch.setattr("mooha.models.ChatModel.stream", broken)
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    chat_id = client.post("/api/chats", json={"text": "fråga"}).json()["id"]
    lines = client.post(f"/api/chats/{chat_id}/replies/{agent_id}").text.splitlines()
    assert "Ollama" in json.loads(lines[-1])["error"]
    assert [e["text"] for e in client.get(f"/api/chats/{chat_id}").json()] == ["fråga"]


@pytest.mark.parametrize("written, saved", [("halvt", ["fråga", "halvt"]), ("", ["fråga"])])
def test_stop_keeps_what_was_written(client, monkeypatch, written, saved):
    async def slow(model, messages, tools=None):
        if written:
            yield written
        await asyncio.sleep(60)

    monkeypatch.setattr("mooha.models.ChatModel.stream", slow)
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    chat_url = "/api/chats/" + client.post("/api/chats", json={"text": "fråga"}).json()["id"]

    async def run():
        transport = httpx.ASGITransport(server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
            answer = asyncio.create_task(http.post(f"{chat_url}/replies/{agent_id}"))
            await asyncio.sleep(0.1)
            assert (await http.post(f"{chat_url}/replies/{agent_id}")).status_code == 409
            await http.post(f"{chat_url}/stop")
            await asyncio.wait_for(answer, 5)

    asyncio.run(run())
    assert [e["text"] for e in client.get(chat_url).json()] == saved
    assert not server.running


def test_broken_chat_file_does_not_hide_the_others(client, tmp_path):
    client.post("/api/chats", json={"text": "hel"})
    (tmp_path / "chats" / "trasig.json").write_text("{")
    assert [c["title"] for c in client.get("/api/chats").json()] == ["hel"]
    assert client.get("/api/chats/trasig").status_code == 500


def test_delete_agent(client):
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    assert client.delete(f"/api/agents/{agent_id}").status_code == 200
    assert client.get("/api/agents").json() == []


@pytest.mark.parametrize("change", [{"temperature": 3}, {"name": "  "}, {"model": ""}])
def test_bad_settings_are_rejected(client, change):
    assert client.post("/api/agents", json=SETTINGS | change).status_code == 422
