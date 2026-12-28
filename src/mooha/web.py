"""Searches the web and reads pages as text. The user is asked about every site."""
import json, os, re
from concurrent.futures import Future
from contextlib import suppress
from functools import lru_cache
from html.parser import HTMLParser
from ssl import create_default_context
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from certifi import where

from mooha import require
from mooha.tools import MAX_BYTES, decode, load

SECONDS = 60
RESULTS = 6  # as many search results as there is room for
HIDDEN = {"script", "style", "noscript", "template", "svg", "nav", "footer"}  # menus and code are not what the page is about
BLOCKS = {"title", "p", "div", "br", "li", "ul", "ol", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "main", "header", "pre",
          "blockquote", "dt", "dd", "form", "option"}

class Stay(HTTPRedirectHandler):
    def redirect_request(self, *_):
        """Redirects are not followed at once, because the user has to allow every site."""

def fetch(url: str, **message) -> tuple[bytes, int, object]:
    """What is at an address, the status and the headers. A message is sent as JSON."""
    headers = {"User-Agent": "MooHa"} | ({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"} if message else {})
    web = build_opener(Stay, HTTPSHandler(context=create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or where())))
    try:
        response = web.open(Request(url, json.dumps(message).encode() if message else None, headers), timeout=30)
    except HTTPError as error:
        response = error
    with response:
        return response.read(MAX_BYTES + 1), response.status, response.headers

def visit(bench, url: str, detail: str = "", get=fetch):
    """What get returns for the address. The user sees the detail, or otherwise the address, before anything is sent."""
    host = urlsplit(url).hostname
    require(host and url.startswith(("http://", "https://")), "Give a full address, for example https://example.com/page.")
    bench.ask(f"fetch {host}", detail or url)
    done = Future()
    def work():
        with suppress(Exception):  # nobody is waiting if the user has stopped the reply
            try:
                done.set_result(get(url))
            except Exception as error:
                done.set_exception(error)
    Thread(target=work, daemon=True).start()
    with bench.stoppable(done.cancel):
        return done.result(SECONDS)

def search(bench, query: str) -> str:
    engine, detail = urlsplit(bench.agent.search), f"Search for {query}"
    if engine.path.endswith("/mcp"):
        found = visit(bench, engine.geturl(), detail, lambda url: ask_service(url, query))[:RESULTS]
        found = "\n\n".join(result[: bench.limit // RESULTS - 2] for result in found)
    else:
        found = read(bench, engine.geturl() + quote_plus(query), True, detail)[: bench.limit]
        found = found if re.search(rf"\]\(https?://(?!{re.escape(engine.netloc)})", found) else ""  # a page without links to other sites has no results
    require(found, "The search engine gave no results. Try other words, or ask the user to wait a while or choose another search engine under Advanced.")
    return found

def call_service(url: str, method: str, **params) -> dict:
    """Ask a search service made for agents. These speak MCP."""
    data, status, _ = fetch(url, jsonrpc="2.0", id=1, method=method, params=params)
    require(status == 200, f"The search engine is not available right now (status {status}). {data[:300].decode(errors='replace')}")
    reply = json.loads(([line[5:] for line in data.decode().splitlines() if line.startswith("data:")] or [data])[-1])
    require("result" in reply, f"The search engine said no: {reply.get('error')}")
    return reply["result"]

@lru_cache(8)
def search_tool(url: str) -> tuple[str, dict]:
    """The name of the service's search tool, and whether each thing it needs is a list. Both differ between services."""
    tool = next((tool for tool in call_service(url, "tools/list")["tools"] if "search" in tool["name"]), None)
    require(tool, "The search engine has no search tool. Ask the user to choose another one under Advanced.")
    needs = tool["inputSchema"]
    return tool["name"], {name: needs["properties"][name].get("type") == "array" for name in needs.get("required", [])}

def ask_service(url: str, query: str) -> list[str]:
    """The results from a search service, best first."""
    def clean(text: str) -> str:
        return re.sub(r"\s*\n\s*", "\n", re.sub(r"!?\[([^]\n]*)\]\([^)\s]*\)", r"\1", text[:20_000])).strip()  # the addresses in the text take too much room
    name, needs = search_tool(url)
    result = call_service(url, "tools/call", name=name, arguments={need: [query] if several else query for need, several in needs.items()})
    text = "\n".join(part.get("text", "") for part in result["content"])
    require(not result.get("isError"), f"The search engine said no: {text[:300]}")
    found = (result.get("structuredContent") or {}).get("results")
    if found is None:
        return [clean(part) for part in text.split("\n---\n") if part.strip()]
    return [f"[{one.get('title') or one['url']}]({one['url']})\n{clean(chr(10).join(one.get('excerpts') or []))}" for one in found]

def read(bench, url: str, links: bool = False, detail: str = "") -> str:
    """The text on a page."""
    for _ in range(5):
        data, status, about = visit(bench, url, detail)
        if status not in (301, 302, 303, 307, 308):
            break
        url, detail = urljoin(url, about["Location"]), ""
    require(len(data) <= MAX_BYTES, "The page is too large.")
    if data.startswith(b"%PDF"):
        bench.state.mkdir(parents=True, exist_ok=True)
        (bench.state / "page.pdf").write_bytes(data)
        return load(bench.state / "page.pdf").decode()
    charset = about.get_content_charset()
    page = data.decode(charset, errors="replace") if charset else decode(data)[0]
    page = Reader(url, links).text(page) if "html" in about.get_content_type() else page
    return page if status < 300 else f"[Status {status}]\n{page}"

class Reader(HTMLParser):
    """Turns HTML into text. If wanted, the text also shows where the links lead."""
    def __init__(self, url: str, links: bool):
        super().__init__()
        self.url, self.links, self.parts, self.title = url, links, [], 0
        self.begin()

    def begin(self):
        self.within, self.open, self.seen = [], None, {self.url.partition("#")[0]}

    def text(self, page: str) -> str:
        self.feed(page)
        self.close()
        return "\n".join(line.rstrip() for line in "".join(self.parts).splitlines() if line.strip())

    def handle_starttag(self, tag, attributes):
        given = dict(attributes)
        if tag == "main" and self.title is not None:  # what comes before it, except the title, is menus
            del self.parts[self.title :]
            self.title = None
            self.begin()
        language = tag == "a" and given.get("hreflang") and given["hreflang"] == given.get("lang") and self.parts[-1:] == ["\n"]  # in a list of languages
        self.within += [tag] if tag in HIDDEN or tag == "pre" or language else []
        self.parts += ["\n"] if tag in BLOCKS else ["\t"] if tag in ("td", "th") and self.parts[-1:] != ["\n"] else []
        if tag == "a" and self.links and not language:
            self.open = len(self.parts), urljoin(self.url, given.get("href") or "")

    def handle_endtag(self, tag):
        if tag in self.within:
            del self.within[self.within.index(tag) :]
        self.parts += ["\n"] if tag in BLOCKS else []
        if tag == "title" and self.title == 0 and not self.within:
            self.title = len(self.parts)
        if tag == "a" and self.open:
            (start, address), self.open = self.open, None
            address = parse_qs(urlsplit(address).query).get("uddg", [address])[0].partition("#")[0]  # DuckDuckGo hides the real address in its own
            label = " ".join("".join(self.parts[start:]).split())
            if label and address not in self.seen and address.startswith("http"):
                self.seen.add(address)
                self.parts[start:] = [f"[{label}]({address})"]

    def handle_data(self, data):
        if any(tag != "pre" for tag in self.within):
            return
        if not self.within:  # line breaks only mean something in preformatted text
            data = re.sub(r"\s+", " ", data)
            data = data.lstrip() if not self.parts or self.parts[-1].endswith("\n") else data
        self.parts += [data] if data else []
