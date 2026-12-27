import asyncio
import json
from contextlib import nullcontext

import httpx
import pytest

from mooha import Problem, core, model
from mooha.core import Agent, load_chat, load_title, messages_for, reply, save_chat, user_entry
from mooha.model import BrokenCall, list_models, new_call
from mooha.tools import TOOLS

def use(name, id="1", **arguments):
    return [new_call(id, name, json.dumps(arguments))]

READ = use("read_file", path="a.txt")

@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Låt en agent svara med det som står i answers, ett svar per anrop till modellen. Ger anropen."""
    def ask(chat, answers, agent_id="a", on_event=lambda event: None, **settings):
        seen = []
        async def stream(agent, messages, tools):
            seen.append(([dict(message) for message in messages], [tool["function"]["name"] for tool in tools]))
            for piece in answers[len(seen) - 1]:
                if isinstance(piece, Exception):
                    raise piece
                yield piece
        async def confirm(rule, detail):
            return False
        monkeypatch.setattr(core, "stream", stream)
        agent = Agent(**{"name": agent_id.upper(), "model": "m", "system_prompt": "Hej", "tools": list(TOOLS)} | settings)
        chat.append(asyncio.run(reply(chat, agent_id, agent, tmp_path / "state", on_event, confirm)))
        assert len(seen) == len(answers)
        return seen
    return ask

def test_agents_see_the_chat_from_their_own_side(ask):
    chat = [user_entry("fråga 1")]
    assert ask(chat, [["ett", " 1"]])[0] == ([{"role": "system", "content": "Hej"}, {"role": "user", "content": "fråga 1"}], [])
    assert ask(chat, [["två 1"]], "b")[0][0][1]["content"] == "[Användaren]: fråga 1\n\n[A]: ett 1"
    chat.append(user_entry("fråga 2"))
    _, *seen_by_a = ask(chat, [["ett 2"]])[0][0]
    assert [message["role"] for message in seen_by_a] == ["user", "assistant", "user"]
    assert seen_by_a[2]["content"] == "[B]: två 1\n\n[Användaren]: fråga 2"

def test_agent_reads_a_file_and_then_answers(ask, tmp_path):
    (tmp_path / "a.txt").write_text("hemligt ord: ko", encoding="utf-8")
    chat = [user_entry("fråga")]
    seen = ask(chat, [["Jag tittar.", READ], ["Klart.", {"prompt_tokens": 7}, []]], folder=str(tmp_path))
    assert (chat[1]["text"], chat[1]["steps"]) == ("Jag tittar.\n\nKlart.", ["Läste a.txt"])
    assert seen[1][0][-1] == {"role": "tool", "tool_call_id": "1", "content": "hemligt ord: ko"}
    log = [json.loads(line) for line in (tmp_path / "state.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [entry["kind"] for entry in log] == ["model", "tool", "model"]
    assert (log[1]["result"], log[2]["usage"], len(log[2]["sent"])) == ("hemligt ord: ko", {"prompt_tokens": 7}, 1)

def test_steps_are_limited(ask, tmp_path):
    chat = [user_entry("fråga")]
    seen = ask(chat, [[READ], [READ], ["Klart."]], folder=str(tmp_path), max_steps=3)
    assert [bool(tools) for _, tools in seen] == [True, True, False]
    assert chat[1]["steps"][-1] == "Nådde gränsen på 3 steg"

def test_work_is_kept_when_the_server_fails(ask, tmp_path):
    chat, events = [user_entry("fråga")], []
    ask(chat, [["Jag tittar.", use("list_files")], [Problem("slut på minne")]], folder=str(tmp_path), on_event=events.append)
    assert chat[1]["text"] == "Jag tittar.\n\nslut på minne" == "".join(event.get("text", "") for event in events)
    with pytest.raises(Problem):
        ask(chat, [[Problem("nere")]])

def test_plan_must_be_finished(ask, tmp_path):
    chat = [user_entry("bygg")]
    plan, done = use("make_plan", steps=["ett", "två"]), use("finish_step", result="klart")
    seen = ask(chat, [[plan], [done], ["Allt är klart!"], ["Jag behöver hjälp."]], folder=str(tmp_path))
    assert "Nästa steg: två" in seen[3][0][-1]["content"]
    # Planen finns kvar i nästa svar, och en vanlig fråga leder inte till någon påminnelse.
    assert "- [x] ett\n- [ ] två" in ask([user_entry("hej")], [["hej"]], folder=str(tmp_path))[0][0][-1]["content"]
    # Den som bara får läsa kan inte utföra planen.
    ask(chat, [[plan], ["Här är planen."]], folder=str(tmp_path), tools=["make_plan"])

def test_changes_are_checked(ask, tmp_path):
    write = [use("write_file", path="a.txt", content=text) for text in ("fel", "rätt")]
    settings = {"folder": str(tmp_path), "allow": ["skriv *"], "sandbox": "", "check": "grep rätt a.txt || (echo hittar inte && exit 1)"}
    chat = [user_entry("skriv")]
    seen = ask(chat, [[write[0]], ["Klart."], [write[1]], ["Nu så."]], **settings)
    assert chat[1]["steps"] == ["Skrev a.txt", "Kontrollen hittade fel", "Skrev a.txt", "Kontrollen gick bra"]
    assert "hittar inte" in seen[1][0][-1]["content"] and "hittar inte" in seen[2][0][-1]["content"]

@pytest.mark.parametrize("written, shown", [
    ('<tool_call>\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n</tool_call>', "Klart."),
    ('{"name": "read_file", "parameters": {"path": "a.txt"}}', "Klart."),
    ('Jag tittar. <tool_call>{"name": "read_file", "arguments": "{\'path\': \'a.txt\'}"}', None)])  # fmt: skip
def test_calls_written_as_text(ask, tmp_path, written, shown):
    (tmp_path / "a.txt").write_text("ko")
    chat = [user_entry("fråga")]
    seen = ask(chat, [[*written, []], ["Klart."]], folder=str(tmp_path))
    assert seen[1][0][-1]["content"] == "ko" and chat[1]["text"] == (shown or f"{written}\n\nKlart.")

def test_broken_calls_can_be_repeated(ask, tmp_path):
    folder, chat = str(tmp_path), [user_entry("fråga")]
    answers = [[BrokenCall("trasigt")], ["<tool_call>{oj</tool_call>", []], [[new_call("1", "read_file", '{"path":')]], ["{inte JSON}", []]]
    seen = ask(chat, answers, folder=folder)
    assert "trasigt" in seen[1][0][-1]["content"] and "inte giltig JSON" in seen[2][0][-1]["content"]
    assert "Fel:" in seen[3][0][-1]["content"] and seen[3][0][-2]["tool_calls"][0]["function"]["arguments"] == "{}"
    assert chat[1]["text"].endswith("{inte JSON}")

def test_long_chats_are_summarized(ask, tmp_path):
    chat = [user_entry("x" * 9000), user_entry("ja") | {"author": "a"}, user_entry("sista frågan")]
    seen = ask(chat, [["Kort."], ["Svar."]], context=3000, tools=[])
    assert len(seen[0][0][1]["content"]) < 6100  # även det som ska sammanfattas måste få plats
    assert "Kort." in seen[1][0][1]["content"] and "sista frågan" in seen[1][0][1]["content"] and len(seen[1][0]) == 2
    messages, _ = messages_for("b", [*chat, user_entry("mer")])  # sammanfattningen gäller även för andra och nästa gång
    assert len(messages) == 1 and "Kort." in messages[0]["content"] and "xxx" not in messages[0]["content"]

def test_old_results_are_cleared_first(ask, tmp_path):
    (tmp_path / "a.txt").write_text("x" * 1800)
    chat = [user_entry("läs")]
    seen = ask(chat, [[READ], [READ], [READ], ["Klart."]], context=3000, folder=str(tmp_path), tools=["read_file"])
    assert [message["content"][:3] for message in seen[-1][0] if message["role"] == "tool"] == ["[Re", "[Re", "xxx"]
    assert "summary" not in chat[1]

def part(id=None, name=None, arguments=""):
    return {"tool_calls": [{"index": 0, "id": id, "function": {"name": name, "arguments": arguments}}]}

@pytest.mark.parametrize("status, chunks, expected", [
    (200, [{"content": ""}, {"reasoning": "hmm"}, {"content": "hej "}, {"content": "då"}], "hej då"),
    (200, [part("a", "x", "{}"), part("b", "y", "{}")], [("a", "x", "{}"), ("b", "y", "{}")]),
    (200, [part("a", "x", '{"p'), part(arguments='": 1}')], [("a", "x", '{"p": 1}')]),
    (200, [{"content": "hej"}, {"error": {"message": "slut på minne"}}], Problem("slut på minne")),
    (404, [], Problem("ollama pull m")),
    (400, [{"error": "m does not support tools"}], Problem("kan inte använda verktyg")),
    (500, [{"error": "error parsing tool call: raw='{'"}], BrokenCall("raw=")),
])  # fmt: skip
def test_stream(monkeypatch, status, chunks, expected):
    events = [chunk if "error" in chunk else {"choices": [{"delta": chunk}]} for chunk in chunks]
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    transport = httpx.MockTransport(lambda request: httpx.Response(status, text=body))
    monkeypatch.setattr(model, "client", lambda server: httpx.AsyncClient(transport=transport, base_url=server))
    async def collect():
        *texts, calls = [piece async for piece in model.stream(Agent("A", "m", "", []), [], [])]
        return "".join(texts) or [(call["id"], *call["function"].values()) for call in calls]
    with pytest.raises(type(expected), match=str(expected)) if isinstance(expected, Problem) else nullcontext():
        assert asyncio.run(collect()) == expected

def test_nothing_goes_to_the_cloud(monkeypatch):
    sent = []
    models = {"data": [{"id": "b"}, {"id": "stor:120b-cloud"}, {"id": "a"}]}
    transport = httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200, json=models))
    monkeypatch.setattr(model, "client", lambda server: httpx.AsyncClient(transport=transport, base_url=server))
    assert asyncio.run(list_models("http://192.168.1.5:8080/v1")) == ["a", "b"]
    for server in ("https://8.8.8.8/v1", "http://[2606:4700::1111]/v1"):
        with pytest.raises(Problem, match="internet"):
            asyncio.run(list_models(server))
    with pytest.raises(Problem, match="molnet"):
        asyncio.run(anext(model.stream(Agent("A", "stor:120b-cloud", "", []), [], [])))
    assert len(sent) == 1

def test_files_survive_saving(tmp_path):
    chat = [user_entry("Åäö 🐄\nrad 2"), user_entry("mer")]
    save_chat(chat, tmp_path / "c.json")
    assert (load_chat(tmp_path / "c.json"), load_title(tmp_path / "c.json", 0)) == (chat, "Åäö 🐄")
    agent = Agent("Örjan 🐄", "m", 'Rad 1\n\t"åäö" \\ \x01', ["read_file"], 3, 1e-07, True, "C:\\ko", allow=["kör ls *", "skriv ö"])
    agent.save(tmp_path / "a.toml")
    assert Agent.load(tmp_path / "a.toml") == agent
