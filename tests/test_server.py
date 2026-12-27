import pytest
from fastapi.testclient import TestClient

from mooha.agent import AgentConfig, load_config, save_config
from mooha.gui import server

SETTINGS = {"name": "Örjan", "model": "m1", "system_prompt": 'Rad 1\n"åäö" \\', "temperature": 0.2}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "AGENTS_DIR", tmp_path)
    server.running.clear()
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


def test_update_keeps_conversation_and_hidden_fields(client, tmp_path):
    save_config(AgentConfig("a", "m1", "gammal", ["read_file"], max_steps=3), tmp_path / "a.toml")
    agent = server.get_agent("a")
    agent.messages.append({"role": "user", "content": "hej"})

    assert client.put("/api/agents/a", json=SETTINGS).status_code == 200

    assert load_config(tmp_path / "a.toml").tools == ["read_file"]
    assert load_config(tmp_path / "a.toml").max_steps == 3
    assert agent.messages[0]["content"] == SETTINGS["system_prompt"]
    assert len(agent.messages) == 2
    assert agent.model.temperature == 0.2


def test_delete_agent(client):
    agent_id = client.post("/api/agents", json=SETTINGS).json()["id"]
    assert client.delete(f"/api/agents/{agent_id}").status_code == 200
    assert client.get("/api/agents").json() == []


@pytest.mark.parametrize("change", [{"temperature": 3}, {"name": "  "}, {"model": ""}])
def test_bad_settings_are_rejected(client, change):
    assert client.post("/api/agents", json=SETTINGS | change).status_code == 422
