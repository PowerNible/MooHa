import asyncio
import json
from pathlib import Path

import httpx
import pytest

from mooha.agent import Agent, AgentConfig, load_config
from mooha.chat import Chat, load_chat, save_chat
from mooha.models import ChatModel


class FakeModel:
    def __init__(self, name="svar"):
        self.name = name
        self.calls = []

    async def stream(self, messages):
        self.calls.append(messages)
        yield self.name
        yield f" {len(self.calls)}"


class BrokenModel:
    async def stream(self, messages):
        yield "halvt"
        raise RuntimeError("trasig")


def make(name, model):
    return Agent(AgentConfig(name=name, model="fake", system_prompt="Hej", tools=[]), model)


def ask(chat, agent_id, agent):
    return asyncio.run(chat.ask(agent_id, agent, lambda piece: None))


def read_stream(monkeypatch, *chunks):
    """Kör ChatModel mot en låtsasserver som skickar chunks."""
    body = "".join(f"data: {chunk if isinstance(chunk, str) else json.dumps(chunk)}\n\n" for chunk in chunks)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=body))
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: client(transport=transport, **options))

    async def collect():
        return [piece async for piece in ChatModel("m").stream([])]

    return asyncio.run(collect())


def delta(**fields):
    return {"choices": [{"delta": fields}]}


def test_stream_gives_only_the_answer(monkeypatch):
    chunks = [delta(role="assistant", content=""), delta(reasoning="hmm"), delta(content="hej "), delta(content="då")]
    assert read_stream(monkeypatch, *chunks, {"choices": []}, "[DONE]") == ["hej ", "då"]


def test_error_in_the_middle_of_a_stream(monkeypatch):
    with pytest.raises(httpx.HTTPError, match="slut på minne"):
        read_stream(monkeypatch, delta(content="hej"), {"error": {"message": "slut på minne"}})


def test_single_agent_remembers_conversation():
    chat, model = Chat(), FakeModel()
    agent = make("A", model)

    chat.add_user("fråga 1")
    assert ask(chat, "a", agent).text == "svar 1"
    chat.add_user("fråga 2")
    ask(chat, "a", agent)

    assert model.calls[1] == [
        {"role": "system", "content": "Hej"},
        {"role": "user", "content": "fråga 1"},
        {"role": "assistant", "content": "svar 1"},
        {"role": "user", "content": "fråga 2"},
    ]


def test_agents_see_each_other():
    chat, first, second = Chat(), FakeModel("ett"), FakeModel("två")
    for question in ("fråga 1", "fråga 2"):
        chat.add_user(question)
        ask(chat, "a", make("Kodare", first))
        ask(chat, "b", make("Kritiker", second))

    # Kritikern såg kodarens svar redan i första rundan.
    assert second.calls[0][1]["content"] == "[Användaren]: fråga 1\n\n[Kodare]: ett 1"
    # Kodaren såg kritiken i andra rundan, och sitt eget svar som assistant.
    assert [m["role"] for m in first.calls[1]] == ["system", "user", "assistant", "user"]
    assert first.calls[1][3]["content"] == "[Kritiker]: två 1\n\n[Användaren]: fråga 2"


def test_failed_answer_can_be_retried():
    chat, model = Chat(), FakeModel()
    chat.add_user("fråga")
    with pytest.raises(RuntimeError):
        ask(chat, "a", make("A", BrokenModel()))
    ask(chat, "a", make("A", model))
    assert [e.text for e in chat.entries] == ["fråga", "svar 1"]


def test_chat_survives_saving(tmp_path):
    chat = Chat()
    chat.add_user("Å" * 80 + "\nrad 2")
    ask(chat, "a", make("Örjan", FakeModel()))
    save_chat(chat, tmp_path / "c.json")
    loaded = load_chat(tmp_path / "c.json")
    assert loaded.entries == chat.entries
    assert loaded.title == "Å" * 59 + "…"
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]


def test_all_agent_files_load():
    paths = list((Path(__file__).parent.parent / "agents").glob("*.toml"))
    assert paths
    for path in paths:
        assert load_config(path).system_prompt
