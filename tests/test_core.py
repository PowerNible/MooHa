import json, sys

import pytest
from conftest import use

from mooha import Problem, core
from mooha.model import list_models

READ = use("read_file", path="a.txt")

def test_agents_see_the_chat_from_their_own_side(ask):
    seen = ask("question 1", ["one", " 1"])
    assert seen[0].messages == [{"role": "system", "content": "Hi"}, {"role": "user", "content": "question 1"}] and not seen[0].tools
    assert ask("", ["two 1"], id=ask.id, agent="b")[0].messages[1]["content"] == "[User]: question 1\n\n[A]: one 1"
    _, *seen_by_a = ask("question 2", ["one 2"], id=ask.id)[0].messages
    assert [message["role"] for message in seen_by_a] == ["user", "assistant", "user"] and seen_by_a[2]["content"] == "[B]: two 1\n\n[User]: question 2"

def test_agent_reads_a_file_and_then_answers(ask, tmp_path):
    (tmp_path / "a.txt").write_text("secret word: cow", encoding="utf-8")
    seen = ask("question", ["I will look.", READ], ["Done.", {"usage": {"prompt_tokens": 7}}], folder=str(tmp_path))
    assert (ask.entry["text"], ask.entry["steps"]) == ("I will look.\n\nDone.", ["Read a.txt"]) and core.load_chat(ask.id)[1] == ask.entry
    assert seen[1].messages[-1] == {"role": "tool", "tool_call_id": "read_file-1", "content": "secret word: cow"}
    log = [json.loads(line) for line in (core.HOME / f"chats/{ask.id}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [entry["kind"] for entry in log] == ["model", "tool", "model"]
    assert (log[1]["result"], log[2]["usage"], len(log[2]["sent"])) == ("secret word: cow", {"prompt_tokens": 7}, 1)

def test_steps_are_limited(ask, tmp_path):
    seen = ask("question", [READ], [READ], ["Done."], folder=str(tmp_path), max_steps=3)
    assert [bool(question.tools) for question in seen] == [True, True, False] and ask.entry["steps"][-1] == "Reached the limit of 3 steps"

def test_circles_are_broken(ask, tmp_path):
    for name in "abc":
        (tmp_path / name).write_text(name * 200)
    a, b, c = ([use("read_file", path=name)] for name in "abc")
    for calls in ([c, a, a, a, a], [b, a, c, a, c, a, c, a]):
        seen = ask("question", *calls, ["I know enough."], folder=str(tmp_path))
        assert seen[-2].tools and not seen[-1].tools and ask.entry["text"] == "I know enough." and ask.entry["steps"][-1] == "Went around in circles and had to answer"
    ask("question", *[a, b, c] * 5, ["Done."], folder=str(tmp_path))  # this may be needed when memory is short
    assert len(ask.entry["steps"]) == 15

def test_work_is_kept_when_the_server_fails(ask, tmp_path):
    ask("question", ["I will look.", use("list_files")], (500, "out of memory"), folder=str(tmp_path))
    assert ask.entry["text"] == "I will look.\n\nError from the model server: 500 out of memory" == "".join(event.get("text", "") for event in ask.events)

def test_plan_must_be_finished(ask, tmp_path):
    plan, done = use("make_plan", steps=["one", "two"]), use("finish_step", result="done")
    seen = ask("build", [plan], [done], ["All done!"], ["I need help."], folder=str(tmp_path))
    assert "Next step: two" in seen[3].messages[-1]["content"]
    # The plan is still there in the next reply, and an ordinary question does not lead to a reminder.
    assert "- [x] one\n- [ ] two" in ask("hi", ["hi"], id=ask.id, folder=str(tmp_path))[0].messages[-1]["content"]
    ask("plan", [plan], ["Here is the plan."], folder=str(tmp_path), tools=["make_plan"])  # an agent that may only read cannot carry it out

def test_changes_are_checked(ask, tmp_path):
    wrong, right = (use("write_file", path="a.txt", content=text) for text in ("wrong", "right"))
    check = f'"{sys.executable}" -c "import sys; sys.exit(open(\'a.txt\').read() != \'right\' and \'not found\')"'
    seen = ask("write", [wrong], ["Done."], [right], ["There."], folder=str(tmp_path), allow=["write *", "unsandboxed *"], sandbox="", check=check)
    assert ask.entry["steps"] == ["Wrote a.txt", "The check found errors", "Wrote a.txt", "The check passed"]
    assert "not found" in seen[1].messages[-1]["content"] and "not found" in seen[2].messages[-1]["content"]

@pytest.mark.parametrize("written, shown", [
    ('<tool_call>\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n</tool_call>', "Done."),
    ('{"name": "read_file", "parameters": {"path": "a.txt"}}', "Done."),
    ('I will look. <tool_call>{"name": "read_file", "arguments": "{\'path\': \'a.txt\'}"}', None)])
def test_calls_written_as_text(ask, tmp_path, written, shown):
    (tmp_path / "a.txt").write_text("cow")
    assert ask("question", [*written], ["Done."], folder=str(tmp_path))[1].messages[-1]["content"] == "cow"
    assert ask.entry["text"] == (shown or f"{written}\n\nDone.")

def test_broken_calls_can_be_repeated(ask, tmp_path):
    broken = [{"index": 0, "id": "1", "function": {"name": "read_file", "arguments": '{"path":'}}]
    seen = ask("question", (500, "error parsing tool call: raw='{'"), ["<tool_call>{oops</tool_call>"], [broken], ["{not JSON}"], folder=str(tmp_path))
    assert "raw=" in seen[1].messages[-1]["content"] and "not valid JSON" in seen[2].messages[-1]["content"]
    assert "Error:" in seen[3].messages[-1]["content"] and seen[3].messages[-2]["tool_calls"][0]["function"]["arguments"] == "{}"
    assert ask.entry["text"].endswith("{not JSON}")

def test_long_chats_are_summarized(ask):
    ask("x" * 9000, ["yes"], context=9000)
    first, second = ask("last question", ["Short."], ["Answer."], id=ask.id, context=3000, tools=[])
    assert len(first.messages[1]["content"]) < 6100  # what is to be summarized has to fit as well
    assert "Short." in second.messages[1]["content"] and "last question" in second.messages[1]["content"] and len(second.messages) == 2
    _, message = ask("more", ["fine"], id=ask.id, agent="b")[0].messages  # the summary also applies to others and to the next time
    assert "Short." in message["content"] and "xxx" not in message["content"]

def test_old_results_are_cleared_first(ask, tmp_path):
    (tmp_path / "a.txt").write_text("x" * 1800)
    seen = ask("read", [READ], [READ], [READ], ["Done."], context=3000, folder=str(tmp_path), tools=["read_file"])
    assert [message["content"][:3] for message in seen[-1].messages if message["role"] == "tool"] == ["[Cl", "[Cl", "xxx"] and "summary" not in ask.entry

def part(id=None, name=None, arguments=""):
    return [{"index": 0, "id": id, "function": {"name": name, "arguments": arguments}}]

def test_calls_arrive_whole_or_in_parts(ask, tmp_path):
    for name in "ab":
        (tmp_path / name).write_text(f"this is {name}")
    parts = [part("1", "read_file", '{"path": '), part(arguments='"a"}'), part("2", "read_file", '{"path": "b"}')]
    seen = ask("read", ["", {"choices": [{"delta": {"reasoning": "hmm"}}]}, *parts], ["Done."], folder=str(tmp_path))
    assert [(message["tool_call_id"], message["content"]) for message in seen[1].messages[-2:]] == [("1", "this is a"), ("2", "this is b")]

@pytest.mark.parametrize("answer, expected", [
    (["hi", {"error": {"message": "out of memory"}}], "out of memory"), ((404, ""), "ollama pull m"), ((400, "m does not support tools"), "cannot use tools")])
def test_errors_from_the_model_server(ask, answer, expected):
    with pytest.raises(Problem, match=expected):
        ask("question", answer)

def test_nothing_goes_to_the_cloud(ask, model):
    model.answers[:] = [(200, json.dumps({"data": [{"id": "b"}, {"id": "big:120b-cloud"}, {"id": "a"}]}))]
    assert list_models(model.url) == ["a", "b"] and model.seen[0].path == "/v1/models"
    for server in ("https://8.8.8.8/v1", "http://[2606:4700::1111]/v1"):
        with pytest.raises(Problem, match="internet"):
            list_models(server)
    with pytest.raises(Problem, match="cloud"):
        ask("question", model="big:120b-cloud")
    with pytest.raises(Problem, match="Cannot reach"):
        list_models("http://127.0.0.1:9/v1")
    assert len(model.seen) == 0

def test_files_survive_saving(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "HOME", tmp_path / "home")
    id = core.send("Éñü 🐄 \"x\" \\\nline 2")["id"]
    assert core.load_title(core.find("chats", id), 0) == 'Éñü 🐄 "x" \\' and core.load_chat(id)[0]["text"].endswith("\\\nline 2")
    agent = core.Agent(**core.BLANK | {"name": "Zoë 🐄", "system_prompt": 'Line 1\n\t"éñü" \\ \x01', "temperature": 1e-07, "folder": "C:\\cow", "allow": ["run ls *", "write ü"]})
    core.store_agent(tmp_path / "a.toml", agent)
    assert core.load_agent(tmp_path / "a.toml") == agent

def test_the_first_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "HOME", tmp_path / "home")
    core.prepare()
    assert core.load_agent(core.find("agents", "assistant")).name == "Assistant"
    core.delete("agents", "assistant")
    core.prepare()  # it does not come back when the user has deleted it
    assert not list((tmp_path / "home/agents").iterdir())
