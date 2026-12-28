"""Reads web pages as text. The user is asked about every site."""
import os, re
from concurrent.futures import Future
from contextlib import suppress
from html.parser import HTMLParser
from ssl import create_default_context
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from certifi import where

from mooha import require
from mooha.tools import MAX_BYTES, decode, load

SECONDS = 60
HIDDEN = {"script", "style", "noscript", "template", "svg", "nav", "footer"}  # menus and code are not what the page is about
BLOCKS = {"title", "p", "div", "br", "li", "ul", "ol", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "main", "header", "pre",
          "blockquote", "dt", "dd", "form", "option"}

class Stay(HTTPRedirectHandler):
    def redirect_request(self, *_):
        """Redirects are not followed at once, because the user has to allow every site."""

def fetch(url: str) -> tuple[bytes, int, object]:
    """What is at an address, the status and the headers."""
    web = build_opener(Stay, HTTPSHandler(context=create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or where())))
    try:
        response = web.open(Request(url, headers={"User-Agent": "MooHa"}), timeout=30)
    except HTTPError as error:
        response = error
    with response:
        return response.read(MAX_BYTES + 1), response.status, response.headers

def read(bench, url: str, links: bool = False, detail: str = "") -> str:
    """The text on a page. The user sees the detail, or otherwise the address, before anything is sent."""
    for _ in range(5):
        host = urlsplit(url).hostname
        require(host and url.startswith(("http://", "https://")), "Give a full address, for example https://example.com/page.")
        bench.ask(f"fetch {host}", detail or url)
        done, detail = Future(), ""
        def work(url=url, done=done):
            with suppress(Exception):  # nobody is waiting if the user has stopped the reply
                try:
                    done.set_result(fetch(url))
                except Exception as error:
                    done.set_exception(error)
        Thread(target=work, daemon=True).start()
        with bench.stoppable(done.cancel):
            data, status, about = done.result(SECONDS)
        if status not in (301, 302, 303, 307, 308):
            break
        url = urljoin(url, about["Location"])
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
        self.url, self.links, self.parts, self.within, self.open = url, links, [], [], None
        self.seen = {url.partition("#")[0]}

    def text(self, page: str) -> str:
        self.feed(page)
        self.close()
        return "\n".join(line.rstrip() for line in "".join(self.parts).splitlines() if line.strip())

    def handle_starttag(self, tag, attributes):
        self.within += [tag] if tag in HIDDEN or tag == "pre" else []
        self.parts += ["\n"] if tag in BLOCKS else ["\t"] if tag in ("td", "th") and self.parts[-1:] != ["\n"] else []
        if tag == "a" and self.links:
            self.open = len(self.parts), urljoin(self.url, dict(attributes).get("href") or "")

    def handle_endtag(self, tag):
        if tag in self.within:
            del self.within[self.within.index(tag) :]
        self.parts += ["\n"] if tag in BLOCKS else []
        if tag == "a" and self.open:
            (start, address), self.open = self.open, None
            address = parse_qs(urlsplit(address).query).get("uddg", [address])[0].partition("#")[0]  # DuckDuckGo hides the real address in its own
            label = " ".join("".join(self.parts[start:]).split())
            if label and address not in self.seen and address.startswith("http"):
                self.seen.add(address)
                self.parts[start:] = [f"[{label}]({address})"]

    def handle_data(self, data):
        if not HIDDEN.isdisjoint(self.within):
            return
        if not self.within:  # line breaks only mean something in preformatted text
            data = re.sub(r"\s+", " ", data)
            data = data.lstrip() if not self.parts or self.parts[-1].endswith("\n") else data
        self.parts += [data] if data else []
