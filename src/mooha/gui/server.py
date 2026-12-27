"""Webbservern bakom fönstret. Allt körs i en tråd, så två ändringar kan aldrig krocka."""
import asyncio
import json
import os
import re
import shutil
import unicodedata
from dataclasses import fields
from datetime import datetime
from itertools import count
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from mooha import Problem, require
from mooha.core import Agent, load_chat, load_title, reply, save_chat, user_entry
from mooha.model import list_models
from mooha.tools import TOOLS

HOME = Path()  # här ligger mapparna med agenter och samtal
SUFFIX = {"agents": ".toml", "chats": ".json"}
# Typerna anges här, eftersom Windows ibland gissar fel för .js.
PAGES = {"index.html": "text/html", "style.css": "text/css", "app.js": "text/javascript", "icon.svg": "image/svg+xml"}
OPTIONS = {"ws": "none", "lifespan": "off", "access_log": False}  # sådant som MooHa inte använder
running: dict[str, asyncio.Task] = {}  # svaren som skrivs just nu, efter samtalets id
asked: dict[str, asyncio.Future] = {}  # frågorna som väntar på att användaren ska svara, efter samtalets id

def find(kind: str, id: str) -> Path:
    path = HOME / kind / (id + SUFFIX[kind])
    # Är id mer än ett filnamn skulle det kunna peka utanför mappen.
    found = path.name == id + SUFFIX[kind] and path.is_file()
    require(found, "Agenten finns inte." if kind == "agents" else "Samtalet finns inte.")
    return path

def unused(kind: str, base: str) -> Path:
    """En ledig fil: base, base-2, base-3 och så vidare."""
    (HOME / kind).mkdir(parents=True, exist_ok=True)
    names = (base + (f"-{number}" if number > 1 else "") + SUFFIX[kind] for number in count(1))
    return next(path for name in names if not (path := HOME / kind / name).exists())

# Funktionerna som fönstret kan anropa. Argumenten kommer som JSON.
async def get_all():
    """Alla agenter, en tom agent att utgå från, och sparade samtal med det senast använda först."""
    show = lambda agent, id=None: {"id": id, "can_change": agent.can_change, **vars(agent)}  # noqa: E731
    agents, chats = [show(Agent.load(path), path.stem) for path in sorted((HOME / "agents").glob("*.toml"))], []
    for file in os.scandir(HOME / "chats") if (HOME / "chats").is_dir() else ():
        try:
            if file.name.endswith(".json"):
                chats.append((changed := file.stat().st_mtime_ns, file.name.removesuffix(".json"), load_title(file.path, changed)))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # en trasig fil ska inte dölja de andra
    return {"agents": agents, "blank": show(Agent("", "", "", [])), "chats": [{"id": id, "title": title} for _, id, title in sorted(chats, reverse=True)]}

async def save_agent(id=None, can_change=None, **given):
    """Spara en ny eller ändrad agent. Det som inte skickas med behålls."""
    agent = Agent.load(find("agents", id)) if id else Agent("", "", "", [])
    for name, kind in ((field.name, type(getattr(agent, field.name))) for field in fields(Agent) if field.name in given):
        value = given[name].splitlines() if kind is list and isinstance(given[name], str) else given[name]
        value = [line.strip() for line in value if line.strip()] if kind is list else kind(value)
        setattr(agent, name, value.strip() if kind is str and name != "system_prompt" else value)
    require(0 < len(agent.name) <= 60 and agent.model and 0 <= agent.temperature <= 2, "Kontrollera namn, modell och temperatur.")
    require(1 <= agent.max_steps <= 1000 and agent.context >= 2048, "Agenten behöver minst 1 steg och 2048 tokens.")
    agent.folder = agent.folder.strip('"')  # Windows sätter citattecken runt en sökväg som kopieras i Utforskaren
    if agent.folder:
        folder = Path(agent.folder).expanduser()
        require(folder.is_absolute() and folder.is_dir(), "Mappen finns inte. Ange hela sökvägen.")
        agent.folder = str(folder)
    # Verktygen byts bara när användaren slår om knappen, så att en lista som någon har skrivit själv får vara kvar.
    if agent.folder and (not agent.tools or can_change not in (None, agent.can_change)):
        agent.tools = [name for name, tool in TOOLS.items() if can_change or not tool.changes]
    # "Min kritiker" blir agent-min-kritiker. Prefixet undviker namn som Windows reserverar, till exempel con.
    plain = unicodedata.normalize("NFKD", f"agent {agent.name}").encode("ascii", "ignore").decode().lower()
    path = find("agents", id) if id else unused("agents", re.sub(r"[^a-z0-9]+", "-", plain).strip("-"))
    agent.save(path)
    return path.stem

async def send(text, id=None):
    """Lägg till ett meddelande. Utan id skapas ett nytt samtal, så att det aldrig sparas tomma samtal."""
    require(text.strip(), "Meddelandet är tomt.")
    path = find("chats", id) if id else unused("chats", datetime.now().strftime("%Y-%m-%d-%H%M%S"))
    entry = user_entry(text.strip())
    save_chat([*(load_chat(path) if id else []), entry], path)
    return {"id": path.stem, "entry": entry}

async def get_chat(id):
    return load_chat(find("chats", id))

async def get_log(id):
    """Det senaste i samtalets logg: vad modellen fick och svarade, vad verktygen gjorde och hur lång tid allt tog."""
    file = find("chats", id).with_suffix(".jsonl")
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()[-200:]] if file.exists() else []

async def delete(kind, id):
    path = find(kind, id)
    path.unlink()
    if kind == "chats":
        path.with_suffix(".jsonl").unlink(missing_ok=True)
        shutil.rmtree(path.with_suffix(""), ignore_errors=True)

async def stop(id):  # det som hann skrivas sparas
    if task := running.get(id):
        task.cancel()

async def decide(id, choice):
    """Svara på en fråga från en agent: "yes", "no" eller "always"."""
    if id in asked and not asked[id].done():
        asked[id].set_result(choice)

async def answer(id, agent_id):
    """Låt en agent svara. Ger en JSON-rad per händelse: "text", "step" och "ask", och sist "entry" eller "error"."""
    require(id not in running, "En agent svarar redan i samtalet.")
    chat, agent = load_chat(find("chats", id)), Agent.load(find("agents", agent_id))
    events: asyncio.Queue[dict | None] = asyncio.Queue()
    async def confirm(rule, detail):
        asked[id] = asyncio.get_running_loop().create_future()
        events.put_nowait({"ask": rule, "detail": detail})
        try:
            choice = await asked[id]
        finally:
            del asked[id]
        if choice == "always":
            agent.allow.append(rule)
            path = find("agents", agent_id)
            saved = Agent.load(path)  # läses om, för inställningarna kan ha ändrats i ett annat fönster
            saved.allow.append(rule)
            saved.save(path)
        return choice in ("yes", "always")
    async def write():
        try:
            if entry := await reply(chat, agent_id, agent, HOME / "chats" / id, events.put_nowait, confirm):
                path = find("chats", id)
                save_chat([*load_chat(path), entry], path)  # läses om, för det kan ha ändrats i ett annat fönster
            events.put_nowait({"entry": entry})
        except Problem as error:
            events.put_nowait({"error": str(error)})
    async def lines():
        try:
            while (event := await events.get()) is not None:
                yield json.dumps(event) + "\n"
        finally:
            task.cancel()  # fönstret stängdes, så ingen väntar på resten
    task = running[id] = asyncio.create_task(write())
    task.add_done_callback(lambda _: (running.pop(id), events.put_nowait(None)))
    return StreamingResponse(lines(), media_type="application/x-ndjson")

ACTIONS = {action.__name__: action for action in (list_models, get_all, save_agent, send, get_chat, get_log, delete, stop, decide, answer)}

async def api(request):
    # En annan webbplats kan inte skicka JSON hit utan att webbläsaren frågar först.
    require(request.headers.get("content-type") == "application/json", "Skicka JSON.")
    result = await ACTIONS[request.path_params["action"]](**await request.json())
    return result if isinstance(result, Response) else JSONResponse(result)

async def page(request):
    name = request.path_params.get("name", "index.html")
    # no-cache gör att ändringar syns när sidan laddas om.
    return Response((Path(__file__).parent / name).read_bytes(), 200, {"Cache-Control": "no-cache"}, PAGES[name])

def refuse(_, error):
    return JSONResponse(str(error) if isinstance(error, Problem) else "Något är fel i anropet.", 400)

errors = dict.fromkeys((Problem, ValueError, KeyError, TypeError, AttributeError, Exception), refuse)
app = Starlette(False, [Route("/api/{action}", api, methods=["POST"]), Route("/", page), Route("/{name}", page)], exception_handlers=errors)
# Bara anrop till den egna datorn släpps in, inte från andra webbplatser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, **OPTIONS)
