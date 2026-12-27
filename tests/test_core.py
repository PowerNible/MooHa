import asyncio
import json
from contextlib import nullcontext

import httpx
import pytest

from mooha import core, tools
from mooha.core import Agent, Problem, load_chat, load_title, reply, save_chat, user_entry
from mooha.tools import TOOLS, run_tool

CALL = {"id": "1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'}}

def ask(monkeypatch, chat, answers, agent_id="a", **settings):
    """Låt en agent svara med det som står i answers, ett svar per anrop till modellen. Ger anropen."""
    seen = []
    async def stream(agent, messages, tools):
        seen.append((list(messages), tools))
        for piece in answers[len(seen) - 1]:
            yield piece
    monkeypatch.setattr(core, "stream", stream)
    agent = Agent(**{"name": agent_id.upper(), "model": "m", "system_prompt": "Hej", "tools": ["read_file"]} | settings)
    chat.append(asyncio.run(reply(chat, agent_id, agent, lambda event: None)))
    return seen

def test_agents_see_the_chat_from_their_own_side(monkeypatch):
    chat = [user_entry("fråga 1")]
    assert ask(monkeypatch, chat, [["ett", " 1"]])[0] == (
        [{"role": "system", "content": "Hej"}, {"role": "user", "content": "fråga 1"}], [])  # fmt: skip
    assert ask(monkeypatch, chat, [["två 1"]], "b")[0][0][1]["content"] == "[Användaren]: fråga 1\n\n[A]: ett 1"
    chat.append(user_entry("fråga 2"))
    _, *seen_by_a = ask(monkeypatch, chat, [["ett 2"]])[0][0]
    assert [message["role"] for message in seen_by_a] == ["user", "assistant", "user"]
    assert seen_by_a[2]["content"] == "[B]: två 1\n\n[Användaren]: fråga 2"

def test_agent_reads_a_file_and_then_answers(monkeypatch, tmp_path):
    (tmp_path / "a.txt").write_text("hemligt ord: ko", encoding="utf-8")
    chat = [user_entry("fråga")]
    seen = ask(monkeypatch, chat, [["Jag tittar.", [CALL]], ["Klart."]], folder=str(tmp_path))
    assert (chat[1]["text"], chat[1]["steps"]) == ("Jag tittar.\n\nKlart.", ["Läste a.txt"])
    assert seen[1][0][-1] == {"role": "tool", "tool_call_id": "1", "content": "hemligt ord: ko"}
    # max_steps gör att det alltid slutar med ett svar.
    seen = ask(monkeypatch, chat, [[[CALL]], [[CALL]], ["Klart."]], folder=str(tmp_path), max_steps=3)
    assert [bool(tools) for _, tools in seen] == [True, True, False]

def part(id=None, name=None, arguments=""):
    return {"tool_calls": [{"index": 0, "id": id, "function": {"name": name, "arguments": arguments}}]}

@pytest.mark.parametrize("status, chunks, expected", [
    (200, [{"content": ""}, {"reasoning": "hmm"}, {"content": "hej "}, {"content": "då"}], "hej då"),
    (200, [part("a", "x", "{}"), part("b", "y", "{}")], [("a", "x", "{}"), ("b", "y", "{}")]),
    (200, [part("a", "x", '{"p'), part(arguments='": 1}')], [("a", "x", '{"p": 1}')]),
    (200, [{"content": "hej"}, {"error": {"message": "slut på minne"}}], Problem("slut på minne")),
    (404, [], Problem("ollama pull m")),
    (400, [{"error": "m does not support tools"}], Problem("kan inte läsa filer")),
])  # fmt: skip
def test_stream(monkeypatch, status, chunks, expected):
    events = [chunk if "error" in chunk else {"choices": [{"delta": chunk}]} for chunk in chunks]
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    transport = httpx.MockTransport(lambda request: httpx.Response(status, text=body))
    monkeypatch.setattr(core, "client", lambda: httpx.AsyncClient(transport=transport, base_url="http://x"))
    async def collect():
        *texts, calls = [piece async for piece in core.stream(Agent("A", "m", "", []), [], [])]
        return "".join(texts) or [(call["id"], *call["function"].values()) for call in calls]
    with pytest.raises(Problem, match=str(expected)) if isinstance(expected, Problem) else nullcontext():
        assert asyncio.run(collect()) == expected

def test_files_survive_saving(tmp_path):
    chat = [user_entry("Åäö 🐄\nrad 2"), user_entry("mer")]
    save_chat(chat, tmp_path / "c.json")
    assert (load_chat(tmp_path / "c.json"), load_title(tmp_path / "c.json", 0)) == (chat, "Åäö 🐄")
    agent = Agent("Örjan 🐄", "m", 'Rad 1\n\t"åäö" \\ \x01', ["read_file"], 3, 1e-07, True, "C:\\ko")
    agent.save(tmp_path / "a.toml")
    assert Agent.load(tmp_path / "a.toml") == agent

@pytest.fixture
def run(tmp_path):
    (tmp_path / "hemlig.txt").write_text("hemlig")
    (tmp_path / "mapp/under").mkdir(parents=True)
    (tmp_path / "mapp/a.txt").write_text("rad 1\nåäö", encoding="utf-8")
    (tmp_path / "mapp/bild.png").write_bytes(b"\x89PNG\0")
    (tmp_path / "mapp/gammal.txt").write_bytes("åäö".encode("cp1252"))
    return lambda name="read_file", **given: run_tool(name, json.dumps(given), list(TOOLS), tmp_path / "mapp")

def test_read_and_list(run):
    assert run(path="a.txt") == ("rad 1\nåäö", "Läste a.txt")
    assert run(path="gammal.txt")[0] == "åäö"
    assert run("list_files") == ("under/\na.txt\nbild.png\ngammal.txt", "Tittade i mappen")
    assert run("list_files", path="under")[0] == "[Mappen är tom]"

def test_nothing_outside_the_folder(run, tmp_path):
    for path in ("../hemlig.txt", "under/../../hemlig.txt", str(tmp_path / "hemlig.txt")):
        assert "inom mappen" in run(path=path)[0]
    (tmp_path / "mapp2").mkdir()  # börjar på samma sätt som mappens namn
    try:
        for name, target in {"länk.txt": "hemlig.txt", "uppåt": "", "granne": "mapp2"}.items():
            (tmp_path / "mapp" / name).symlink_to(tmp_path / target, target_is_directory=not target.endswith("txt"))
    except OSError:
        pytest.skip("länkar kräver särskild behörighet i Windows")
    for path in ("länk.txt", "uppåt/hemlig.txt", "granne"):
        assert "utanför" in run(path=path)[0] and "utanför" in run("list_files", path=path)[0]

def test_long_file_is_read_in_parts(run, tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "MAX_CHARS", 20)
    lines = [*(f"rad {n}" for n in range(1, 8)), "x" * 50, "slut"]
    (tmp_path / "mapp/lång.txt").write_text("\n".join(lines))
    seen, start = [], "1"
    while start:
        part, _, start = run(path="lång.txt", start_line=start)[0].rstrip(".]").partition("start_line=")
        seen += [line for line in part.split("\n") if not line.startswith("[Rad")]
    assert seen == [*lines[:7], "x" * 20 + " [raden är avkortad]", "slut"]

@pytest.mark.parametrize("arguments", ["{", "[]", "{}", '{"path": "a.txt", "start_line": "x"}', '{"path": "\\u0000"}',
                                       '{"path": "bild.png"}', '{"path": "a.txt", "start_line": 9}'])  # fmt: skip
def test_mistakes_become_an_error_message(run, tmp_path, arguments):
    assert run_tool("read_file", arguments, list(TOOLS), tmp_path / "mapp")[0].startswith("Fel:")
    assert run_tool("read_file", '{"path": "a.txt"}', ["list_files"], tmp_path / "mapp")[0].startswith("Fel:")
