import json, sys, threading, time

import pytest
from conftest import use

from mooha import core

def give(agent, task="Fix a.txt"):
    return use("delegate", agent=agent, task=task)

def create(name, role="You write tests.\nAlways."):
    return use("create_subagent", name=name, role=role, task="Test it.")

WRITE = use("write_file", path="a.txt", content="new")

def test_a_subagent_gets_a_task(ask, tmp_path):
    ask.save("b", folder=str(tmp_path), allow=["write *"], system_prompt="You fix.")
    main, first, _, last = ask("question", ["I will ask B.", give("B")], [WRITE], ["Fixed", "."], ["Done."], team=["b"])
    # The subagent sees its own role and the task, but not the chat, and it cannot lead others.
    assert first.messages[0]["content"].startswith("You fix.") and "The main agent, A," in first.messages[0]["content"]
    assert first.messages[1:] == [{"role": "user", "content": "Fix a.txt"}] and "write_file" in first.tools and "delegate" not in first.tools
    assert "You are the main agent" in main.messages[0]["content"] and {"delegate", "create_subagent", "make_plan"} <= {*main.tools} and "write_file" not in main.tools
    assert last.messages[-1]["content"] == "Fixed.\n\n[What B really did: Wrote a.txt]\n[Files it changed: a.txt]"
    # The task is a step in the reply of the main agent, and is saved with it.
    card = {"author": "b", "name": "B", "text": "Fixed.", "steps": ["Wrote a.txt"], "task": "Fix a.txt", "done": True}
    assert (ask.entry["name"], ask.entry["text"], ask.entry["steps"]) == ("A", "I will ask B.\n\nDone.", [card]) and core.load_chat(ask.id)[1] == ask.entry
    begun = card | {"text": "", "steps": [], "done": False}
    assert ask.events == [{"text": "I will ask B."}, {"step": begun}, {"step": "Wrote a.txt"}, {"text": "Fixed"}, {"text": "."}, {"done": True}, {"text": "\n\nDone."}]
    log = [json.loads(line) for line in (core.HOME / f"chats/{ask.id}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(entry["kind"], entry.get("agent")) for entry in log] == [("model", None), ("model", "B"), ("tool", "B"), ("model", "B"), ("tool", None), ("model", None)]
    assert ask("next", ["Yes."], id=ask.id)[0].messages[2]["content"] == "I will ask B.\n\nDone."  # the work of the subagents is not repeated in the chat

def test_the_main_agent_knows_its_team(ask, model, tmp_path):
    folder, other = str(tmp_path), tmp_path / "other"
    other.mkdir()
    ask.save("b", folder=folder, tools=["list_files", "read_file", "write_file"], system_prompt="You fix.")
    ask.save("c", folder=str(other), tools=["list_files", "search_web"])
    ask.save("d", tools=["read_file", "write_file", "make_plan"])
    ask.save("e", name="B")  # has the same name as another
    ask.save("f", system_prompt="You draw.")
    ask.save("g", system_prompt="You sing.")
    descriptions, think = {}, core.think
    def watch(agent, messages, tools, *more):
        descriptions.update({tool["function"]["name"]: tool["function"] for tool in tools})
        return think(agent, messages, tools, *more)
    core.think = watch
    try:
        ask("question", [give(" b ")], ["Hi."], [give("X")], ["Done."], team=["f", "b", "c", "d", "e", "gone"], folder=folder)
    finally:
        core.think = think
    about, others = descriptions["delegate"]["description"].split("If none of them suits the task, choose one of these. The user is asked first:")
    assert "- B can read files and change files and run commands. Its role: You fix." in about and "- C can read files and read the web in another folder, other." in about
    assert "- D has no tools" in about and "- F has no tools" in about and others == "\n- G has no tools, so the task must contain everything it needs. Its role: You sing."
    assert descriptions["delegate"]["parameters"]["properties"]["agent"]["enum"] == ["F", "B", "C", "D", "e", "G"]
    assert ask.entry["steps"][1] == "Could not use delegate: There is no agent X. You can choose F, B, C, D, e, G."

@pytest.mark.parametrize("choice, content, rules", [("yes", "new", []), ("always", "new", ["write a.txt"]), ("no", "old", [])])
def test_subagents_ask_by_their_own_rules(ask, tmp_path, choice, content, rules):
    (tmp_path / "a.txt").write_text("old")
    ask.save("b", folder=str(tmp_path))
    seen = ask("question", [give("B")], [WRITE], ["Hm."], ["Done."], team=["b"], folder=str(tmp_path), allow=["write *"], choice=choice)
    assert ask.asked == [("write a.txt", "@@ -1 +1 @@\n-old\n+new")] and (tmp_path / "a.txt").read_text() == content
    assert [core.load_agent(core.find("agents", id)).allow for id in "ab"] == [["write *"], rules]
    assert seen[-1].messages[-1]["content"].endswith("ask what to do instead.]\n[Files it changed: none]" if choice == "no" else "[Files it changed: a.txt]")

def test_plans_and_notes_are_kept_apart(ask, tmp_path):
    ask.save("b", folder=str(tmp_path))
    plan, own, done = use("make_plan", steps=["ask B"]), use("make_plan", steps=["look"]), use("finish_step", result="done")
    # The main agent has no folder, but still has to finish its plan. The subagent's plan is its own, and so are the notes of each task.
    seen = ask("question", [plan], [give("B")], [own], [use("remember", note="cow")], [done], ["Looked."], ["All done!"], [give("B", "Again")], ["Hi."], [done], ["Done."], team=["b"])
    assert "Next step: ask B" in seen[7].messages[-1]["content"] and seen[8].messages[1]["content"] == "Again"
    assert (core.HOME / f"chats/{ask.id}/plan.md").read_text() == "- [x] ask B\n" and (core.HOME / f"chats/{ask.id}/task-1/notes.md").read_text() == "- cow\n"
    core.delete("chats", ask.id)
    assert not list((core.HOME / "chats").iterdir())

def test_many_agents_fit_in_a_small_context(ask):
    for n in range(40):
        ask.save(f"b{n}", system_prompt=f"You are number {n}. " + "x" * 500)
    seen = ask("question", ["Done."], team=[f"b{n}" for n in range(20)], context=4096)
    assert "summary" not in ask.entry and len(seen) == 1

def test_replies_from_subagents_are_kept_when_older_results_are_cleared(ask, tmp_path):
    (tmp_path / "a.txt").write_text("x" * 1800)
    ask.save("b")
    read = use("read_file", path="a.txt")
    seen = ask("question", [read], [give("B")], ["Reply from B."], [create("C")], ["Reply from C."], [read], [read], ["Done."],
               team=["b"], choice="yes", context=4000, folder=str(tmp_path), tools=["read_file"])
    results = [message["content"][:8] for message in seen[-1].messages if message["role"] == "tool"]
    assert results == ["[Cleared", "Reply fr", "Reply fr", "[Cleared", "xxxxxxxx"] and "summary" not in ask.entry

def test_agents_that_can_only_read_are_told_so(ask, tmp_path):
    settings, plan, done = {"folder": str(tmp_path), "tools": ["read_file", "make_plan", "finish_step"]}, use("make_plan", steps=["fix", "test"]), use("finish_step", result="Fixed it")
    truth = "No files have been changed, because you can only read them."
    seen = ask("question", [done], [plan], [done], ["Hm."], **settings)
    assert "You can only read the files" in seen[0].messages[0]["content"] and seen[1].messages[-1]["content"] == f"Error: {truth}"
    assert seen[3].messages[-1]["content"] == f"- [x] fix\n- [ ] test\n\n[{truth}]"
    # The main agent is also told who can. When a subagent has changed something, it can tick off the step.
    ask.save("b", folder=str(tmp_path), allow=["write *"])
    seen = ask("question", [done], [plan], [give("B")], [WRITE], ["Hi."], [done], [done], ["Done."], team=["b"], **settings)
    assert "You cannot change files yourself" in seen[0].messages[0]["content"] and f"{truth} If they have to be changed, use delegate" in seen[1].messages[-1]["content"]
    assert seen[-1].messages[-1]["content"] == "- [x] fix\n- [x] test\n"

def test_the_work_goes_on_when_a_subagent_fails(ask, tmp_path):
    ask.save("b", folder=str(tmp_path))
    seen = ask("question", [give("B")], ["I will look.", use("list_files")], (500, "out of memory"), ["B failed."], team=["b"])
    assert seen[-1].messages[-1]["content"].startswith("Error: Error from the model server: 500 out of memory")
    card, error = ask.entry["steps"]
    assert (card["done"], card["text"], card["steps"]) == (False, "I will look.", ["Looked in the folder"]) and error.startswith("Could not use delegate: ")
    assert ask.entry["text"] == "B failed." and {"done": False} in ask.events

def test_changes_by_subagents_are_checked(ask, tmp_path):
    settings = {"folder": str(tmp_path), "sandbox": "", "allow": ["write *", "unsandboxed *"]}
    check = f'"{sys.executable}" -c "import sys; sys.exit(open(\'a.txt\').read() != \'right\' and \'not found\')"'
    ask.save("b", **settings)
    right = use("write_file", path="a.txt", content="right")
    seen = ask("question", [give("B")], [WRITE], ["Done."], [right], ["There."], team=["b"], **settings, check=check)
    assert "not found" in seen[3].messages[-1]["content"] and ask.entry["steps"][1:] == ["The check found errors", "Wrote a.txt", "The check passed"]
    # A subagent with a check of its own has already used it.
    ask.save("b", **settings, check=check)
    ask("question", [give("B")], [use("write_file", path="a.txt", content="wrong")], ["Oh."], [right], ["Done."], ["There."], team=["b"], **settings, check=check)
    assert ask.entry["steps"][0]["steps"] == ["Wrote a.txt", "The check found errors", "Wrote a.txt", "The check passed"] and len(ask.entry["steps"]) == 1

def test_replies_are_kept_when_memory_is_short(ask, tmp_path):
    (tmp_path / "a.txt").write_text("x" * 1800)
    ask.save("b")
    read = use("read_file", path="a.txt")
    seen = ask("read", [give("B")], ["y" * 600], [read], [read], ["Done."], context=3000, folder=str(tmp_path), tools=["read_file"], team=["b"])
    assert [message["content"][:3] for message in seen[-1].messages if message["role"] == "tool"] == ["yyy", "[Cl", "xxx"] and "summary" not in ask.entry

def test_an_agent_outside_the_team(ask):
    ask.save("b", system_prompt="You fix.")
    seen = ask("question", [give("B", "Fix\nit")], ["Hi."], [give("B")], ["Hi again."], ["Done."], team=[], choice="yes")
    assert ask.asked == [("add B", "Fix it")] and ask.events[0] == {"step": "Added B as a subagent", "added": "b"}  # the user is only asked once
    assert seen[1].messages[0]["content"].startswith("You fix.") and [step if isinstance(step, str) else step["task"] for step in ask.entry["steps"][1:]] == ["Fix\nit", "Fix a.txt"]

def test_a_new_subagent(ask, model, tmp_path):
    settings = {"folder": str(tmp_path), "allow": ["write *"], "context": 9000, "model": "big", "search": "http://localhost:1/?q=", "sandbox": ""}
    seen = ask("question", [create(" Test  writer ")], [WRITE], ["Hi."], [give("Test writer")], ["Hi."], ["Done."], team=[], choice="yes", **settings)
    assert ask.asked == [("create Test writer", "Test it.\nYou write tests.\nAlways.")] and ask.events[0] == {"step": "Added Test writer as a subagent", "added": "agent-test-writer"}
    assert "delegate" not in seen[0].tools and "delegate" in seen[-1].tools and seen[1].messages[0]["content"].startswith("You write tests.")
    made = vars(core.load_agent(core.find("agents", "agent-test-writer")))
    kept = {name: settings[name] for name in ("folder", "context", "model", "search")} | {"server": model.url}
    assert {name: made[name] for name in kept} == kept and made["name"] == "Test writer" and made["allow"] == [] and made["sandbox"] == core.OWN_IMAGE
    assert core.switches(core.Agent(**made)) == {"can_change": False, "can_browse": False} and "read_file" in made["tools"]  # it can only read
    assert "There is no such tool" in seen[2].messages[-1]["content"] and not (tmp_path / "a.txt").exists()
    seen = ask("question", [create("a")], [create("test WRITER")], [create(" ")], [create("X", role=" ")], ["Done."], team=[], choice="yes")
    assert not ask.asked and all("needs a role, and a name that is not taken" in request.messages[-1]["content"] for request in seen[1:])

def test_one_no_is_enough(ask):
    for id in "bc":
        ask.save(id)
    seen = ask("question", [give("C")], [give("C")], [create("X")], [give("B")], ["Hi."], ["Done."], team=["b"])
    assert ask.asked == [("add C", "Fix a.txt")] and ask.entry["steps"][0] == "You said no to C" and "The user said no" in seen[1].messages[-1]["content"]
    assert ["You can choose B." in seen[2].messages[-1]["content"], "There is no such tool" in seen[3].messages[-1]["content"]] == [True, True]
    assert "create_subagent" not in seen[1].tools and [path.stem for path in sorted((core.HOME / "agents").iterdir())] == ["a", "b", "c"]
    ask("question", [create("X")], ["Done."], team=[])
    assert ask.entry["steps"] == ["You said no to X"] and not (core.HOME / "agents/agent-x.toml").exists()

@pytest.mark.parametrize("answers, stop_at", [
    ([[give("B")], ["half", "wait"]], "half"), ([[give("B")], ["Look.", WRITE]], "write a.txt"), ([[give("B")], ["Look.", WRITE], ["half", "wait"]], "half")])
def test_stop_reaches_the_subagent(ask, model, tmp_path, answers, stop_at):
    """While it writes, while it waits for an answer, and when it writes after having got one."""
    for id in "ab":
        ask.save(id, folder=str(tmp_path))
    model.answers[:], questions, reached = answers, len(answers) == 3, threading.Event()
    id = core.send("question")["id"]
    def confirm(rule, detail):
        answer = "yes" if questions else None
        reached.set() if rule == stop_at else None
        with core.running[id].stoppable(lambda: stopped.set()):
            stopped.wait(0 if answer else 5)
        return answer
    def emit(event):
        reached.set() if event.get("text", "").endswith(stop_at) else None
    stopped, entries = threading.Event(), []
    reply = threading.Thread(target=lambda: entries.append(core.answer(id, "a", emit, confirm, ["b"])), daemon=True)
    reply.start()
    assert reached.wait(5)
    time.sleep(0.05)
    core.running[id].stop()
    reply.join(5)
    assert not reply.is_alive() and entries[0]["stopped"] and entries[0]["text"] == "(Interrupted)" and not core.running
    assert not entries[0]["steps"][0]["done"] and entries[0]["steps"][0]["text"].endswith("half" if stop_at == "half" else "Look.")
