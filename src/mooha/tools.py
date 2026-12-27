"""Verktygen som en agent kan använda. De når bara agentens mapp och samtalets egna anteckningar, se bench.py."""
import html
import inspect
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mooha import Problem, require, sandbox

MAX_ENTRIES = 200
MAX_BYTES = 10_000_000
SKIPPED = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build"}  # genomsöks inte

@dataclass
class Tool:
    function: Callable  # får arbetsbänken och sedan argumenten
    label: str  # visas i samtalet, med argumenten ifyllda
    parameters: dict
    description: str
    changes: bool = False  # kan ändra något. Då är det användaren som bestämmer om agenten får ha verktyget.

TOOLS: dict[str, Tool] = {}

def tool(label: str, changes: bool = False, **properties):
    """Gör en funktion till ett verktyg. Dess docstring är beskrivningen som modellen får."""
    def add(function):
        given = inspect.signature(function).parameters
        required = [name for name in properties if given[name].default is inspect.Parameter.empty]
        parameters = {"type": "object", "properties": properties, "required": required}
        TOOLS[function.__name__] = Tool(function, label, parameters, inspect.getdoc(function), changes)
        return function
    return add

def text(description: str, **more) -> dict:
    return {"type": "string", "description": description, **more}

FILE = text("Sökväg inom mappen, till exempel src/main.py")
FOLDER = text("Undermapp. Utelämna för hela mappen.", default=".")

def load(path: str | Path) -> bytes:
    with open(path, "rb") as file:
        data = file.read(MAX_BYTES + 1)
    return data if len(data) <= MAX_BYTES else b"\0"  # för stora filer räknas inte som text

def decode(data: bytes) -> tuple[str, str]:
    """Texten i en fil och hur den är kodad."""
    require(b"\0" not in data, "Filen är för stor eller innehåller inte text.")
    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        return data.decode(encoding), encoding
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252"  # vanligt i äldre Windowsfiler

@tool("Tittade i {path}", path=FOLDER)
def list_files(bench, path="."):
    """Visa filer och undermappar i en mapp."""
    folder = bench.resolve(path)
    require(folder.is_dir(), "Mappen finns inte.")
    entries = sorted(os.scandir(folder), key=lambda entry: (entry.is_file(), entry.name.lower()))
    names = [entry.name + "/" * entry.is_dir() for entry in entries[:MAX_ENTRIES]]
    return "\n".join(names + ["[Fler visas inte]"] * (len(entries) > MAX_ENTRIES)) or "[Mappen är tom]"

@tool("Läste {path}", path=FILE, start_line={"type": "integer", "description": "Första raden att läsa", "default": 1})
def read_file(bench, path, start_line=1):
    """Läs en textfil, en bit i taget."""
    file, limit = bench.resolve(path), bench.limit
    require(file.is_file(), "Filen finns inte. Använd list_files för att se vad som finns.")
    lines = decode(load(file))[0].splitlines()
    first = end = max(start_line, 1) - 1
    require(first < max(len(lines), 1), f"Filen har bara {len(lines)} rader.")
    shown, length = [], 0
    while end < len(lines) and (end == first or length + len(lines[end]) <= limit):
        shown.append(lines[end][:limit] + (" [raden är avkortad]" if len(lines[end]) > limit else ""))
        length += len(shown[-1]) + 1
        end += 1
    if end < len(lines):
        shown.append(f"[Rad {first + 1} till {end} av {len(lines)}. Läs vidare med start_line={end + 1}.]")
    return "\n".join(shown) or "[Filen är tom]"

def files_in(folder: str | Path, shown: str = ""):
    """Alla filer i en mapp och dess undermappar, och namnen som modellen ser. Länkar följs inte, för de kan peka ut ur mappen."""
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        return  # en låst mapp ska inte stoppa sökningen
    for entry in entries:
        if entry.is_file(follow_symlinks=False):
            yield entry.path, shown + entry.name
        elif entry.is_dir(follow_symlinks=False) and entry.name not in SKIPPED:
            yield from files_in(entry.path, f"{shown}{entry.name}/")

@tool("Sökte efter {query}", query=text("Texten att leta efter, ordagrant"), path=FOLDER)
def search_files(bench, query, path="."):
    """Sök i filernas namn och innehåll, även i undermappar. Stora och små bokstäver spelar ingen roll."""
    start, wanted, found = bench.resolve(path), query.lower(), []
    require(start.exists() and wanted, "Ange en text att söka efter, och en fil eller mapp som finns.")
    shown = Path(path).as_posix()
    for file, name in [(start, shown)] if start.is_file() else files_in(start, "" if shown == "." else f"{shown}/"):
        found += [name] if wanted in name.lower() else []
        try:
            data = load(file)
        except OSError:
            continue
        # Den snabba jämförelsen av byte sållar bort nästan alla filer innan de tolkas.
        if b"\0" not in data and (not wanted.isascii() or wanted.encode() in data.lower()):
            lines = enumerate(decode(data)[0].splitlines(), 1)
            found += [f"{name}:{number}: {line.strip()[:200]}" for number, line in lines if wanted in line.lower()]
        if len(found) > MAX_ENTRIES:
            return "\n".join([*found[:MAX_ENTRIES], "[Fler visas inte. Sök efter något mer exakt.]"])
    return "\n".join(found) or "[Inga träffar]"

@tool("Gjorde en plan:\n{steps}", steps={"type": "array", "items": {"type": "string"}, "description": "Stegen i ordning"})
def make_plan(bench, steps):
    """Skriv en plan innan du börjar med något som kräver flera steg. Den ersätter en tidigare plan."""
    require(isinstance(steps, list) and steps, "Ange stegen som en lista med texter.")
    bench.note("plan.md", "".join(f"- [ ] {' '.join(str(step).split())}\n" for step in steps), "w")
    return "Planen är sparad. Gör ett steg i taget och bocka av det med finish_step."

@tool("Klar med ett steg: {result}", result=text("Vad som gjordes, och hur du vet att det fungerar"))
def finish_step(bench, result):
    """Bocka av nästa steg i planen. Gör det först när steget verkligen är klart."""
    plan = bench.recall("plan.md")
    require("- [ ] " in plan, "Planen har inga steg kvar.")
    plan = plan.replace("- [ ] ", "- [x] ", 1)
    bench.note("plan.md", plan, "w")
    return plan

@tool("Antecknade: {note}", note=text("En kort anteckning"))
def remember(bench, note):
    """Spara något du behöver minnas senare. Anteckningarna finns kvar när äldre delar av samtalet har rensats."""
    bench.note("anteckningar.md", f"- {' '.join(note.split())}\n")
    return "Sparat."

def fit(new: str, old: str) -> str:
    """Samma radslut i den nya texten som i den gamla."""
    new = new.replace("\r\n", "\n")
    return new.replace("\n", "\r\n") if "\r\n" in old else new

@tool("Skrev {path}", True, path=FILE, content=text("Hela filens innehåll"))
async def write_file(bench, path, content):
    """Skapa en textfil, eller ersätt allt i den. Använd hellre edit_file för att ändra i en fil som finns."""
    return await bench.write(path, lambda old: fit(content, old))

@tool("Ändrade {path}", True, path=FILE, old_text=text("Texten som ska bort, exakt som i filen"), new_text=text("Texten som ska dit i stället"))
async def edit_file(bench, path, old_text, new_text):
    """Byt ut en bit av en textfil."""
    def change(old):
        wanted = fit(old_text, old)
        places = old.count(wanted) if wanted else 0
        require(places == 1, f"old_text finns på {places} ställen i filen, men måste finnas på exakt ett. Läs filen och ta med fler rader.")
        return old.replace(wanted, fit(new_text, old))
    return await bench.write(path, change)

@tool("Körde {command}", True, command=text("Kommandot, till exempel python -m pytest"))
async def run_command(bench, command):
    """Kör ett kommando i mappen, till exempel för att testa kod. Det kan inte ta emot inmatning."""
    await bench.ask(f"kör {command}", command)
    output, code = await sandbox.run(command, bench.folder, bench.agent.sandbox)
    return f"{output}\n[{'Avbröts, för det tog för lång tid eller skrev för mycket' if code is None else f'Slutkod {code}'}]"

@tool("Hämtade {url}", True, url=text("Hela adressen, som börjar med https://"))
async def fetch_url(bench, url):
    """Hämta en webbsida som text."""
    import httpx
    async with httpx.AsyncClient(timeout=30) as web:
        for _ in range(5):
            host = httpx.URL(url).host
            require(host and url.startswith(("http://", "https://")), "Ange en hel adress, till exempel https://example.com/sida.")
            await bench.ask(f"hämta {host}", url)  # frågar igen om sidan skickar vidare till en annan plats
            async with web.stream("GET", url) as response:
                if response.next_request:
                    url = str(response.next_request.url)
                    continue
                data = b""
                async for part in response.aiter_bytes():
                    data += part
                    require(len(data) <= MAX_BYTES, "Sidan är för stor.")
                page = data.decode(response.charset_encoding or "utf-8", errors="replace")
                if "html" in response.headers.get("content-type", ""):
                    page = html.unescape(re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]+>", " ", page))
                    page = re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", page)).strip()
                return page if response.is_success else f"[Kod {response.status_code}]\n{page}"
    raise Problem("Adressen skickar vidare för många gånger.")
