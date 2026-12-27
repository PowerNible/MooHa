import asyncio
import json
import shutil
import subprocess
import sys

import httpx
import pytest

from mooha import mcp, sandbox
from mooha.bench import Bench, allowed
from mooha.core import Agent
from mooha.tools import TOOLS

IMAGE = "python:3.13-slim"

@pytest.fixture
def folder(tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    (tmp_path / "folder/sub").mkdir(parents=True)
    (tmp_path / "folder/a.txt").write_text("line 1\néñü", encoding="utf-8")
    (tmp_path / "folder/image.png").write_bytes(b"\x89PNG\0")
    (tmp_path / "folder/old.txt").write_bytes("éñü\r\nend\r\n".encode("cp1252"))
    return tmp_path / "folder"

@pytest.fixture
def bench(folder, tmp_path):
    """A workbench where the user says yes, and where the questions are saved in asked."""
    async def confirm(rule, detail):
        bench.asked.append((rule, detail))
        return bench.says_yes
    bench = Bench(Agent("A", "m", "", list(TOOLS), folder=str(folder), sandbox=""), tmp_path / "chats/1", confirm)
    bench.asked, bench.says_yes = [], True
    return bench

@pytest.fixture
def run(bench):
    return lambda name="read_file", **given: asyncio.run(bench.run({"name": name, "arguments": json.dumps(given)}))

def test_read_and_list(run):
    assert run(path="a.txt") == ("line 1\néñü", "Read a.txt")
    assert run(path="old.txt")[0] == "éñü\nend"
    assert run("list_files") == ("sub/\na.txt\nimage.png\nold.txt", "Looked in the folder")
    assert run("list_files", path="sub")[0] == "[The folder is empty]"

def test_nothing_outside_the_folder(run, folder, tmp_path):
    for path in ("../secret.txt", "sub/../../secret.txt", str(tmp_path / "secret.txt"), ".mooha/../../secret.txt"):
        assert "inside the folder" in run(path=path)[0]
    (tmp_path / "folder2").mkdir()  # starts the same way as the name of the folder
    try:
        for name, target in {"link.txt": "secret.txt", "up": "", "neighbor": "folder2"}.items():
            (folder / name).symlink_to(tmp_path / target, target_is_directory=not target.endswith("txt"))
    except OSError:
        pytest.skip("links need special permission on Windows")
    for path in ("link.txt", "up/secret.txt", "neighbor"):
        for name, more in {"read_file": {}, "list_files": {}, "search_files": {"query": "secret"}, "write_file": {"content": "x"}}.items():
            assert "outside" in run(name, path=path, **more)[0]
    assert run("search_files", query="secret")[0] == "[No matches]"

def test_long_file_is_read_in_parts(run, folder, bench):
    bench.limit = 20
    lines = [*(f"line {n}" for n in range(1, 8)), "x" * 50, "end"]
    (folder / "long.txt").write_text("\n".join(lines))
    seen, start = [], "1"
    while start:
        part, _, start = run(path="long.txt", start_line=start)[0].rstrip(".]").partition("start_line=")
        seen += [line for line in part.split("\n") if not line.startswith("[Lines")]
    assert seen == [*lines[:7], "x" * 20 + " [the line is cut off]", "end"]

def test_search(run, folder):
    (folder / "sub/code.py").write_text("x = 1\nprint('ÉÑÜ')\n", encoding="utf-8")
    (folder / "node_modules").mkdir()
    (folder / "node_modules/b.txt").write_text("line 1")
    assert run("search_files", query="éñü")[0] == "a.txt:2: éñü\nold.txt:1: éñü\nsub/code.py:2: print('ÉÑÜ')"
    assert run("search_files", query="CODE", path="sub")[0] == "sub/code.py"
    assert run("search_files", query="LINE", path="a.txt")[0] == "a.txt:1: line 1"

@pytest.mark.parametrize("name, arguments, expected", [
    ("read_file", "{", "valid JSON"), ("read_file", "[]", "object"), ("read_file", "{}", "path"), ("read_file", '{"path": null}', "path"),
    ("read_file", '{"path": "a.txt", "start_line": "x"}', "start_line"), ("read_file", '{"path": "\\u0000"}', "null"),
    ("read_file", '{"path": "image.png"}', "not contain text"), ("read_file", '{"path": "a.txt", "start_line": 9}', "2 lines"),
    ("read_file", '{"path": "a.txt", "wrong": 1}', "wrong"), ("missing", "{}", "read_file"), ("make_plan", '{"steps": "one"}', "list")])  # fmt: skip
def test_mistakes_become_an_error_message(bench, name, arguments, expected):
    call = {"name": name, "arguments": arguments}
    result, _ = asyncio.run(bench.run(call))
    assert result.startswith("Error:") and expected in result
    json.loads(call["arguments"])  # what is sent back to the model server can always be parsed

@pytest.mark.parametrize("arguments", ["{'path': 'a.txt',}", '"{\\"path\\": \\"a.txt\\"}"', '{"path": "a.txt", "start_line": "1"}'])
def test_sloppy_arguments_are_understood(bench, arguments):
    assert asyncio.run(bench.run({"name": "read_file", "arguments": arguments}))[0] == "line 1\néñü"

def test_write_and_edit(run, bench, folder):
    assert run("write_file", path="new/file.json", content={"a": 1}) == ("The file is saved.", "Wrote new/file.json")
    assert (folder / "new/file.json").read_text() == '{"a": 1}'
    run("edit_file", path="old.txt", old_text="éñü\nend", new_text="üñé\nend")
    assert (folder / "old.txt").read_bytes() == "üñé\r\nend\r\n".encode("cp1252")  # the same encoding and line endings
    assert bench.asked[1] == ("write old.txt", "@@ -1,2 +1,2 @@\n-éñü\n+üñé\n end")
    assert "0 places" in run("edit_file", path="a.txt", old_text="not there", new_text="")[0]
    bench.says_yes = False
    assert "said no" in run("write_file", path="a.txt", content="")[0] and (folder / "a.txt").read_text(encoding="utf-8") == "line 1\néñü"
    assert ".git" in run("write_file", path=".git/hooks/pre-commit", content="x")[0]

def test_changes_made_during_the_question_are_kept(run, bench, folder):
    async def confirm(rule, detail):
        (folder / "a.txt").write_text("my change")
        return True
    bench.confirm = confirm
    assert "in the meantime" in run("write_file", path="a.txt", content="x")[0] and (folder / "a.txt").read_text() == "my change"

def test_notes_need_no_permission(run, bench):
    run("write_file", path=".mooha/draft.md", content="partial result")
    run("remember", note="run the tests with\npytest")
    assert run(path=".mooha/draft.md")[0] == "partial result" and not bench.asked
    assert "- run the tests with pytest" in bench.memory()

@pytest.mark.parametrize("rule, pattern, expected", [
    ("run pytest -q", "run pytest*", True), ("run pytest; rm -rf .", "run pytest*", False), ("run pytest $(rm a)", "run pytest*", False),
    ("run pytest\nrm a", "run pytest*", False), ("run a && b", "run a && b", True), ("run a && b", "run *", True), ("run rm a", "run pytest*", False),
    ("write app/[id]/a.js", "write app/[id]/a.js", True), ("write src/a.py", "write src/*", True), ("write b.py", "write src/*", False),
    ("fetch docs.python.org", "fetch *.python.org", True), ("fetch evil.com", "fetch *.python.org", False)])  # fmt: skip
def test_rules(rule, pattern, expected):
    assert allowed(rule, [pattern]) == expected

def test_commands(run, bench, monkeypatch):
    assert run("run_command", command="echo hi && exit 3") == ("hi\n[Exit code 3]", "Ran echo hi && exit 3")
    assert bench.asked == [("run echo hi && exit 3", "echo hi && exit 3")]
    monkeypatch.setattr(sandbox, "SECONDS", 0.5)
    assert run("run_command", command="echo start; sleep 60 & sleep 60")[0].startswith("start\n[Stopped")
    monkeypatch.setattr(sandbox, "MAX_BYTES", 1000)
    assert "[Stopped" in run("run_command", command="yes")[0]

def test_long_results_are_saved(run, bench):
    bench.limit = 100
    result = run("run_command", command=f'"{sys.executable}" -c "for n in range(99): print(\'line\', n)"')[0]
    assert len(result) < 300 and "line 0\n" in result and "[Exit code 0]" in result
    assert run("search_files", query="line 50", path=".mooha")[0] == ".mooha/result-1.txt:51: line 50"

@pytest.mark.skipif(not shutil.which("docker") or subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0,
                    reason=f"needs Docker and {IMAGE}")  # fmt: skip
def test_sandbox(run, bench, folder, monkeypatch):
    bench.agent.sandbox = IMAGE
    (folder / ".git").mkdir()
    assert run("run_command", command="cat a.txt; echo new > new.txt; ls /work")[0].startswith("line 1\néñü")
    assert (folder / "new.txt").read_text() == "new\n"
    assert "Read-only" in run("run_command", command="touch .git/x")[0]
    connect = "python -c \"import socket; socket.create_connection(('1.1.1.1', 443), 3)\""
    assert "unreachable" in run("run_command", command=connect)[0]
    monkeypatch.setattr(sandbox, "SECONDS", 2)
    assert "[Stopped" in run("run_command", command="sleep 60")[0]
    assert not subprocess.run(["docker", "ps", "-q", "--filter", f"volume={folder}"], capture_output=True).stdout
    bench.agent.sandbox = "missing:1"
    assert "docker pull missing:1" in run("run_command", command="ls")[0]

def test_fetch_asks_about_every_host(run, bench, monkeypatch):
    def respond(request):
        if request.url.host == "a.com":
            return httpx.Response(302, headers={"location": "http://b.com/page"})
        return httpx.Response(200, html="<style>p {}</style><h1>Heading</h1>\n\n<p>Caf&eacute;</p>")
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: real(transport=httpx.MockTransport(respond)))
    assert run("fetch_url", url="http://a.com/")[0] == "Heading\nCafé"
    assert bench.asked == [("fetch a.com", "http://a.com/"), ("fetch b.com", "http://b.com/page")]
    assert "full address" in run("fetch_url", url="file:///etc/passwd")[0]

SERVER = """
import json, sys
print("Starting")
for line in sys.stdin:
    ask = json.loads(line)
    if ask.get("method", "notifications/").startswith("notifications/"):
        if "method" in ask:
            print(json.dumps({"jsonrpc": "2.0", "id": "question", "method": "ping"}), flush=True)
        continue
    given = ask.get("params", {})
    if ask["method"] == "initialize":
        result = {"serverInfo": {"name": "my server"}, "protocolVersion": given["protocolVersion"], "capabilities": {}}
    elif ask["method"] == "tools/list":
        first = int(given.get("cursor", 0))
        tools = [{"name": f"tool{n}", "description": f"Number {n}", "inputSchema": {"type": "object"}} for n in range(first, first + 5)]
        result = {"tools": tools, "nextCursor": None if first else "5"}
    elif ask["method"] == "tools/call":
        if given["name"] == "tool9":
            sys.exit()
        result = {"content": [{"type": "text", "text": json.dumps(given)}], "isError": given["name"] == "tool8"}
    print(json.dumps({"jsonrpc": "2.0", "id": ask["id"], "result": result}), flush=True)
"""

def test_mcp(bench, tmp_path):
    (tmp_path / "server.py").write_text(SERVER, encoding="utf-8")
    bench.agent.mcp = [f'"{sys.executable}" "{tmp_path / "server.py"}"', "does-not-exist"]
    names = lambda: [tool["function"]["name"] for tool in bench.describe()]  # noqa: E731
    async def talk():
        problems = await bench.connect()
        assert len(problems) == 1 and "does-not-exist" in problems[0]
        assert names() == [*TOOLS, "find_tools"]  # ten tools are too many to send every time
        use = lambda name, /, **given: bench.run({"name": name, "arguments": json.dumps(given)})  # noqa: E731
        assert "my_server__tool3" in (await use("find_tools", query="number 3"))[0]
        assert "my_server__tool3" in names() and len(names()) <= len(TOOLS) + 6
        assert json.loads((await use("my_server__tool3", name="x"))[0]) == {"name": "tool3", "arguments": {"name": "x"}}
        assert bench.asked == [("use my_server__tool3", '{\n  "name": "x"\n}')]
        assert (await use("my_server__tool8"))[0].startswith("Error:")
        assert "stopped" in (await use("my_server__tool9"))[0]
        assert not (await mcp.connect(bench.agent.mcp[0], bench.folder)).listener.done()  # started again
    asyncio.run(talk())
    mcp.running.clear()
