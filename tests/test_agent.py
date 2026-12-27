import asyncio
import json
from pathlib import Path

import httpx
import pytest

from mooha.agent import Agent, AgentConfig, load_config
from mooha.chat import Chat, load_chat, save_chat
from mooha.models import ChatModel, ToolCall, explain_error


class FakeModel:
    def __init__(self, name="svar"):
        self.name = name
        self.calls = []

    async def stream(self, messages, tools=None):
        self.calls.append(messages)
        yield self.name
        yield f" {len(self.calls)}"


class BrokenModel:
    async def stream(self, messages, tools=None):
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
    async def collect():
        return [piece async for piece in ChatModel("m").stream([])]

    with monkeypatch.context() as patch:
        patch.setattr(httpx, "AsyncClient", lambda **options: client(transport=transport, **options))
        return asyncio.run(collect())


def delta(**fields):
    return {"choices": [{"delta": fields}]}


def test_stream_gives_only_the_answer(monkeypatch):
    chunks = [delta(role="assistant", content=""), delta(reasoning="hmm"), delta(content="hej "), delta(content="då")]
    assert read_stream(monkeypatch, *chunks, {"choices": []}, "[DONE]") == ["hej ", "då"]


def test_error_in_the_middle_of_a_stream(monkeypatch):
    with pytest.raises(httpx.HTTPError, match="slut på minne"):
        read_stream(monkeypatch, delta(content="hej"), {"error": {"message": "slut på minne"}})


def call_part(index, id=None, name=None, arguments=""):
    return delta(tool_calls=[{"index": index, "id": id, "function": {"name": name, "arguments": arguments}}])


def test_tool_calls_whole_or_in_parts(monkeypatch):
    whole = read_stream(monkeypatch, call_part(0, "a", "x", "{}"), call_part(0, "b", "y", "{}"))
    assert whole == [ToolCall("a", "x", "{}"), ToolCall("b", "y", "{}")]
    parts = read_stream(monkeypatch, call_part(0, "a", "x", '{"p'), call_part(0, arguments='": 1}'))
    assert parts == [ToolCall("a", "x", '{"p": 1}')]


def test_model_without_tools_is_explained():
    response = httpx.Response(400, text='{"error": "m does not support tools"}', request=httpx.Request("POST", "http://x"))
    with pytest.raises(httpx.HTTPError) as caught:
        response.raise_for_status()
    assert "kan inte läsa filer" in explain_error(caught.value, "m")


class ToolModel:
    """Vill läsa samma fil varje gång den får använda verktyg."""

    def __init__(self, times):
        self.times, self.calls = times, []

    async def stream(self, messages, tools=None):
        self.calls.append((list(messages), tools))
        if tools and len(self.calls) <= self.times:
            yield "Jag tittar."
            yield ToolCall("1", "read_file", '{"path": "a.txt"}')
        else:
            yield "Klart."


def test_agent_reads_a_file_and_then_answers(tmp_path):
    (tmp_path / "a.txt").write_text("hemligt ord: ko", encoding="utf-8")
    model, chat = ToolModel(times=1), Chat()
    chat.add_user("fråga")
    entry = ask(chat, "a", Agent(AgentConfig("A", "m", "Hej", ["read_file"], folder=str(tmp_path)), model))
    assert (entry.text, entry.steps) == ("Jag tittar.\n\nKlart.", ["Läste a.txt"])
    assert model.calls[1][0][-1] == {"role": "tool", "tool_call_id": "1", "content": "hemligt ord: ko"}


def test_max_steps_always_ends_with_an_answer(tmp_path):
    model, chat = ToolModel(times=99), Chat()
    chat.add_user("fråga")
    config = AgentConfig("A", "m", "Hej", ["read_file"], max_steps=3, folder=str(tmp_path))
    assert ask(chat, "a", Agent(config, model)).text.endswith("Klart.")
    assert [bool(tools) for _, tools in model.calls] == [True, True, False]


def test_no_folder_means_no_tools():
    model, chat = ToolModel(times=1), Chat()
    chat.add_user("fråga")
    ask(chat, "a", Agent(AgentConfig("A", "m", "Hej", ["read_file"]), model))
    assert model.calls[0][1] == []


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
