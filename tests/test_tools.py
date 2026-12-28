import json, os, shutil, subprocess, sys, time
from threading import Thread
from zipfile import ZipFile

import pytest

from mooha import Stopped, sandbox, servers
from mooha.bench import Bench, allowed
from mooha.core import BLANK, Agent
from mooha.tools import TOOLS

IMAGE = sandbox.OWN_IMAGE
PYTHON = f'"{sys.executable}"'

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
    def confirm(rule, detail):
        bench.asked.append((rule, detail))
        return bench.says_yes
    bench = Bench(Agent(**BLANK | {"tools": list(TOOLS), "folder": str(folder), "sandbox": ""}), tmp_path / "chats/1", confirm)
    (tmp_path / "chats").mkdir()
    bench.asked, bench.says_yes = [], True
    return bench

@pytest.fixture
def run(bench):
    return lambda name="read_file", /, **given: bench.run({"name": name, "arguments": json.dumps(given)})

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
    ("read_file", '{"path": "a.txt", "start_line": "x"}', "start_line"), ("read_file", '{"path": "\\u0000"}', "inside the folder"),
    ("read_file", '{"path": "image.png"}', "not contain text"), ("read_file", '{"path": "a.txt", "start_line": 9}', "2 lines"),
    ("read_file", '{"path": "a.txt", "wrong": 1}', "wrong"), ("run_command", '{"command": "x", "asked": true}', "asked"), ("missing", "{}", "read_file"), ("make_plan", '{"steps": "one"}', "list")])
def test_mistakes_become_an_error_message(bench, name, arguments, expected):
    call = {"name": name, "arguments": arguments}
    result, _ = bench.run(call)
    assert result.startswith("Error:") and expected in result
    json.loads(call["arguments"])  # what is sent back to the model server can always be parsed

@pytest.mark.parametrize("arguments", ["{'path': 'a.txt',}", '"{\\"path\\": \\"a.txt\\"}"', '{"path": "a.txt", "start_line": "1"}'])
def test_sloppy_arguments_are_understood(bench, arguments):
    assert bench.run({"name": "read_file", "arguments": arguments})[0] == "line 1\néñü"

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
    def confirm(rule, detail):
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
    ("unsandboxed a", "run *", False), ("online a", "run *", False), ("online a; b", "online a*", False), ("unsandboxed a; b", "unsandboxed a*", False), ("unsandboxed a b", "unsandboxed a*", True),
    ("write app/[id]/a.js", "write app/[id]/a.js", True), ("write src/a.py", "write src/*", True), ("write b.py", "write src/*", False),
    ("fetch docs.python.org", "fetch *.python.org", True), ("fetch evil.com", "fetch *.python.org", False)])
def test_rules(rule, pattern, expected):
    assert allowed(rule, [pattern]) == expected

def test_commands(run, bench, folder, monkeypatch):
    assert run("run_command", command="echo hi && exit 3") == ("hi\n[Exit code 3]", "Ran echo hi && exit 3")
    assert bench.asked == [("unsandboxed echo hi && exit 3", "echo hi && exit 3")]
    (folder / "slow.py").write_text("import subprocess, sys\nprint('start', flush=True)\nsubprocess.run([sys.executable, '-c', 'import time; time.sleep(60)'])")
    (folder / "endless.py").write_text("while True: print('y')")
    monkeypatch.setattr(sandbox, "SECONDS", 2)
    assert run("run_command", command=f"{PYTHON} slow.py")[0].startswith("start\n[Stopped")
    monkeypatch.setattr(sandbox, "MAX_BYTES", 1000)
    assert "[Stopped" in run("run_command", command=f"{PYTHON} endless.py")[0]

def test_a_command_can_be_stopped(run, bench, folder):
    (folder / "slow.py").write_text("import time\nopen('started', 'w').close()\ntime.sleep(60)")
    def stop():
        while not (folder / "started").exists():
            time.sleep(0.01)
        bench.stop()
    Thread(target=stop).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        run("run_command", command=f"{PYTHON} slow.py")
    assert time.monotonic() - began < 20

def test_long_results_are_saved(run, bench):
    bench.limit = 100
    result = run("run_command", command=f'"{sys.executable}" -c "for n in range(99): print(\'line\', n)"')[0]
    assert len(result) < 300 and "line 0\n" in result and "[Exit code 0]" in result
    assert run("search_files", query="line 50", path=".mooha")[0] == ".mooha/result-1.txt:51: line 50"

def test_going_around_in_circles(run, folder):
    (folder / "a.txt").write_text("line\n" * 30)
    first, second, third = (run(path="a.txt")[0] for _ in range(3))
    assert "same result" not in first and second == third == f"{first}\n\n[This is the same result as before. Do something else, or reply with what you know.]"
    assert [run("search_files", query=query)[0] == "[No matches]" for query in ("cow", "milk", "cow")] == [True, True, False]  # other calls may give the same

@pytest.mark.skipif(not shutil.which("docker") or subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0,
                    reason=f"needs Docker and {IMAGE}")
def test_sandbox(run, bench, folder, monkeypatch):
    bench.agent.sandbox = IMAGE
    assert "Read-only" in run("run_command", command="git init")[0]  # it could make a hook, which the user's own git would run
    assert run("run_command", command="cat a.txt; echo new > new.txt; ls /work")[0].startswith("line 1\néñü")
    assert (folder / "new.txt").read_text() == "new\n"
    assert "Read-only" in run("run_command", command="touch .git/x")[0]
    connect = "python -c \"import socket; socket.create_connection(('1.1.1.1', 443), 3)\""
    assert "unreachable" in run("run_command", command=connect)[0]
    assert "eth0" not in run("run_command", command="ls /sys/class/net; echo kept > /tmp/x")[0]
    assert run("run_command", command="cat /tmp/x")[0] == "kept\n[Exit code 0]"  # the same container
    monkeypatch.setattr(sandbox, "SECONDS", 2)
    assert "[Stopped" in run("run_command", command="sleep 60")[0]
    until = time.monotonic() + 10  # Docker may list a container for a moment after it has been stopped
    while (left := subprocess.run(["docker", "ps", "-q", "--filter", f"volume={folder}"], capture_output=True).stdout) and time.monotonic() < until:
        time.sleep(0.1)
    assert not left
    monkeypatch.setattr(sandbox, "SECONDS", 99)
    bench.agent.network = True
    assert "eth0" in run("run_command", command="ls /sys/class/net")[0]
    (folder / "b.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n")
    (folder / "a.py").write_text("from b import add\n\nx: str = add(1, 2)\nadd(3, 4)\n")
    changed = run("edit_file", path="a.py", old_text="add(3, 4)", new_text="add(3)")[0]
    assert 'a.py:4: Argument missing for parameter "b"' in changed and "a.py:3" not in changed  # the error in line 3 was there before
    assert "b.py:1: def add(" in run("look_up", path="a.py", line=1, name="add")[0]

def test_no_sandbox_around_the_files_of_mooha(run, bench, tmp_path):
    (tmp_path / "agents").mkdir()
    bench.agent.sandbox = "x"
    for folder in (tmp_path, tmp_path.parent, tmp_path / "agents"):
        bench.folder = folder
        assert "MooHa's own files" in run("run_command", command="echo hi")[0]
        assert not (folder / ".git").exists()

@pytest.mark.skipif(os.name == "nt", reason="the fake docker is a shell script")
def test_images_are_fetched_after_a_question(run, bench, tmp_path, monkeypatch):
    """With a docker that only knows the images that it has got."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/docker").write_text(f"""#!/bin/sh
        echo "$1" >> {tmp_path}/calls
        case "$1" in
            run) [ -e {tmp_path}/image ] || {{ echo "Error response from daemon: $(cat {tmp_path}/reason)"; exit 125; }}; exec sh;;
            pull|build) touch {tmp_path}/image;;
        esac""")
    (tmp_path / "bin/timeout").write_text('#!/bin/sh\nshift\nexec "$@"')  # macOS does not have one, but the images do
    for program in ("docker", "timeout"):
        (tmp_path / "bin" / program).chmod(0o755)
    (tmp_path / "reason").write_text("No such image: x")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    bench.agent.sandbox, bench.agent.allow, bench.says_yes = "x", ["run *"], False
    assert "said no" in run("run_command", command="echo hi")[0] and "already said no" in run("run_command", command="echo hi")[0]
    bench.refused, bench.says_yes = [], True
    assert [run("run_command", command=f"echo {word}")[0] for word in ("hi", "you")] == ["hi\n[Exit code 0]", "you\n[Exit code 0]"]
    assert (tmp_path / "calls").read_text().split() == ["run", "run", "run", "pull", "run"] and bench.asked == [("download x", "docker pull x")] * 2
    bench.agent.network = True  # what was allowed without a network is not allowed with it
    run("run_command", command="echo hi")
    assert bench.asked.pop() == ("online echo hi", "echo hi") and (tmp_path / "calls").read_text().split()[5:] == ["run"]
    bench.agent.network, bench.agent.sandbox = False, IMAGE
    (tmp_path / "image").unlink()
    run("run_command", command="ls")
    assert (tmp_path / "calls").read_text().split()[6:] == ["run", "build", "run"] and "FROM python" in bench.asked[-1][1]
    bench.agent.sandbox = "y"
    (tmp_path / "image").unlink()
    (tmp_path / "reason").write_text("Cannot connect")
    assert "Cannot connect" in run("run_command", command="ls")[0] and len(bench.asked) == 3
    for reason in ("Cannot connect to the Docker daemon at unix:///x. Is the docker daemon running?", "failed to connect to the docker API at unix:///x"):
        (tmp_path / "reason").write_text(reason)
        assert all("Docker is installed but not running" in shown for shown in run("run_command", command="ls"))  # the user has to see it too

@pytest.mark.skipif(sys.platform != "darwin", reason="only programs on macOS start without the usual PATH")
def test_docker_is_found_from_finder():
    code = "import os, mooha.sandbox; print(os.environ['PATH'])"
    paths = subprocess.run([sys.executable, "-c", code], env=os.environ | {"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True).stdout.strip().split(":")
    assert paths[:3] == ["/usr/bin", "/bin", "/usr/local/bin"] and any(path.endswith(".docker/bin") for path in paths)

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

def test_mcp(run, bench, tmp_path):
    (tmp_path / "server.py").write_text(SERVER, encoding="utf-8")
    bench.agent.mcp = [f'{PYTHON} "{tmp_path / "server.py"}"', "does-not-exist"]
    names = lambda: [tool["function"]["name"] for tool in bench.describe()]  # noqa: E731
    problems = bench.connect()
    assert len(problems) == 1 and "does-not-exist" in problems[0]
    assert names() == [*TOOLS, "find_tools"]  # ten tools are too many to send every time
    assert "my_server__tool3" in run("find_tools", query="number 3")[0] and "my_server__tool3" in names() and len(names()) <= len(TOOLS) + 6
    assert json.loads(run("my_server__tool3", name="x")[0]) == {"name": "tool3", "arguments": {"name": "x"}}
    assert bench.asked == [*((f"unsandboxed {command}", command) for command in bench.agent.mcp), ("use my_server__tool3", '{\n  "name": "x"\n}')]
    assert run("my_server__tool8")[0].startswith("Error:") and "stopped" in run("my_server__tool9")[0]
    assert servers.connect(servers.ToolServer, bench.agent.mcp[0], bench, "").open  # started again

def zipped(file, **parts):
    with ZipFile(file, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name.replace("__", "/") + ".xml", content)

PDF = """%PDF-1.4
1 0 obj <</Type /Catalog /Pages 2 0 R>> endobj
2 0 obj <</Type /Pages /Kids [3 0 R] /Count 1>> endobj
3 0 obj <</Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R /Resources <</Font <</F <</Type /Font /Subtype /Type1 /BaseFont /Helvetica>>>>>>>> endobj
4 0 obj <</Length 50>> stream
BT /F 20 Tf 50 200 Td (TEXT) Tj ET
endstream endobj
trailer <</Root 1 0 R>>"""

def test_documents(run, folder):
    zipped(folder / "a.docx", word__document="<w:p><w:t>One &amp; two</w:t></w:p><w:tbl><w:tr><w:tc><w:p>a</w:p></w:tc><w:tc><w:p>b</w:p></w:tc></w:tr></w:tbl>"
           "<w:p><w:delText>deleted</w:delText>end</w:p>", word__styles="style")
    zipped(folder / "b.pptx", **{f"ppt__slides__slide{n}": f"<a:p><a:t>slide {n}</a:t></a:p>" for n in (10, 9, 1)})
    zipped(folder / "c.odt", content="<text:h>Title</text:h><text:p>a<text:tab/>b</text:p>")
    (folder / "d.pdf").write_text(PDF.replace("TEXT", "Invoice 42"))
    (folder / "e.pdf").write_text(PDF.replace("TEXT", ""))
    (folder / "f.docx").write_text("not a zip file")
    texts = {"a.docx": "One & two\na\tb\t\nend", "b.pptx": "slide 1\n\nslide 9\n\nslide 10", "c.odt": "Title\na\tb", "d.pdf": "[Page 1]\nInvoice 42"}
    assert {name: run(path=name)[0] for name in texts} == texts
    assert "scanned" in run(path="e.pdf")[0] and "cannot be read" in run(path="f.docx")[0]
    assert run("search_files", query="invoice")[0] == "d.pdf:2: Invoice 42"
    assert "only be read" in run("write_file", path="d.pdf", content="x")[0]

LANGUAGE_SERVER = r"""
import json, re, sys
from urllib.parse import unquote
def send(**message):
    data = json.dumps(message).encode()
    sys.stdout.buffer.write(b"Content-Length: %d\r\n\r\n%s" % (len(data), data))
    sys.stdout.buffer.flush()
text, root, changes = "", "", []
while head := sys.stdin.buffer.readline():
    sys.stdin.buffer.readline()
    ask = json.loads(sys.stdin.buffer.read(int(head.split()[1])))
    params, method, result = ask.get("params"), ask.get("method"), None
    if method == "initialize":
        root = params["rootUri"]
        send(id=9, method="workspace/configuration", params={"items": [{}, {}]})
    elif method == "workspace/didChangeWatchedFiles":
        changes = sorted((unquote(change["uri"].rpartition("/")[2]), change["type"]) for change in params["changes"])
    elif method == "textDocument/didOpen":
        text = params["textDocument"]["text"]
    elif method == "textDocument/diagnostic":
        found = [(n, word) for n, line in enumerate(text.splitlines()) for word in re.findall("bad[0-9]", line)]
        result = {"items": [{"range": {"start": {"line": n}}, "severity": 1, "message": word} for n, word in found] + [{"severity": 2}]}
    elif method == "textDocument/hover":
        result = {"contents": {"value": json.dumps([params["position"], changes])}}
    elif method == "textDocument/definition":
        result = {"uri": root + "/caf%C3%A9.py", "range": {"start": {"line": 1}}}
    elif method == "textDocument/references":
        result = [{"uri": "file:///other/x.py", "range": {"start": {"line": 4}}}, {"uri": root + "/caf%C3%A9.py", "range": {"start": {"line": 0}}}]
    if "id" in ask and method:
        send(id=ask["id"], result=result)
"""

def test_language_server(run, bench, folder, tmp_path, monkeypatch):
    (tmp_path / "language.py").write_text(LANGUAGE_SERVER)
    monkeypatch.setitem(servers.LANGUAGES, ".py", ("python", f'{PYTHON} "{tmp_path / "language.py"}"'))
    monkeypatch.setitem(servers.LANGUAGES, ".js", ("javascript", "does-not-exist"))
    (folder / "a.py").write_text("x = 1\ny = '🐄'; name = 2\n", encoding="utf-8")
    (folder / "café.py").write_text("name = 1\nbad1\n", encoding="utf-8")
    found = run("look_up", path="a.py", line=1, name="name")[0]  # the wrong line, but close enough
    assert json.loads(found.splitlines()[0]) == [{"line": 1, "character": 10}, [["a.py", 1], ["café.py", 1]]]
    assert found.endswith("\nDefined:\ncafé.py:2: bad1\n\nUsed:\ncafé.py:1: name = 1\nfile:///other/x.py:5: ")
    assert run("edit_file", path="café.py", old_text="name = 1", new_text="ok")[0] == "The file is saved."
    assert run("edit_file", path="café.py", old_text="ok", new_text="bad2")[0].endswith("if they are real:\ncafé.py:1: bad2")
    (folder / "a.py").unlink()
    assert json.loads(run("look_up", path="café.py", line=1, name="bad2")[0].splitlines()[0])[1] == [["a.py", 3]]
    assert "does not contain" in run("look_up", path="café.py", line=1, name="bad")[0]
    assert "no language server" in run("look_up", path="a.txt", line=1, name="line")[0]
    assert "Not checked for errors: does-not-exist has stopped" in run("write_file", path="a.js", content="x")[0]
    assert "unsandboxed does-not-exist" in [rule for rule, _ in bench.asked]
