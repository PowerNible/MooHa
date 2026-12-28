import json, os

import pytest
from conftest import use

from mooha import Problem, core, undo

def write(path, content):
    return use("write_file", path=path, content=content)

@pytest.fixture
def folder(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work/a.txt").write_bytes("é\r\n".encode("cp1252"))
    return tmp_path / "work"

@pytest.fixture
def change(ask, folder):
    """Let an agent answer. What it writes is allowed."""
    def change(*answers, **more):
        ask("go", *answers, **{"folder": str(folder), "sandbox": "", "allow": ["write *"]} | more)
        return ask.id, ask.entry
    return change

def files(folder):
    return {file.relative_to(folder).as_posix(): file.read_bytes() for file in folder.rglob("*") if file.is_file()}

def test_undo_and_redo(change, folder):
    before = files(folder)
    id, entry = change([write("a.txt", "one")], [write("a.txt", "two")], [write("sub/new.txt", "x")], ["Done."])
    after = files(folder)
    assert entry["changes"] == {"id": "1", "files": ["a.txt", "sub/new.txt"], "undone": False} and after.keys() == {"a.txt", "sub/new.txt"}
    for expected, undone in ((before, True), (after, False), (before, True)):
        assert core.undo_changes(id, "1")["undone"] == undone and files(folder) == expected
        assert core.load_chat(id)[1]["changes"]["undone"] == undone
    core.delete("chats", id)
    assert not [*(core.HOME / "chats").iterdir()]

def test_the_model_is_told(change, model):
    id, _ = change([write("a.txt", "one")], ["Done."])
    for told in (False, True, False):
        change(["Yes."], id=id)
        assert ("undone the changes to a.txt" in json.dumps(model.seen[0].messages)) == told
        core.undo_changes(id, "1")
    chat = core.load_chat(id)  # also when the reply is older than a summary
    chat[1]["changes"]["undone"] = True
    messages, _ = core.messages_for("a", [*chat, {"author": "a", "name": "A", "text": "ok", "summary": "Short."}])
    assert messages[0]["content"].startswith("Short.") and "undone the changes" in messages[0]["content"]

def test_later_changes_are_never_lost(change, folder):
    id, _ = change([write("a.txt", "one")], [write("b.txt", "one")], ["Done."])
    change([write("b.txt", "two")], ["Done."], id=id)
    before = files(folder)
    with pytest.raises(Problem, match=r"since then: b\.txt$"):
        core.undo_changes(id, "1")
    assert files(folder) == before
    core.undo_changes(id, "2")
    core.undo_changes(id, "1")  # from the last to the first
    assert files(folder) == {"a.txt": "é\r\n".encode("cp1252")}
    with pytest.raises(Problem, match=r"b\.txt"):
        core.undo_changes(id, "2")
    with pytest.raises(Problem, match="nothing to undo"):
        core.undo_changes(id, "3")

def test_nothing_to_undo(change):
    assert "changes" not in change(["Hi."])[1]
    assert "changes" not in change([write("a.txt", "one")], ["Done."], allow=[])[1]  # the user said no

def test_a_subagents_changes_belong_to_the_reply(ask, folder):
    ask.save("b", folder=str(folder), sandbox="", allow=["write *"])
    before = files(folder)
    ask("go", [write("a.txt", "mine")], [use("delegate", agent="B", task="Write")], [write("a.txt", "theirs")], [write("b.txt", "theirs")], ["Done."], ["All done."],
        folder=str(folder), sandbox="", allow=["write *"], team=["b"])
    assert ask.entry["changes"]["files"] == ["a.txt", "b.txt"]
    core.undo_changes(ask.id, "1")
    assert files(folder) == before

def test_a_stopped_reply_can_be_undone(change, folder, monkeypatch):
    """Even if it is stopped right after the file was written, before there is anything to show."""
    from mooha import Stopped, servers
    monkeypatch.setattr(servers, "new_errors", lambda *_: (_ for _ in ()).throw(Stopped))
    id, entry = change([write("a.txt", "one")])
    assert entry["stopped"] and entry["changes"]["files"] == ["a.txt"]
    core.undo_changes(id, "1")
    assert files(folder) == {"a.txt": "é\r\n".encode("cp1252")}

def test_all_files_or_none(change, folder, monkeypatch):
    id, _ = change([write("a.txt", "one")], [write("b.txt", "one")], ["Done."])
    before, unlink = files(folder), undo.Path.unlink
    def fail(file, **more):
        monkeypatch.setattr(undo.Path, "unlink", unlink)
        raise PermissionError("locked")
    monkeypatch.setattr(undo.Path, "unlink", fail)
    with pytest.raises(Problem, match="locked"):
        core.undo_changes(id, "1")
    assert files(folder) == before and not core.load_chat(id)[1]["changes"]["undone"]

@pytest.mark.skipif(os.name == "nt", reason="links need special permission on Windows")
def test_undo_stays_in_the_folder(change, folder, tmp_path):
    """A command could swap a folder for a link after the reply, to make MooHa write somewhere else."""
    id, _ = change([write("sub/new.txt", "x")], ["Done."])
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret/new.txt").write_text("x")
    (folder / "sub").rename(folder / "old")
    (folder / "sub").symlink_to(tmp_path / "secret")
    with pytest.raises(Problem, match=r"sub/new\.txt"):
        core.undo_changes(id, "1")
    assert (tmp_path / "secret/new.txt").exists()

def test_the_agent_cannot_reach_the_copies(change, folder):
    id, _ = change([write("a.txt", "one")], ["Done."])
    kept = core.HOME / "chats" / f"{id}.undo/1.json"
    saved = kept.read_bytes()
    change([write(f".mooha/../{id}.undo/1.json", "[]")], [write(".mooha/1.json", "[]")], ["Done."], id=id)
    assert kept.read_bytes() == saved
