import pytest
from fastapi.testclient import TestClient

from mooha.agent import AgentConfig, load_config, save_config
from mooha.gui import server

SETTINGS = {"name": "Örjan", "model": "m1", "system_prompt": 'Rad 1\n"åäö" \\', "temperature": 0.2}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "AGENTS_DIR", tmp_path)
    server.chat.entries.clear()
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


def test_reply_uses_saved_settings(client, monkeypatch):
    seen = []

    def fake_chat(model, messages):
        seen.append((model.name, model.temperature, model.thinking))
        return "hej"

    monkeypatch.setattr("mooha.models.ChatModel.chat", fake_chat)
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    client.post("/api/chat", json={"text": "fråga"})
    client.post(f"/api/chat/replies/{agent_id}")
    client.put(f"/api/agents/{agent_id}", json=SETTINGS | {"temperature": 1.5, "thinking": True})
    client.post("/api/chat", json={"text": "fråga"})
    client.post(f"/api/chat/replies/{agent_id}")

    assert seen == [("m1", 0.2, False), ("m1", 1.5, True)]
    assert len(client.get("/api/chat").json()) == 4
    client.delete("/api/chat")
    assert client.get("/api/chat").json() == []


def test_delete_agent(client):
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    assert client.delete(f"/api/agents/{agent_id}").status_code == 200
    assert client.get("/api/agents").json() == []


@pytest.mark.parametrize("change", [{"temperature": 3}, {"name": "  "}, {"model": ""}])
def test_bad_settings_are_rejected(client, change):
    assert client.post("/api/agents", json=SETTINGS | change).status_code == 422
