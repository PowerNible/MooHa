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
READING = [name for name, tool in TOOLS.items() if not tool.changes]

@pytest.fixture
def folder(tmp_path):
    (tmp_path / "hemlig.txt").write_text("hemlig")
    (tmp_path / "mapp/under").mkdir(parents=True)
    (tmp_path / "mapp/a.txt").write_text("rad 1\nåäö", encoding="utf-8")
    (tmp_path / "mapp/bild.png").write_bytes(b"\x89PNG\0")
    (tmp_path / "mapp/gammal.txt").write_bytes("åäö\r\nslut\r\n".encode("cp1252"))
    return tmp_path / "mapp"

@pytest.fixture
def bench(folder, tmp_path):
    """En arbetsbänk där användaren svarar ja, och där frågorna sparas i asked."""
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
    assert run(path="a.txt") == ("rad 1\nåäö", "Läste a.txt")
    assert run(path="gammal.txt")[0] == "åäö\nslut"
    assert run("list_files") == ("under/\na.txt\nbild.png\ngammal.txt", "Tittade i mappen")
    assert run("list_files", path="under")[0] == "[Mappen är tom]"

def test_nothing_outside_the_folder(run, folder, tmp_path):
    for path in ("../hemlig.txt", "under/../../hemlig.txt", str(tmp_path / "hemlig.txt"), ".mooha/../../hemlig.txt"):
        assert "inom mappen" in run(path=path)[0]
    (tmp_path / "mapp2").mkdir()  # börjar på samma sätt som mappens namn
    try:
        for name, target in {"länk.txt": "hemlig.txt", "uppåt": "", "granne": "mapp2"}.items():
            (folder / name).symlink_to(tmp_path / target, target_is_directory=not target.endswith("txt"))
    except OSError:
        pytest.skip("länkar kräver särskild behörighet i Windows")
    for path in ("länk.txt", "uppåt/hemlig.txt", "granne"):
        for name, more in {"read_file": {}, "list_files": {}, "search_files": {"query": "hemlig"}, "write_file": {"content": "x"}}.items():
            assert "utanför" in run(name, path=path, **more)[0]
    assert run("search_files", query="hemlig")[0] == "[Inga träffar]"

def test_long_file_is_read_in_parts(run, folder, bench):
    bench.limit = 20
    lines = [*(f"rad {n}" for n in range(1, 8)), "x" * 50, "slut"]
    (folder / "lång.txt").write_text("\n".join(lines))
    seen, start = [], "1"
    while start:
        part, _, start = run(path="lång.txt", start_line=start)[0].rstrip(".]").partition("start_line=")
        seen += [line for line in part.split("\n") if not line.startswith("[Rad")]
    assert seen == [*lines[:7], "x" * 20 + " [raden är avkortad]", "slut"]

def test_search(run, folder):
    (folder / "under/kod.py").write_text("x = 1\nprint('ÅÄÖ')\n", encoding="utf-8")
    (folder / "node_modules").mkdir()
    (folder / "node_modules/b.txt").write_text("rad 1")
    assert run("search_files", query="åäö")[0] == "a.txt:2: åäö\ngammal.txt:1: åäö\nunder/kod.py:2: print('ÅÄÖ')"
    assert run("search_files", query="KOD", path="under")[0] == "under/kod.py"
    assert run("search_files", query="RAD", path="a.txt")[0] == "a.txt:1: rad 1"

@pytest.mark.parametrize("name, arguments, expected", [
    ("read_file", "{", "giltig JSON"), ("read_file", "[]", "objekt"), ("read_file", "{}", "path"), ("read_file", '{"path": null}', "path"),
    ("read_file", '{"path": "a.txt", "start_line": "x"}', "start_line"), ("read_file", '{"path": "\\u0000"}', "null"),
    ("read_file", '{"path": "bild.png"}', "inte text"), ("read_file", '{"path": "a.txt", "start_line": 9}', "2 rader"),
    ("read_file", '{"path": "a.txt", "fel": 1}', "fel"), ("finns_inte", "{}", "read_file"), ("make_plan", '{"steps": "ett"}', "lista")])  # fmt: skip
def test_mistakes_become_an_error_message(bench, name, arguments, expected):
    call = {"name": name, "arguments": arguments}
    result, _ = asyncio.run(bench.run(call))
    assert result.startswith("Fel:") and expected in result
    json.loads(call["arguments"])  # det som skickas tillbaka till modellservern går alltid att tolka

@pytest.mark.parametrize("arguments", ["{'path': 'a.txt',}", '"{\\"path\\": \\"a.txt\\"}"', '{"path": "a.txt", "start_line": "1"}'])
def test_sloppy_arguments_are_understood(bench, arguments):
    assert asyncio.run(bench.run({"name": "read_file", "arguments": arguments}))[0] == "rad 1\nåäö"

def test_write_and_edit(run, bench, folder):
    assert run("write_file", path="ny/fil.json", content={"a": 1}) == ("Filen är sparad.", "Skrev ny/fil.json")
    assert (folder / "ny/fil.json").read_text() == '{"a": 1}'
    run("edit_file", path="gammal.txt", old_text="åäö\nslut", new_text="öäå\nslut")
    assert (folder / "gammal.txt").read_bytes() == "öäå\r\nslut\r\n".encode("cp1252")  # samma teckenkodning och radslut
    assert bench.asked[1] == ("skriv gammal.txt", "@@ -1,2 +1,2 @@\n-åäö\n+öäå\n slut")
    assert "0 ställen" in run("edit_file", path="a.txt", old_text="finns inte", new_text="")[0]
    bench.says_yes = False
    assert "sa nej" in run("write_file", path="a.txt", content="")[0] and (folder / "a.txt").read_text(encoding="utf-8") == "rad 1\nåäö"
    assert ".git" in run("write_file", path=".git/hooks/pre-commit", content="x")[0]

def test_changes_made_during_the_question_are_kept(run, bench, folder):
    async def confirm(rule, detail):
        (folder / "a.txt").write_text("min ändring")
        return True
    bench.confirm = confirm
    assert "under tiden" in run("write_file", path="a.txt", content="x")[0] and (folder / "a.txt").read_text() == "min ändring"

def test_notes_need_no_permission(run, bench):
    run("write_file", path=".mooha/utkast.md", content="delresultat")
    run("remember", note="testerna körs med\npytest")
    assert run(path=".mooha/utkast.md")[0] == "delresultat" and not bench.asked
    assert "- testerna körs med pytest" in bench.memory()

@pytest.mark.parametrize("rule, pattern, expected", [
    ("kör pytest -q", "kör pytest*", True), ("kör pytest; rm -rf .", "kör pytest*", False), ("kör pytest $(rm a)", "kör pytest*", False),
    ("kör pytest\nrm a", "kör pytest*", False), ("kör a && b", "kör a && b", True), ("kör a && b", "kör *", True), ("kör rm a", "kör pytest*", False),
    ("skriv app/[id]/a.js", "skriv app/[id]/a.js", True), ("skriv src/a.py", "skriv src/*", True), ("skriv b.py", "skriv src/*", False),
    ("hämta docs.python.org", "hämta *.python.org", True), ("hämta ond.se", "hämta *.python.org", False)])  # fmt: skip
def test_rules(rule, pattern, expected):
    assert allowed(rule, [pattern]) == expected

def test_commands(run, bench, monkeypatch):
    assert run("run_command", command="echo hej && exit 3") == ("hej\n[Slutkod 3]", "Körde echo hej && exit 3")
    assert bench.asked == [("kör echo hej && exit 3", "echo hej && exit 3")]
    monkeypatch.setattr(sandbox, "SECONDS", 0.5)
    assert run("run_command", command="echo början; sleep 60 & sleep 60")[0].startswith("början\n[Avbröts")
    monkeypatch.setattr(sandbox, "MAX_BYTES", 1000)
    assert "[Avbröts" in run("run_command", command="yes")[0]

def test_long_results_are_saved(run, bench):
    bench.limit = 100
    result = run("run_command", command=f'"{sys.executable}" -c "for n in range(99): print(\'rad\', n)"')[0]
    assert len(result) < 300 and "rad 0\n" in result and "[Slutkod 0]" in result
    assert run("search_files", query="rad 50", path=".mooha")[0] == ".mooha/svar-1.txt:51: rad 50"

@pytest.mark.skipif(not shutil.which("docker") or subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0,
                    reason=f"kräver Docker och {IMAGE}")  # fmt: skip
def test_sandbox(run, bench, folder, monkeypatch):
    bench.agent.sandbox = IMAGE
    (folder / ".git").mkdir()
    assert run("run_command", command="cat a.txt; echo ny > ny.txt; ls /work")[0].startswith("rad 1\nåäö")
    assert (folder / "ny.txt").read_text() == "ny\n"
    assert "Read-only" in run("run_command", command="touch .git/x")[0]
    connect = "python -c \"import socket; socket.create_connection(('1.1.1.1', 443), 3)\""
    assert "unreachable" in run("run_command", command=connect)[0]
    monkeypatch.setattr(sandbox, "SECONDS", 2)
    assert "[Avbröts" in run("run_command", command="sleep 60")[0]
    assert not subprocess.run(["docker", "ps", "-q", "--filter", f"volume={folder}"], capture_output=True).stdout
    bench.agent.sandbox = "finns-inte:1"
    assert "docker pull finns-inte:1" in run("run_command", command="ls")[0]

def test_fetch_asks_about_every_host(run, bench, monkeypatch):
    def respond(request):
        if request.url.host == "a.se":
            return httpx.Response(302, headers={"location": "http://b.se/sida"})
        return httpx.Response(200, html="<style>p {}</style><h1>Rubrik</h1>\n\n<p>K&ouml;</p>")
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: real(transport=httpx.MockTransport(respond)))
    assert run("fetch_url", url="http://a.se/")[0] == "Rubrik\nKö"
    assert bench.asked == [("hämta a.se", "http://a.se/"), ("hämta b.se", "http://b.se/sida")]
    assert "hel adress" in run("fetch_url", url="file:///etc/passwd")[0]

SERVER = """
import json, sys
print("Startar")
for line in sys.stdin:
    ask = json.loads(line)
    if ask.get("method", "notifications/").startswith("notifications/"):
        if "method" in ask:
            print(json.dumps({"jsonrpc": "2.0", "id": "fråga", "method": "ping"}), flush=True)
        continue
    given = ask.get("params", {})
    if ask["method"] == "initialize":
        result = {"serverInfo": {"name": "min server"}, "protocolVersion": given["protocolVersion"], "capabilities": {}}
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
    bench.agent.mcp = [f'"{sys.executable}" "{tmp_path / "server.py"}"', "finns-inte-alls"]
    names = lambda: [tool["function"]["name"] for tool in bench.describe()]  # noqa: E731
    async def talk():
        problems = await bench.connect()
        assert len(problems) == 1 and "finns-inte-alls" in problems[0]
        assert names() == [*TOOLS, "find_tools"]  # tio verktyg är för många att skicka med varje gång
        use = lambda name, /, **given: bench.run({"name": name, "arguments": json.dumps(given)})  # noqa: E731
        assert "min_server__tool3" in (await use("find_tools", query="number 3"))[0]
        assert "min_server__tool3" in names() and len(names()) <= len(TOOLS) + 6
        assert json.loads((await use("min_server__tool3", name="x"))[0]) == {"name": "tool3", "arguments": {"name": "x"}}
        assert bench.asked == [("använd min_server__tool3", '{\n  "name": "x"\n}')]
        assert (await use("min_server__tool8"))[0].startswith("Fel:")
        assert "avslutades" in (await use("min_server__tool9"))[0]
        assert not (await mcp.connect(bench.agent.mcp[0], bench.folder)).listener.done()  # startas om
    asyncio.run(talk())
    mcp.running.clear()
