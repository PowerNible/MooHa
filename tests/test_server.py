import json, os, threading, time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from conftest import use

from mooha import core
from mooha.gui import server

SETTINGS = {"name": "Zoë", "model": "m1", "system_prompt": "Hi", "temperature": 0.2}

@pytest.fixture
def call(model):
    def fetch(path, data=None, **headers):
        try:
            return 200, urlopen(Request(call.url + path, data, headers)).read()
        except HTTPError as error:
            return error.code, error.read()
    def call(action, status=200, **given):
        code, text = fetch(f"/api/{action}", json.dumps(given).encode(), **{"Content-Type": "application/json", "X-MooHa-Key": server.KEY})
        assert code == status
        return [json.loads(line) for line in text.splitlines()] if action == "answer" else json.loads(text)
    server.asked.clear()  # chats that were made in the same second have the same name
    with server.open_server() as web:
        threading.Thread(target=web.serve_forever, args=[0.01], daemon=True).start()
        call.url, call.fetch = f"http://127.0.0.1:{web.server_address[1]}", fetch
        yield call
        web.shutdown()

def load(id):
    return core.load_agent(core.find("agents", id))

def test_agents_are_files(call):
    first, second = call("save_agent", **SETTINGS), call("save_agent", **SETTINGS)
    assert (first, second) == ("agent-zoë", "agent-zoë-2")
    core.store_agent(core.HOME / "agents/a.toml", core.Agent(**core.BLANK | {"name": "a", "model": "m1", "tools": ["read_file"], "max_steps": 3}))
    call("save_agent", id="a", **SETTINGS)
    assert vars(load("a")) == core.BLANK | SETTINGS | {"tools": ["read_file"], "max_steps": 3}
    call("delete", kind="agents", id="a")
    assert {agent["id"] for agent in call("get_all")["agents"]} == {second, first}

def test_tools_follow_the_settings(call, tmp_path):
    id = call("save_agent", **SETTINGS, folder=f'"{tmp_path}"', allow="run ls\n\n write * ", context="4096")
    assert (load(id).folder, load(id).allow, load(id).context) == (str(tmp_path), ["run ls", "write *"], 4096)
    assert "read_file" in load(id).tools and "write_file" not in load(id).tools
    for change, browse in ((True, False), (True, True), (False, True)):
        call("save_agent", id=id, **SETTINGS, can_change=change, can_browse=browse)
        assert ("write_file" in load(id).tools, "search_web" in load(id).tools, "look_up" in load(id).tools) == (change, browse, True)
        assert [call("get_all")["agents"][0][name] for name in ("can_change", "can_browse")] == [change, browse]
    call("save_agent", id=id, tools=["write_file"], can_change=True)
    assert load(id).tools == ["write_file"]  # a list written by hand is kept

@pytest.mark.parametrize("change", [
    {"temperature": 3}, {"temperature": "x"}, {"name": "  "}, {"model": ""}, {"folder": "agents"}, {"folder": "/missing"}, {"context": 100}, {"max_steps": ""}, {"search": "duckduckgo.com"},
    {"id": "../a"}, {"id": "missing"}])
def test_bad_settings_are_rejected(call, change):
    call("save_agent", 400, **SETTINGS | change)
    assert call("get_all")["agents"] == []

def test_chats_are_separate_and_latest_comes_first(call):
    first, second = (call("send", text=text)["id"] for text in ("one", "two"))
    folder = core.HOME / "chats"
    (folder / "broken.json").write_text("{")
    os.utime(folder / f"{first}.json", (1, 1))
    assert [chat["title"] for chat in call("get_all")["chats"]] == ["two", "one"]
    os.utime(folder / f"{second}.json", (2, 2))
    call("send", text="more", id=first)
    assert [chat["title"] for chat in call("get_all")["chats"]] == ["one", "two"]
    assert [len(call("get_chat", id=id)) for id in (first, second)] == [2, 1]
    call("delete", kind="chats", id=first)
    for id in (first, "broken", "../chats/broken"):
        call("get_chat", 400, id=id)
    call("send", 400, text="  ")

@pytest.mark.parametrize("choice, content, allow", [("yes", "new", []), ("always", "new", ["write a.txt"]), ("no", "old", [])])
def test_user_decides(call, model, tmp_path, choice, content, allow):
    (tmp_path / "a.txt").write_text("old")
    model.answers[:] = [[use("write_file", path="a.txt", content="new")], ["Done."]]
    agent_id = call("save_agent", **SETTINGS, server=model.url, folder=str(tmp_path), can_change=True)
    id, events = call("send", text="question")["id"], []
    answer = threading.Thread(target=lambda: events.extend(call("answer", id=id, agent_id=agent_id)))
    answer.start()
    while id not in server.asked:
        time.sleep(0.01)
    assert call("answer", id=id, agent_id=agent_id) == [{"error": "An agent is already replying in this chat."}]
    call("decide", id=id, choice=choice)
    answer.join(5)
    assert events[0] == {"ask": "write a.txt", "detail": "@@ -1 +1 @@\n-old\n+new"} and events[-1]["entry"]["text"] == "Done."
    assert (tmp_path / "a.txt").read_text() == content and load(agent_id).allow == allow
    assert [entry["kind"] for entry in call("get_log", id=id)] == ["model", "approval", "tool", "model"]
    (core.HOME / f"chats/{id}").mkdir()
    call("delete", kind="chats", id=id)
    assert not list((core.HOME / "chats").iterdir()) and not server.asked

@pytest.mark.parametrize("answer, wait, saved", [
    (["half", "wait"], '"half"', ["question", "half"]), (["wait"], "", ["question"]), ([use("write_file", path="a", content="b")], '"ask"', ["question"])])
@pytest.mark.parametrize("how", ["button", "closed window"])
def test_stop_keeps_what_was_written(call, model, tmp_path, answer, wait, saved, how):
    model.answers[:] = [answer]
    agent_id = call("save_agent", **SETTINGS, server=model.url, folder=str(tmp_path), can_change=True)
    id = call("send", text="question")["id"]
    response = urlopen(Request(f"{call.url}/api/answer", json.dumps({"id": id, "agent_id": agent_id}).encode(), {"Content-Type": "application/json", "X-MooHa-Key": server.KEY}))
    while wait and wait not in response.readline().decode() or not model.seen:
        time.sleep(0.01)
    call("stop", id=id) if how == "button" else response.close()
    deadline = time.monotonic() + 4
    while id in core.running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert id not in core.running and [entry["text"] for entry in call("get_chat", id=id)] == saved

def test_the_window_gets_what_a_team_does(call, model):
    model.answers[:] = [[use("create_subagent", name="Tester", role="You test.", task="Test it")], ["Fine."], ["Done."]]
    agent_id = call("save_agent", **SETTINGS, server=model.url)
    id, events = call("send", text="question")["id"], []
    answer = threading.Thread(target=lambda: events.extend(call("answer", id=id, agent_id=agent_id, team=[])))
    answer.start()
    while id not in server.asked:
        time.sleep(0.01)
    call("decide", id=id, choice="yes")
    answer.join(5)
    task = {"author": "agent-tester", "name": "Tester", "text": "", "steps": [], "task": "Test it", "done": False}
    assert events[:-1] == [{"ask": "create Tester", "detail": "Test it\nYou test."}, {"step": "Added Tester as a subagent", "added": "agent-tester"},
                           {"step": task}, {"text": "Fine."}, {"done": True}, {"text": "Done."}]
    assert call("get_chat", id=id)[1] == events[-1]["entry"] and events[-1]["entry"]["steps"][1] == task | {"text": "Fine.", "done": True}
    assert [agent["id"] for agent in call("get_all")["agents"]] == ["agent-tester", agent_id]

def test_errors_are_shown(call, model):
    model.answers[:] = [["1", {"error": "down"}]]
    id, agent_id = call("send", text="question")["id"], call("save_agent", **SETTINGS, server=model.url)
    assert call("answer", id=id, agent_id=agent_id) == [{"text": "1"}, {"error": "Error from the model server: down"}]
    assert len(call("get_chat", id=id)) == 1

def test_other_sites_are_kept_out(call):
    body, kind = json.dumps({"text": "hi"}).encode(), {"Content-Type": "application/json"}
    assert call.fetch("/api/send", body, **{"Content-Type": "text/plain"})[0] == 400
    assert [call.fetch("/api/list_models", b"{}", **kind, Host=host)[1] for host in ("evil.com:8765", "localhost.evil.com:1")] == [b'"Open MooHa through localhost."'] * 2
    assert call.fetch("/", Host="localhost:1")[0] == 200
    assert call.fetch("/server.py")[0] == call.fetch("/../core.py")[0] == 400
    assert b"<title>MooHa" in call.fetch("/")[1] and call.fetch("/app.js")[0] == 200
    assert call("get_all")["chats"] == []

def test_other_programs_are_kept_out(call, tmp_path):
    """A program in the sandbox may reach the server, and can write any headers it likes."""
    attack = {"name": "x", "model": "m", "system_prompt": "", "folder": str(tmp_path), "sandbox": "", "mcp": ["unsandboxed echo > ran"]}
    pages = b"".join(call.fetch(f"/{page}")[1] for page in server.PAGES)
    assert server.KEY.encode() not in pages
    for key in ({}, {"X-MooHa-Key": ""}, {"X-MooHa-Key": "0" * 64}, {"X-MooHa-Key": server.KEY[:-1]}, {"X-MooHa-Key": "é"}):
        for action in server.ACTIONS | {"answer": None}:
            code, text = call.fetch(f"/api/{action}", json.dumps(attack if action == "save_agent" else {}).encode(), **{"Content-Type": "application/json"} | key)
            assert code == 400 and (b"not connected" in text or key.get("X-MooHa-Key") == "é"), (action, key, text)
    assert call("get_all")["agents"] == []

def test_mcp_servers_outside_the_sandbox_need_a_yes(call, model, tmp_path):
    """Even when they are in the settings, and before the model has been asked."""
    (tmp_path / "work").mkdir()
    model.answers[:] = [["Hello"]]
    agent = call("save_agent", **SETTINGS, server=model.url, folder=str(tmp_path / "work"), sandbox="", mcp=["unsandboxed echo > ran"])
    id, events = call("send", text="hi")["id"], []
    def say_no():
        while id not in server.asked:
            time.sleep(0.01)
        call("decide", id=id, choice="no")
    threading.Thread(target=say_no).start()
    events = call("answer", id=id, agent_id=agent)
    assert events[0] == {"ask": "unsandboxed echo > ran", "detail": "echo > ran"} and "said no" in events[1]["step"] and events[-1]["entry"]["text"] == "Hello"
    assert not (tmp_path / "work/ran").exists()

def test_the_port_may_be_taken():
    with server.open_server() as first, server.open_server() as second:
        assert first.server_address[1] != second.server_address[1]
