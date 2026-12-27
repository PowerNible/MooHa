import asyncio, json, os, sys
from types import SimpleNamespace
import httpx, pytest
from starlette.testclient import TestClient
from mooha import core, tools
from mooha.gui import server
sys.modules.setdefault("webview", SimpleNamespace())  # testerna öppnar inget fönster
from mooha.gui.app import open_socket, use_folder

AGENT = {"name": "Örjan", "model": "m1", "system_prompt": "Hej", "temperature": 0.2, "thinking": True}
say = lambda content="", **more: {"message": {"content": content, **more}}
use = lambda path: say(tool_calls=[{"function": {"name": "read_file", "arguments": {"path": path}}}])

@pytest.fixture
def app(tmp_path, monkeypatch):
    """Hela MooHa mot en låtsad Ollama. answers är vad den ska svara, ett svar per anrop, och asked vad den har fått."""
    def ollama(request):
        app.asked.append(json.loads(request.content or "{}"))
        answer = app.answers.pop(0)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, text="\n".join(map(json.dumps, answer)))
    def call(action, status=200, **given):
        response = app.client.post(f"/api/{action}", json=given)
        assert response.status_code == status
        return [json.loads(line) for line in response.text.splitlines()] if (action, status) == ("send", 200) else response.json()
    monkeypatch.setattr(server, "HOME", tmp_path)
    monkeypatch.setattr(core, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(ollama), base_url="http://x"))
    app = SimpleNamespace(call=call, client=TestClient(server.app, base_url="http://localhost"), asked=[], answers=[], home=tmp_path)
    return app

def test_agents_answer_in_turn_and_see_the_chat_from_their_own_side(app):
    a, b = app.call("save_agent", **AGENT), app.call("save_agent", **AGENT | {"name": "B", "thinking": False})
    app.answers += [[say(thinking="h"), say(thinking="m"), say("ett"), say(" 1")], [say("två 1")], [say("ett 2")]]
    first, *events = app.call("send", text=" fråga 1 ", agents=[a, b])
    entry = {"author": a, "name": "Örjan", "text": "ett 1", "log": [{"thinking": "hm"}], "seconds": 0}
    assert events[:5] == [{"agent": "Örjan"}, {"thinking": "hm"}, {"text": "ett"}, {"text": " 1"}, {"entry": entry}]
    app.call("send", text="fråga 2", id=first["id"], agents=[a])
    assert [entry["text"] for entry in app.call("get_chat", id=first["id"])] == ["fråga 1", "ett 1", "två 1", "fråga 2", "ett 2"]
    alone, seen_by_b, seen_by_a = app.asked
    assert alone == {"model": "m1", "options": {"temperature": 0.2}, "tools": [],
                     "messages": [{"role": "system", "content": "Hej"}, {"role": "user", "content": "fråga 1"}]}
    assert seen_by_b["think"] is False and seen_by_b["messages"][1]["content"] == "[User]: fråga 1\n\n[Örjan]: ett 1"
    assert [message["role"] for message in seen_by_a["messages"]] == ["system", "user", "assistant", "user"]
    assert seen_by_a["messages"][3]["content"] == "[B]: två 1\n\n[User]: fråga 2"

def test_agent_reads_files_and_then_answers(app):
    (app.home / "a.txt").write_text("ko", encoding="utf-8")
    id = app.call("save_agent", **AGENT, folder=f'"{app.home}"')
    app.answers += [[say("Jag tittar."), use("a.txt")], [say(thinking="Ko."), say("Klart.")], [use("a.txt")], [use("b.txt")]]
    entry = app.call("send", text="fråga", agents=[id])[-1]["entry"]
    assert (entry["text"], entry["log"]) == ("Jag tittar.\n\nKlart.", [{"step": "Read a.txt", "result": "ko"}, {"thinking": "Ko."}])
    assert app.asked[1]["messages"][-1] == {"role": "tool", "tool_name": "read_file", "content": "ko"}
    file = app.home / f"agents/{id}.toml"
    file.write_text(file.read_text(encoding="utf-8").replace("max_steps = 10", "max_steps = 2"), encoding="utf-8")
    app.call("send", text="fråga", agents=[id])  # max_steps gör att det alltid slutar med ett svar
    assert [len(asked["tools"]) for asked in app.asked] == [2, 2, 2, 0]

@pytest.mark.parametrize("status, answer, expected", [(200, [say("halvt"), {"error": "slut på minne"}], "slut på minne"),
    (404, [{"error": "model 'm1' not found"}], "ollama pull m1"), (400, [{"error": "m1 does not support tools"}], "cannot read files")])
def test_failed_answer_is_explained_and_not_kept(app, status, answer, expected):
    app.answers.append(httpx.Response(status, text="\n".join(map(json.dumps, answer))))
    first, *_, last = app.call("send", text="fråga", agents=[app.call("save_agent", **AGENT)])
    assert expected in last["error"] and len(app.call("get_chat", id=first["id"])) == 1

@pytest.mark.parametrize("written, saved", [(say("halvt"), ["", "halvt"]), (say(), [""]), (say(thinking="hm"), ["", ""])])
def test_stop_keeps_what_was_written(app, written, saved):
    async def slow():
        yield json.dumps(written).encode() + b"\n"
        await asyncio.sleep(60)
    async def run(given):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(server.app), base_url="http://localhost/api") as http:
            answer = asyncio.create_task(http.post("/send", json=given))
            await asyncio.sleep(0.1)
            assert (await http.post("/send", json=given)).status_code == 400  # bara en i taget
            await http.post("/stop", json={"id": given["id"]})
            await asyncio.wait_for(answer, 5)
    app.answers.append(httpx.Response(200, content=slow()))
    id, agent = app.call("send", text="fråga", agents=[])[0]["id"], app.call("save_agent", **AGENT)
    asyncio.run(run({"id": id, "agents": [agent, agent]}))  # den andra ska aldrig börja
    assert [entry["text"].replace("fråga", "") for entry in app.call("get_chat", id=id)] == saved and not server.running

def test_agents_are_files(app):
    first, second = app.call("save_agent", **AGENT), app.call("save_agent", **AGENT)
    assert (first, second) == ("agent-orjan", "agent-orjan-2")
    agent = core.Agent(**core.AGENT | {"name": "Örjan 🐄", "system_prompt": 'Rad 1\n\t"åäö" \\ \x01', "temperature": 1e-07, "max_steps": 3})
    core.save_agent(agent, app.home / "agents/a.toml")
    assert core.load_agent(app.home / "agents/a.toml") == agent
    app.call("save_agent", id="a", **AGENT)
    assert vars(core.load_agent(app.home / "agents/a.toml")) == core.AGENT | AGENT | {"max_steps": 3}
    app.call("delete", kind="agents", id="a")
    assert [agent["id"] for agent in app.call("get_all")["agents"]] == [second, first]

@pytest.mark.parametrize("change", [{"temperature": 3}, {"temperature": "x"}, {"name": "  "}, {"model": ""}, {"folder": "agents"},
                                    {"folder": "/saknas"}, {"id": "../a"}, {"id": "saknas"}])
def test_bad_settings_are_rejected(app, change):
    app.call("save_agent", 400, **AGENT | change)
    assert app.call("get_all")["agents"] == []

def test_chats_are_separate_and_latest_comes_first(app):
    first, second = (app.call("send", text=text, agents=[])[0]["id"] for text in ("ett 🐄\nrad 2", "två"))
    titles = lambda: [chat["title"] for chat in app.call("get_all")["chats"]]
    (app.home / "chats/trasig.json").write_text("{")
    os.utime(app.home / f"chats/{first}.json", (1, 1))
    assert titles() == ["två", "ett 🐄"]
    os.utime(app.home / f"chats/{second}.json", (2, 2))
    app.call("send", text="mer", id=first, agents=[])
    assert titles() == ["ett 🐄", "två"] and [len(app.call("get_chat", id=id)) for id in (first, second)] == [2, 1]
    app.call("delete", kind="chats", id=first)
    for id in (first, "trasig"): app.call("get_chat", 400, id=id)
    app.call("send", 400, text="  ", agents=[])
    # Samtal från version 0.1 går att öppna, och ett tomt svar skickas inte vidare.
    agent, old = app.call("save_agent", **AGENT), {"author": "agent-orjan", "name": "A", "text": " "}
    (app.home / "chats/c.json").write_text(json.dumps({"entries": [old | {"steps": ["Läste a.txt"]}]}), encoding="utf-8")
    assert app.call("get_chat", id="c") == [old | {"log": [{"step": "Läste a.txt"}]}]
    app.answers.append([say("hej")])
    app.call("send", text="hej", id="c", agents=[agent])
    assert [message["role"] for message in app.asked[0]["messages"]] == ["system", "user"]

def test_only_our_own_pages_are_served_and_other_sites_are_kept_out(app):
    app.answers.append([{"models": [{"name": "b"}, {"name": "a"}]}])
    assert app.call("list_models") == ["a", "b"]
    for headers in ({"content-type": "text/plain"}, {"content-type": "application/json", "host": "ond.se"}):
        assert app.client.post("/api/send", content='{"text": "hej", "agents": []}', headers=headers).status_code == 400
    assert app.client.get("/server.py").status_code == 404 and app.call("get_all")["chats"] == []
    assert app.client.get("/app.js").headers["content-type"].startswith("text/javascript")

@pytest.fixture
def run(tmp_path):
    (tmp_path / "hemlig.txt").write_text("hemlig")
    (tmp_path / "mapp/under").mkdir(parents=True)
    for name, data in {"a.txt": "rad 1\nåäö".encode(), "bild.png": b"\x89PNG\0", "gammal.txt": "åäö".encode("cp1252")}.items():
        (tmp_path / "mapp" / name).write_bytes(data)
    return lambda name="read_file", allowed=tuple(tools.TOOLS), **given: tools.run_tool(name, given, allowed, tmp_path / "mapp")

def test_only_files_in_the_folder_can_be_read(run, tmp_path):
    assert run(path="a.txt") == ("Read a.txt", "rad 1\nåäö") and run(path="gammal.txt")[1] == "åäö"
    assert run("list_files") == ("Looked in the folder", "under/\na.txt\nbild.png\ngammal.txt")
    assert run("list_files", path="under")[1] == "[The folder is empty]"
    for path in ("../hemlig.txt", "under/../../hemlig.txt", str(tmp_path / "hemlig.txt")): assert "inside the folder" in run(path=path)[1]
    (tmp_path / "mapp2").mkdir()  # börjar på samma sätt som mappens namn
    try:
        for name, target in {"länk.txt": "hemlig.txt", "uppåt": "", "granne": "mapp2"}.items():
            (tmp_path / "mapp" / name).symlink_to(tmp_path / target, target_is_directory=not target.endswith("txt"))
    except OSError: pytest.skip("länkar kräver särskild behörighet i Windows")
    for path in ("länk.txt", "uppåt/hemlig.txt", "granne"):
        assert "outside" in run(path=path)[1] and "outside" in run("list_files", path=path)[1]

def test_long_file_is_read_in_parts(run, tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "MAX_CHARS", 20)
    lines, seen, start = [*(f"rad {n}" for n in range(1, 8)), "x" * 50, "slut"], [], "1"
    (tmp_path / "mapp/lång.txt").write_text("\n".join(lines))
    while start:
        part, _, start = run(path="lång.txt", start_line=start)[1].rstrip(".]").partition("start_line=")
        seen += [line for line in part.split("\n") if not line.startswith("[Lines")]
    assert seen == [*lines[:7], "x" * 20 + " [line shortened]", "slut"]

@pytest.mark.parametrize("given", [{}, {"path": "a.txt", "start_line": "x"}, {"path": "\0"}, {"path": "bild.png"}, {"path": "saknas"},
                                   {"path": "a.txt", "start_line": 9}, {"path": "a.txt", "allowed": ["list_files"]}])
def test_mistakes_become_an_error_message(run, given): assert run(**given)[1].startswith("Error:")

def test_desktop_app(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "HOME", None)
    (tmp_path / "start").mkdir()
    (tmp_path / "start/a.toml").write_text("start")
    use_folder(tmp_path / "hem", tmp_path / "start")
    (tmp_path / "hem/agents/a.toml").write_text("ändrad", encoding="utf-8")
    use_folder(tmp_path / "hem", tmp_path / "start")  # startagenten läggs bara in en gång
    assert (server.HOME / "agents/a.toml").read_text(encoding="utf-8") == "ändrad"
    with open_socket() as first, open_socket() as second: assert first.getsockname()[1] != second.getsockname()[1]
