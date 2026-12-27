import asyncio
import json
import sys
from contextlib import nullcontext

import httpx
import pytest

from mooha import Problem, core, model
from mooha.core import Agent, load_chat, load_title, messages_for, prepare_home, reply, save_chat, user_entry
from mooha.model import BrokenCall, list_models, new_call
from mooha.tools import TOOLS

def use(name, id="1", **arguments):
    return [new_call(id, name, json.dumps(arguments))]

READ = use("read_file", path="a.txt")

@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Let an agent reply with what is in answers, one answer per call to the model. Returns the calls."""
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
        agent = Agent(**{"name": agent_id.upper(), "model": "m", "system_prompt": "Hi", "tools": list(TOOLS)} | settings)
        chat.append(asyncio.run(reply(chat, agent_id, agent, tmp_path / "state", on_event, confirm)))
        assert len(seen) == len(answers)
        return seen
    return ask

def test_agents_see_the_chat_from_their_own_side(ask):
    chat = [user_entry("question 1")]
    assert ask(chat, [["one", " 1"]])[0] == ([{"role": "system", "content": "Hi"}, {"role": "user", "content": "question 1"}], [])
    assert ask(chat, [["two 1"]], "b")[0][0][1]["content"] == "[User]: question 1\n\n[A]: one 1"
    chat.append(user_entry("question 2"))
    _, *seen_by_a = ask(chat, [["one 2"]])[0][0]
    assert [message["role"] for message in seen_by_a] == ["user", "assistant", "user"]
    assert seen_by_a[2]["content"] == "[B]: two 1\n\n[User]: question 2"

def test_agent_reads_a_file_and_then_answers(ask, tmp_path):
    (tmp_path / "a.txt").write_text("secret word: cow", encoding="utf-8")
    chat = [user_entry("question")]
    seen = ask(chat, [["I will look.", READ], ["Done.", {"prompt_tokens": 7}, []]], folder=str(tmp_path))
    assert (chat[1]["text"], chat[1]["steps"]) == ("I will look.\n\nDone.", ["Read a.txt"])
    assert seen[1][0][-1] == {"role": "tool", "tool_call_id": "1", "content": "secret word: cow"}
    log = [json.loads(line) for line in (tmp_path / "state.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [entry["kind"] for entry in log] == ["model", "tool", "model"]
    assert (log[1]["result"], log[2]["usage"], len(log[2]["sent"])) == ("secret word: cow", {"prompt_tokens": 7}, 1)

def test_steps_are_limited(ask, tmp_path):
    chat = [user_entry("question")]
    seen = ask(chat, [[READ], [READ], ["Done."]], folder=str(tmp_path), max_steps=3)
    assert [bool(tools) for _, tools in seen] == [True, True, False]
    assert chat[1]["steps"][-1] == "Reached the limit of 3 steps"

def test_work_is_kept_when_the_server_fails(ask, tmp_path):
    chat, events = [user_entry("question")], []
    ask(chat, [["I will look.", use("list_files")], [Problem("out of memory")]], folder=str(tmp_path), on_event=events.append)
    assert chat[1]["text"] == "I will look.\n\nout of memory" == "".join(event.get("text", "") for event in events)
    with pytest.raises(Problem):
        ask(chat, [[Problem("down")]])

def test_plan_must_be_finished(ask, tmp_path):
    chat = [user_entry("build")]
    plan, done = use("make_plan", steps=["one", "two"]), use("finish_step", result="done")
    seen = ask(chat, [[plan], [done], ["All done!"], ["I need help."]], folder=str(tmp_path))
    assert "Next step: two" in seen[3][0][-1]["content"]
    # The plan is still there in the next reply, and an ordinary question does not lead to a reminder.
    assert "- [x] one\n- [ ] two" in ask([user_entry("hi")], [["hi"]], folder=str(tmp_path))[0][0][-1]["content"]
    # An agent that may only read cannot carry out the plan.
    ask(chat, [[plan], ["Here is the plan."]], folder=str(tmp_path), tools=["make_plan"])

def test_changes_are_checked(ask, tmp_path):
    write = [use("write_file", path="a.txt", content=text) for text in ("wrong", "right")]
    check = f'"{sys.executable}" -c "import sys; sys.exit(open(\'a.txt\').read() != \'right\' and \'not found\')"'
    settings = {"folder": str(tmp_path), "allow": ["write *", "unsandboxed *"], "sandbox": "", "check": check}
    chat = [user_entry("write")]
    seen = ask(chat, [[write[0]], ["Done."], [write[1]], ["There."]], **settings)
    assert chat[1]["steps"] == ["Wrote a.txt", "The check found errors", "Wrote a.txt", "The check passed"]
    assert "not found" in seen[1][0][-1]["content"] and "not found" in seen[2][0][-1]["content"]

@pytest.mark.parametrize("written, shown", [
    ('<tool_call>\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n</tool_call>', "Done."),
    ('{"name": "read_file", "parameters": {"path": "a.txt"}}', "Done."),
    ('I will look. <tool_call>{"name": "read_file", "arguments": "{\'path\': \'a.txt\'}"}', None)])  # fmt: skip
def test_calls_written_as_text(ask, tmp_path, written, shown):
    (tmp_path / "a.txt").write_text("cow")
    chat = [user_entry("question")]
    seen = ask(chat, [[*written, []], ["Done."]], folder=str(tmp_path))
    assert seen[1][0][-1]["content"] == "cow" and chat[1]["text"] == (shown or f"{written}\n\nDone.")

def test_broken_calls_can_be_repeated(ask, tmp_path):
    folder, chat = str(tmp_path), [user_entry("question")]
    answers = [[BrokenCall("broken")], ["<tool_call>{oops</tool_call>", []], [[new_call("1", "read_file", '{"path":')]], ["{not JSON}", []]]
    seen = ask(chat, answers, folder=folder)
    assert "broken" in seen[1][0][-1]["content"] and "not valid JSON" in seen[2][0][-1]["content"]
    assert "Error:" in seen[3][0][-1]["content"] and seen[3][0][-2]["tool_calls"][0]["function"]["arguments"] == "{}"
    assert chat[1]["text"].endswith("{not JSON}")

def test_long_chats_are_summarized(ask, tmp_path):
    chat = [user_entry("x" * 9000), user_entry("yes") | {"author": "a"}, user_entry("last question")]
    seen = ask(chat, [["Short."], ["Answer."]], context=3000, tools=[])
    assert len(seen[0][0][1]["content"]) < 6100  # what is to be summarized has to fit as well
    assert "Short." in seen[1][0][1]["content"] and "last question" in seen[1][0][1]["content"] and len(seen[1][0]) == 2
    messages, _ = messages_for("b", [*chat, user_entry("more")])  # the summary also applies to others and to the next time
    assert len(messages) == 1 and "Short." in messages[0]["content"] and "xxx" not in messages[0]["content"]

def test_old_results_are_cleared_first(ask, tmp_path):
    (tmp_path / "a.txt").write_text("x" * 1800)
    chat = [user_entry("read")]
    seen = ask(chat, [[READ], [READ], [READ], ["Done."]], context=3000, folder=str(tmp_path), tools=["read_file"])
    assert [message["content"][:3] for message in seen[-1][0] if message["role"] == "tool"] == ["[Cl", "[Cl", "xxx"]
    assert "summary" not in chat[1]

def part(id=None, name=None, arguments=""):
    return {"tool_calls": [{"index": 0, "id": id, "function": {"name": name, "arguments": arguments}}]}

@pytest.mark.parametrize("status, chunks, expected", [
    (200, [{"content": ""}, {"reasoning": "hmm"}, {"content": "good"}, {"content": "bye"}], "goodbye"),
    (200, [part("a", "x", "{}"), part("b", "y", "{}")], [("a", "x", "{}"), ("b", "y", "{}")]),
    (200, [part("a", "x", '{"p'), part(arguments='": 1}')], [("a", "x", '{"p": 1}')]),
    (200, [{"content": "hi"}, {"error": {"message": "out of memory"}}], Problem("out of memory")),
    (404, [], Problem("ollama pull m")),
    (400, [{"error": "m does not support tools"}], Problem("cannot use tools")),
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
    models = {"data": [{"id": "b"}, {"id": "big:120b-cloud"}, {"id": "a"}]}
    transport = httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200, json=models))
    monkeypatch.setattr(model, "client", lambda server: httpx.AsyncClient(transport=transport, base_url=server))
    assert asyncio.run(list_models("http://192.168.1.5:8080/v1")) == ["a", "b"]
    for server in ("https://8.8.8.8/v1", "http://[2606:4700::1111]/v1"):
        with pytest.raises(Problem, match="internet"):
            asyncio.run(list_models(server))
    with pytest.raises(Problem, match="cloud"):
        asyncio.run(anext(model.stream(Agent("A", "big:120b-cloud", "", []), [], [])))
    assert len(sent) == 1

def test_files_survive_saving(tmp_path):
    chat = [user_entry("Éñü 🐄\nline 2"), user_entry("more")]
    save_chat(chat, tmp_path / "c.json")
    assert (load_chat(tmp_path / "c.json"), load_title(tmp_path / "c.json", 0)) == (chat, "Éñü 🐄")
    agent = Agent("Zoë 🐄", "m", 'Line 1\n\t"éñü" \\ \x01', ["read_file"], 3, 1e-07, True, "C:\\cow", allow=["run ls *", "write ü"])
    agent.save(tmp_path / "a.toml")
    assert Agent.load(tmp_path / "a.toml") == agent

def test_the_first_agent(tmp_path):
    assert Agent.load(prepare_home(tmp_path / "home") / "agents/assistant.toml").name == "Assistant"
    (tmp_path / "home/agents/assistant.toml").unlink()
    assert not list((prepare_home(tmp_path / "home") / "agents").iterdir())  # it does not come back when the user has deleted it
