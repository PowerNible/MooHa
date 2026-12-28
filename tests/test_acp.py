import json, os, signal, subprocess, sys

import pytest
from conftest import use

from mooha import core

@pytest.mark.parametrize("choice, content", [("yes", "new"), ("no", None), ("cancel", None)])
def test_an_editor_uses_an_agent(model, tmp_path, choice, content):
    folder = tmp_path / "the project"
    folder.mkdir()
    core.store_agent(core.HOME / "agents/a.toml", core.Agent(**core.BLANK | {"name": "A", "model": "m", "server": model.url, "sandbox": ""}))
    model.answers[:] = [["I will write.", use("write_file", path="a.txt", content="new")], ["Done."]]
    editor = subprocess.Popen([sys.executable, "-m", "mooha", "acp", "a"], stdin=-1, stdout=-1, text=True, env=os.environ | {"MOOHA_HOME": str(core.HOME)})
    updates = []
    def send(**message):
        editor.stdin.write(json.dumps(message) + "\n")
        editor.stdin.flush()
    def ask(id, method, **params):
        send(id=id, method=method, params=params)
        while (message := json.loads(editor.stdout.readline())).get("id") != id or "method" in message:
            if message["method"] == "session/update":
                updates.append(message["params"]["update"])
            elif choice == "cancel":
                send(method="session/cancel", params={"sessionId": message["params"]["sessionId"]})
            else:
                send(id=message["id"], result={"outcome": {"outcome": "selected", "optionId": choice}})
        return message
    with editor:
        assert ask(11, "initialize", protocolVersion=1)["result"]["protocolVersion"] == 1
        assert ask(12, "session/load")["error"]["code"] == -32601
        id = ask(13, "session/new", cwd=str(folder), mcpServers=[])["result"]["sessionId"]
        prompt = [{"type": "text", "text": "Change "}, {"type": "resource_link", "name": "a.txt", "uri": (folder / "sub/a b.txt").as_uri()}]
        assert ask(14, "session/prompt", sessionId=id, prompt=prompt)["result"]["stopReason"] == ("cancelled" if choice == "cancel" else "end_turn")
        editor.stdin.close()
    assert model.seen[0].messages[-1]["content"] == "Change sub/a b.txt"
    [chat] = (core.HOME / "chats").glob("*.json")
    assert core.load_chat(chat.stem)[1]["text"] == ("I will write." if choice == "cancel" else "I will write.\n\nDone.")
    assert ((folder / "a.txt").read_text() if (folder / "a.txt").exists() else None) == content
    steps = [update["title"] for update in updates if update["sessionUpdate"] == "tool_call"]
    assert steps == {"yes": ["Wrote a.txt"], "no": ["Could not use write_file: The user said no. Do not try again, but ask what to do instead."], "cancel": []}[choice]

def test_chat_in_the_terminal(model):
    core.store_agent(core.HOME / "agents/a.toml", core.Agent(**core.BLANK | {"name": "A", "model": "m", "server": model.url}))
    model.answers[:] = [["Hello!"], (500, "down"), ["half", "wait"], ["more"]]
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
    chat = subprocess.Popen([sys.executable, "-u", "-m", "mooha", "chat", "a"], stdin=-1, stdout=-1, stderr=-2, env=os.environ | {"MOOHA_HOME": str(core.HOME)}, **group)
    def say(text, until):
        chat.stdin.write(f"{text}\n".encode())
        chat.stdin.flush()
        shown = b""
        while not shown.endswith(until):
            shown += chat.stdout.read(1) or pytest.fail(shown.decode())
        return shown
    with chat:
        assert b"Ctrl+C" in say("hi", b"AI: Hello!") and say("\nmore", b"500 down")
        say("again", b"AI: half")
        if os.name != "nt":  # there is no way to press Ctrl+C from a test on Windows
            chat.send_signal(signal.SIGINT)
            say("go on", b"AI: more")
        chat.kill() if os.name == "nt" else say("exit", b"You: ")
    assert os.name == "nt" or chat.returncode == 0 and model.seen[3].messages[-2]["content"] == "half"
