"""Webbservern bakom fönstret. Allt körs i en tråd, så två ändringar kan aldrig krocka."""
import asyncio, json, re, unicodedata, uvicorn
from datetime import datetime
from itertools import count
from pathlib import Path
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from mooha import core
from mooha.tools import TOOLS, Problem, require

HOME, SUFFIX = Path(), {"agents": ".toml", "chats": ".json"}  # i HOME ligger mapparna med agenter och samtal
# Typerna anges här, eftersom Windows ibland gissar fel för .js.
PAGES = {"index.html": "text/html", "style.css": "text/css", "app.js": "text/javascript", "icon.svg": "image/svg+xml"}
OPTIONS = {"ws": "none", "lifespan": "off", "access_log": False}  # sådant som MooHa inte använder
running = {}  # svaren som skrivs just nu, efter samtalets id

def find(kind, id, new=""):
    """Filen för id. Utan id en ledig fil för något nytt: new, new-2, new-3 och så vidare."""
    if id is None:
        (HOME / kind).mkdir(parents=True, exist_ok=True)
        paths = (HOME / kind / f"{new}{f'-{number}' if number > 1 else ''}{SUFFIX[kind]}" for number in count(1))
        return next(path for path in paths if not path.exists())
    path = HOME / kind / (id + SUFFIX[kind])  # är id mer än ett filnamn skulle det kunna peka utanför mappen
    require(path.name == id + SUFFIX[kind] and path.is_file(), f"The {kind[:-1]} does not exist.")
    return path

# Funktionerna som fönstret kan anropa. Argumenten kommer som JSON.
async def get_all():
    """Alla agenter, och sparade samtal med det senast använda först."""
    agents, chats = [{"id": path.stem, **vars(core.load_agent(path))} for path in sorted((HOME / "agents").glob("*.toml"))], []
    for path in (HOME / "chats").glob("*.json"):
        try: chats.append((changed := path.stat().st_mtime_ns, path.stem, core.load_title(path, changed)))
        except (OSError, ValueError, KeyError, TypeError): continue  # en trasig fil ska inte dölja de andra
    return {"agents": agents, "chats": [{"id": id, "title": title} for _, id, title in sorted(chats, reverse=True)]}
async def save_agent(id=None, **given):
    """Spara en ny eller ändrad agent. Det som inte syns i fönstret, till exempel max_steps, behålls."""
    # "Min kritiker" blir agent-min-kritiker. Prefixet undviker namn som Windows reserverar, till exempel con.
    plain = unicodedata.normalize("NFKD", f"agent {given['name']}").encode("ascii", "ignore").decode().lower()
    path = find("agents", id, re.sub(r"[^a-z0-9]+", "-", plain).strip("-"))
    agent = core.load_agent(path) if id else core.Agent(**core.AGENT)
    vars(agent).update({key: given.get(key, "").strip() for key in ("name", "model", "system_prompt", "folder")})
    agent.temperature, agent.thinking = float(given["temperature"]), bool(given.get("thinking"))
    require(0 < len(agent.name) <= 60 and agent.model and 0 <= agent.temperature <= 2, "Check the name, model and temperature.")
    if agent.folder:  # Windows sätter citattecken runt en sökväg som kopieras i Utforskaren
        folder = Path(agent.folder.strip('"')).expanduser()
        require(folder.is_absolute() and folder.is_dir(), "The folder does not exist. Enter the full path.")
        agent.folder, agent.tools = str(folder), agent.tools or list(TOOLS)
    core.save_agent(agent, path)
    return path.stem
async def get_chat(id): return core.load_chat(find("chats", id))
async def delete(kind, id): find(kind, id).unlink()
async def stop(id): id in running and running[id].cancel()  # det som hann skrivas sparas
async def send(agents, text=None, id=None):
    """Lägg till ett meddelande och låt agenterna svara i tur och ordning, så att nästa ser svaret före. Utan id skapas ett nytt samtal.
    Ger en JSON-rad per händelse: "id", sedan "agent", "thinking", "text", "step" och "entry" för varje svar. Går något fel kommer "error"."""
    require(id not in running, "An agent is already answering in this chat.")
    require(id if text is None else text.strip(), "The message is empty.")
    path, events = find("chats", id, datetime.now().strftime("%Y-%m-%d-%H%M%S")), asyncio.Queue()
    if text is not None:
        core.save_chat([*(core.load_chat(path) if id else []), core.user_entry(text.strip())], path)
        events.put_nowait({"id": path.stem})
    async def write():
        try:
            for agent_id in agents:
                chat, agent = await get_chat(path.stem), core.load_agent(find("agents", agent_id))
                events.put_nowait({"agent": agent.name})
                if entry := await core.reply(chat, agent_id, agent, events.put_nowait):
                    core.save_chat([*await get_chat(path.stem), entry], path)  # läses om, för det kan ha ändrats i ett annat fönster
                events.put_nowait({"entry": entry})
                if task.cancelling(): break
        except Problem as error: events.put_nowait({"error": str(error)})
    async def lines():
        try:
            while event := await events.get(): yield json.dumps(event) + "\n"
        finally: task.cancel()  # fönstret stängdes, så ingen väntar på resten
    task = running[path.stem] = asyncio.create_task(write())
    task.add_done_callback(lambda _: (running.pop(path.stem), events.put_nowait(None)))
    return StreamingResponse(lines(), media_type="application/x-ndjson")

ACTIONS = {action.__name__: action for action in (core.list_models, get_all, save_agent, get_chat, delete, stop, send)}
async def api(request):
    try:  # en annan webbplats kan inte skicka JSON hit utan att webbläsaren frågar först, och inte låtsas vara den här datorn
        own = request.headers.get("content-type") == "application/json" and request.url.hostname in ("localhost", "127.0.0.1")
        require(own, "Only MooHa itself can use this address.")
        result = await ACTIONS[request.path_params["action"]](**await request.json())
        return result if isinstance(result, Response) else JSONResponse(result)
    except Exception as error:
        return JSONResponse(str(error) if isinstance(error, Problem) else "Something is wrong with the request.", 400)
async def page(request):  # no-cache gör att ändringar syns när sidan laddas om
    name = request.path_params["name"] or "index.html"
    if name not in PAGES: return Response(status_code=404)
    return Response((Path(__file__).parent / name).read_bytes(), 200, {"Cache-Control": "no-cache"}, PAGES[name])
app = Starlette(routes=[Route("/api/{action}", api, methods=["POST"]), Route("/{name:path}", page)])
if __name__ == "__main__": uvicorn.run(app, host="127.0.0.1", port=8000, **OPTIONS)
