import json, threading, time
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from types import SimpleNamespace

import pytest
from conftest import use

from mooha import Stopped, core
from mooha.bench import Bench
from mooha.tools import TOOLS
from mooha.web import Reader, search_tool

RESULTS = """<title>cows at DuckDuckGo</title><nav><a href="/settings">Settings</a></nav>
<div><h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fcows.example%2Fa%3Fx%3D1%26copy%3D2&amp;rut=1">About <b>cows</b></a></h2>
<a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fcows.example%2Fa%3Fx%3D1%26copy%3D2&amp;rut=2">Cows   are
animals.</a></div>"""
PAGE = """<html><head><title>Cows</title><style>p {}</style><script>if (a < b) "</p>"</script></head><body><nav>Menu</nav><h1>All about
<i>cow</i>s</h1><p>Caf&eacute; &amp; <a href="/milk#top">milk</a>.<br>More</p><table><tr><td>a</td><td>b</td></tr></table><pre>def moo():
    return 1</pre><a href="#here">Up</a><a href="mailto:a@b.c">Mail</a><footer>2026</footer>"""

@pytest.fixture
def web():
    """A web server. The pages are in pages: what they contain, or a status and headers too. Addresses that were visited are in seen."""
    class Server(BaseHTTPRequestHandler):
        def do_GET(self):
            web.seen.append(self.path)
            page = web.pages[self.path]
            if page == "wait":
                return self.rfile.read(1)
            content, status, headers = page if isinstance(page, tuple) else (page, 200, {"Content-Type": "text/html; charset=utf-8"})
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(content if isinstance(content, bytes) else content.encode())
        def do_POST(self):  # a search service for agents
            asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            web.seen.append((asked["method"], asked["params"]))
            content, status, kind = web.service[asked["method"]]
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(content.encode())
        def log_message(self, *_):
            pass
    with ThreadingTCPServer(("127.0.0.1", 0), Server) as server:
        server.daemon_threads, port = True, server.server_address[1]
        server.handle_error = lambda *_: None
        threading.Thread(target=server.serve_forever, args=[0.01], daemon=True).start()
        web = SimpleNamespace(pages={"/": PAGE}, seen=[], url=f"http://localhost:{port}", other=f"http://127.0.0.1:{port}")
        yield web
        server.shutdown()

@pytest.fixture
def bench(web, tmp_path):
    """An agent that can only use the web, and a user who says yes."""
    def confirm(rule, detail):
        bench.asked.append((rule, detail))
        return True
    (tmp_path / "chats").mkdir()
    settings = core.BLANK | {"tools": list(TOOLS), "search": f"{web.url}/find?q="}
    bench = Bench(core.Agent(**settings), tmp_path / "chats/1", confirm)
    bench.asked, bench.use = [], lambda name, **given: bench.run(use(name, **given)[0]["function"])[0]
    return bench

def test_pages_become_text(web, bench):
    text = "Cows\nAll about cows\nCafé & milk.\nMore\na\tb\ndef moo():\n    return 1\nUpMail"
    assert bench.use("fetch_url", url=web.url + "/") == text
    assert bench.use("fetch_url", url=web.url + "/", links=True) == text.replace("milk", f"[milk]({web.url}/milk)")
    assert Reader("", False).text("<nav>a</svg></nav></nav>b<p>c<script>d") == "b\nc"

def test_other_kinds_of_pages(web, bench):
    from test_tools import PDF
    web.pages |= {"/old": ("Café".encode("cp1252"), 200, {}), "/no": ("<p>Gone</p>", 404, {"Content-Type": "text/html"}), "/pdf": (PDF.replace("TEXT", "Moo"), 200, {}),
                  "/image": (b"\x89PNG\0", 200, {"Content-Type": "image/png"})}
    assert [bench.use("fetch_url", url=web.url + path) for path in ("/old", "/no", "/pdf")] == ["Café", "[Status 404]\nGone", "[Page 1]\nMoo"]
    assert "not contain text" in bench.use("fetch_url", url=web.url + "/image") and "full address" in bench.use("fetch_url", url="file:///etc/passwd")

def test_every_site_needs_permission(web, bench):
    web.pages |= {"/away": ("", 302, {"Location": f"{web.other}/"}), "/round": ("", 302, {"Location": "/round"})}
    assert bench.use("fetch_url", url=web.url + "/away").startswith("Cows")
    assert bench.asked == [("fetch localhost", f"{web.url}/away"), ("fetch 127.0.0.1", f"{web.other}/")]
    bench.confirm = lambda rule, detail: rule == "fetch localhost"
    assert "said no" in bench.use("fetch_url", url=web.url + "/away") and web.seen == ["/away", "/", "/away"]
    assert "[Status 302]" in bench.use("fetch_url", url=web.url + "/round")

def test_search(web, bench):
    web.pages |= {"/find?q=caf%C3%A9+%26+cows": RESULTS, "/find?q=x": "<p>Are you a robot? <a href='/help'>Help</a></p>"}
    found = bench.use("search_web", query="café & cows")
    assert found == "cows at DuckDuckGo\n[About cows](https://cows.example/a?x=1&copy=2)\nCows are animals."
    assert bench.asked == [("fetch localhost", "Search for café & cows")]
    assert "gave no results" in bench.use("search_web", query="x")

def test_search_services(web, bench):
    def service(tool, needs, reply, status=200):
        web.search_tool.cache_clear()
        tools = [{"name": "read_page", "inputSchema": {}}, {"name": tool, "inputSchema": {"properties": needs | {"other": {}}, "required": list(needs)}}]
        web.service = {"tools/list": (json.dumps({"id": 1, "result": {"tools": tools}}), 200, "application/json"), "tools/call": (reply, status, "")}
        web.seen.clear()
        return bench.use("search_web", query="cows")
    web.search_tool, bench.agent.search = search_tool, f"{web.url}/mcp"
    pages = [{"title": "Cows", "url": f"https://cows.example/{n}", "excerpts": ["See [milk](https://milk.example).\n\n![Cow](cow.png)", "x" * 9000]} for n in range(9)]
    reply = "event: message\ndata: " + json.dumps({"id": 1, "result": {"content": [{"type": "text", "text": "{}"}], "structuredContent": {"results": pages}}}) + "\n\n"
    found = service("web_search", {"goal": {"type": "string"}, "words": {"type": "array"}}, reply)
    assert found.startswith("[Cows](https://cows.example/0)\nSee milk.\nCow\nxxx") and "/5)" in found and "/6)" not in found and len(found) <= bench.limit
    assert web.seen[1:] == [("tools/call", {"name": "web_search", "arguments": {"goal": "cows", "words": ["cows"]}})]
    assert bench.asked == [("fetch localhost", "Search for cows")]
    bench.use("search_web", query="milk")
    assert [method for method, _ in web.seen] == ["tools/list", "tools/call", "tools/call"]  # it only asks once what the service can do
    def text(text, **more):
        return json.dumps({"id": 1, "result": {"content": [{"type": "text", "text": text}]} | more})
    one = {"query": {"type": "string"}}
    assert service("search", one, text("Title: A\nURL: https://a.example\n\n---\n\nTitle: B")) == "Title: A\nURL: https://a.example\n\nTitle: B"
    assert "said no: Too many" in service("search", one, text("Too many", isError=True)) and "gave no results" in service("search", one, text(""))
    assert "said no: {'message': 'Moo'}" in service("search", one, '{"error": {"message": "Moo"}}') and "status 429). Wait" in service("search", one, "Wait", 429)
    assert "no search tool" in service("find", one, "")

def test_menus_are_left_out(web):
    page = """<title>Cow</title><a href="/in">Log in</a><nav>Menu<main><h1>Cow</h1><ul><li><a lang="sv" hreflang="sv" href="/sv"><b>Ko</b></a></li></ul>
<p>A <a lang="la" hreflang="la" href="/bos">Bos</a> can <a href="/in">come in</a>.</p></main><p>More</p><main>Last</main>"""
    assert Reader("http://a/", True).text(page) == "Cow\nCow\nA [Bos](http://a/bos) can [come in](http://a/in).\nMore\nLast"
    assert Reader("", False).text("<main>a</main>b") == "a\nb"

def test_a_slow_page_can_be_stopped(web, bench):
    web.pages["/slow"] = "wait"
    threading.Timer(0.2, bench.stop).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        bench.use("fetch_url", url=web.url + "/slow")
    assert time.monotonic() - began < 10

def test_an_agent_without_a_folder(web, ask):
    web.pages["/long"] = "".join(f"<p>line {n}</p>" for n in range(2000))
    seen = ask("question", [use("fetch_url", url=f"{web.url}/long")], [use("search_files", query="line 1234", path=".mooha")], ["Done."],
               tools=list(TOOLS), allow=["fetch localhost"])
    assert seen[0].tools == ["read_file", "search_files", "make_plan", "finish_step", "remember", "search_web", "fetch_url"]
    assert "Today is 20" in seen[0].messages[0]["content"] and "in the folder" not in seen[0].messages[0]["content"]
    page = seen[1].messages[-1]["content"]
    assert page.startswith("line 0\nline 1\n") and "line 300\n" in page and "All of it is in .mooha/result-1.txt" in page
    assert seen[2].messages[-1]["content"] == ".mooha/result-1.txt:1235: line 1234"
    assert ask("question", ["Hi"], tools=["read_file", "write_file"])[0].tools == []  # nothing to use them for
