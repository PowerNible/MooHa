"""Webbservern bakom fönstret. Allt körs i en tråd, så två ändringar kan aldrig krocka."""
import asyncio
import json
import re
import unicodedata
from datetime import datetime
from itertools import count
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from mooha.core import Agent, list_models, load_chat, load_title, reply, save_chat, user_entry
from mooha.tools import TOOLS, Problem, require

HOME = Path()  # här ligger mapparna med agenter och samtal
SUFFIX = {"agents": ".toml", "chats": ".json"}
# Typerna anges här, eftersom Windows ibland gissar fel för .js.
PAGES = {"index.html": "text/html", "style.css": "text/css", "app.js": "text/javascript", "icon.svg": "image/svg+xml"}
OPTIONS = {"ws": "none", "lifespan": "off", "access_log": False}  # sådant som MooHa inte använder
running: dict[str, asyncio.Task] = {}  # svaren som skrivs just nu, efter samtalets id

def find(kind: str, id: str) -> Path:
    path = HOME / kind / (id + SUFFIX[kind])
    # Är id mer än ett filnamn skulle det kunna peka utanför mappen.
    found = path.name == id + SUFFIX[kind] and path.is_file()
    require(found, "The agent does not exist." if kind == "agents" else "The chat does not exist.")
    return path

def unused(kind: str, base: str) -> Path:
    """En ledig fil: base, base-2, base-3 och så vidare."""
    (HOME / kind).mkdir(parents=True, exist_ok=True)
    names = (base + (f"-{number}" if number > 1 else "") + SUFFIX[kind] for number in count(1))
    return next(path for name in names if not (path := HOME / kind / name).exists())

# Funktionerna som fönstret kan anropa. Argumenten kommer som JSON.
async def get_all():
    """Alla agenter, och sparade samtal med det senast använda först."""
    agents, chats = [{"id": path.stem, **vars(Agent.load(path))} for path in sorted((HOME / "agents").glob("*.toml"))], []
    for path in (HOME / "chats").glob("*.json"):
        try:
            chats.append((changed := path.stat().st_mtime_ns, path.stem, load_title(path, changed)))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # en trasig fil ska inte dölja de andra
    return {"agents": agents, "chats": [{"id": id, "title": title} for _, id, title in sorted(chats, reverse=True)]}

async def save_agent(id=None, **given):
    """Spara en ny eller ändrad agent. Det som inte syns i fönstret, till exempel max_steps, behålls."""
    agent = Agent.load(find("agents", id)) if id else Agent("", "", "", [])
    agent.name, agent.model, agent.system_prompt = given["name"].strip(), given["model"].strip(), given["system_prompt"]
    agent.temperature, agent.thinking = float(given["temperature"]), bool(given.get("thinking"))
    require(0 < len(agent.name) <= 60 and agent.model and 0 <= agent.temperature <= 2, "Check the name, model and temperature.")
    # Windows sätter citattecken runt en sökväg som kopieras i Utforskaren.
    agent.folder = given.get("folder", "").strip().strip('"')
    if agent.folder:
        folder = Path(agent.folder).expanduser()
        require(folder.is_absolute() and folder.is_dir(), "The folder does not exist. Enter the full path.")
        agent.folder, agent.tools = str(folder), agent.tools or list(TOOLS)
    # "Min kritiker" blir agent-min-kritiker. Prefixet undviker namn som Windows reserverar, till exempel con.
    plain = unicodedata.normalize("NFKD", f"agent {agent.name}").encode("ascii", "ignore").decode().lower()
    path = find("agents", id) if id else unused("agents", re.sub(r"[^a-z0-9]+", "-", plain).strip("-"))
    agent.save(path)
    return path.stem

async def send(text, id=None):
    """Lägg till ett meddelande. Utan id skapas ett nytt samtal, så att det aldrig sparas tomma samtal."""
    require(text.strip(), "The message is empty.")
    path = find("chats", id) if id else unused("chats", datetime.now().strftime("%Y-%m-%d-%H%M%S"))
    entry = user_entry(text.strip())
    save_chat([*(load_chat(path) if id else []), entry], path)
    return {"id": path.stem, "entry": entry}

async def get_chat(id):
    return load_chat(find("chats", id))

async def delete(kind, id):
    find(kind, id).unlink()

async def stop(id):  # det som hann skrivas sparas
    if task := running.get(id):
        task.cancel()

async def answer(id, agent_id):
    """Låt en agent svara. Ger en JSON-rad per händelse: "thinking", "text" och "step", och sist "entry" eller "error"."""
    require(id not in running, "An agent is already answering in this chat.")
    chat, agent = load_chat(find("chats", id)), Agent.load(find("agents", agent_id))
    events: asyncio.Queue[dict | None] = asyncio.Queue()
    async def write():
        try:
            if entry := await reply(chat, agent_id, agent, events.put_nowait):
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

ACTIONS = {action.__name__: action for action in (list_models, get_all, save_agent, send, get_chat, delete, stop, answer)}

async def api(request):
    # En annan webbplats kan inte skicka JSON hit utan att webbläsaren frågar först.
    require(request.headers.get("content-type") == "application/json", "Send JSON.")
    result = await ACTIONS[request.path_params["action"]](**await request.json())
    return result if isinstance(result, Response) else JSONResponse(result)

async def page(request):
    name = request.path_params.get("name", "index.html")
    # no-cache gör att ändringar syns när sidan laddas om.
    return Response((Path(__file__).parent / name).read_bytes(), 200, {"Cache-Control": "no-cache"}, PAGES[name])

def refuse(_, error):
    return JSONResponse(str(error) if isinstance(error, Problem) else "Something is wrong with the request.", 400)

errors = dict.fromkeys((Problem, ValueError, KeyError, TypeError, AttributeError, Exception), refuse)
app = Starlette(False, [Route("/api/{action}", api, methods=["POST"]), Route("/", page), Route("/{name}", page)], exception_handlers=errors)
# Bara anrop till den egna datorn släpps in, inte från andra webbplatser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, **OPTIONS)
