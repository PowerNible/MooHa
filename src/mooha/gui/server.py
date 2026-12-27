"""The web server behind the window. Everything runs in one thread, so two changes can never collide."""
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
from mooha.core import Agent, load_chat, load_title, prepare_home, reply, save_chat, user_entry
from mooha.model import list_models
from mooha.tools import TOOLS

HOME = Path()  # the folders with agents and chats are here
SUFFIX = {"agents": ".toml", "chats": ".json"}
# The types are listed here, because Windows sometimes guesses wrong for .js.
PAGES = {"index.html": "text/html", "style.css": "text/css", "app.js": "text/javascript", "icon.svg": "image/svg+xml"}
OPTIONS = {"ws": "none", "lifespan": "off", "access_log": False}  # things that MooHa does not use
running: dict[str, asyncio.Task] = {}  # the replies being written right now, by the id of the chat
asked: dict[str, asyncio.Future] = {}  # the questions waiting for the user, by the id of the chat

def find(kind: str, id: str) -> Path:
    path = HOME / kind / (id + SUFFIX[kind])
    # If id is more than a file name, it could point outside the folder.
    found = path.name == id + SUFFIX[kind] and path.is_file()
    require(found, "The agent does not exist." if kind == "agents" else "The chat does not exist.")
    return path

def unused(kind: str, base: str) -> Path:
    """An unused file: base, base-2, base-3 and so on."""
    (HOME / kind).mkdir(parents=True, exist_ok=True)
    names = (base + (f"-{number}" if number > 1 else "") + SUFFIX[kind] for number in count(1))
    return next(path for name in names if not (path := HOME / kind / name).exists())

# The functions that the window can call. The arguments arrive as JSON.
async def get_all():
    """All agents, an empty agent to start from, and saved chats with the latest one first."""
    show = lambda agent, id=None: {"id": id, "can_change": agent.can_change, **vars(agent)}  # noqa: E731
    agents, chats = [show(Agent.load(path), path.stem) for path in sorted((HOME / "agents").glob("*.toml"))], []
    for file in os.scandir(HOME / "chats") if (HOME / "chats").is_dir() else ():
        try:
            if file.name.endswith(".json"):
                chats.append((changed := file.stat().st_mtime_ns, file.name.removesuffix(".json"), load_title(file.path, changed)))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # a broken file should not hide the others
    return {"agents": agents, "blank": show(Agent("", "", "", [])), "chats": [{"id": id, "title": title} for _, id, title in sorted(chats, reverse=True)]}

async def save_agent(id=None, can_change=None, **given):
    """Save a new or changed agent. Anything that is not sent is kept."""
    agent = Agent.load(find("agents", id)) if id else Agent("", "", "", [])
    for name, kind in ((field.name, type(getattr(agent, field.name))) for field in fields(Agent) if field.name in given):
        value = given[name].splitlines() if kind is list and isinstance(given[name], str) else given[name]
        value = [line.strip() for line in value if line.strip()] if kind is list else kind(value)
        setattr(agent, name, value.strip() if kind is str and name != "system_prompt" else value)
    require(0 < len(agent.name) <= 60 and agent.model and 0 <= agent.temperature <= 2, "Check the name, model and temperature.")
    require(1 <= agent.max_steps <= 1000 and agent.context >= 2048, "The agent needs 1 to 1000 steps and at least 2048 tokens.")
    agent.folder = agent.folder.strip('"')  # Windows puts quotation marks around a path copied from Explorer
    if agent.folder:
        folder = Path(agent.folder).expanduser()
        require(folder.is_absolute() and folder.is_dir(), "The folder does not exist. Give the full path.")
        agent.folder = str(folder)
    # The tools only change when the user flips the switch, so that a list someone has written by hand is kept.
    if agent.folder and (not agent.tools or can_change not in (None, agent.can_change)):
        agent.tools = [name for name, tool in TOOLS.items() if can_change or not tool.changes]
    # "My critic" becomes agent-my-critic. The prefix avoids names that Windows reserves, for example con.
    plain = unicodedata.normalize("NFKD", f"agent {agent.name}").encode("ascii", "ignore").decode().lower()
    path = find("agents", id) if id else unused("agents", re.sub(r"[^a-z0-9]+", "-", plain).strip("-"))
    agent.save(path)
    return path.stem

async def send(text, id=None):
    """Add a message. Without an id a new chat is created, so that empty chats are never saved."""
    require(text.strip(), "The message is empty.")
    path = find("chats", id) if id else unused("chats", datetime.now().strftime("%Y-%m-%d-%H%M%S"))
    entry = user_entry(text.strip())
    save_chat([*(load_chat(path) if id else []), entry], path)
    return {"id": path.stem, "entry": entry}

async def get_chat(id):
    return load_chat(find("chats", id))

async def get_log(id):
    """The latest part of the chat's log: what the model got and answered, what the tools did and how long everything took."""
    file = find("chats", id).with_suffix(".jsonl")
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()[-200:]] if file.exists() else []

async def delete(kind, id):
    path = find(kind, id)
    path.unlink()
    if kind == "chats":
        path.with_suffix(".jsonl").unlink(missing_ok=True)
        shutil.rmtree(path.with_suffix(""), ignore_errors=True)

async def stop(id):  # what has been written so far is saved
    if task := running.get(id):
        task.cancel()

async def decide(id, choice):
    """Answer a question from an agent: "yes", "no" or "always"."""
    if id in asked and not asked[id].done():
        asked[id].set_result(choice)

async def answer(id, agent_id):
    """Let an agent reply. Yields one JSON line per event: "text", "step" and "ask", and finally "entry" or "error"."""
    require(id not in running, "An agent is already replying in this chat.")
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
            saved = Agent.load(path)  # read again, because the settings may have changed in another window
            saved.allow.append(rule)
            saved.save(path)
        return choice in ("yes", "always")
    async def write():
        try:
            if entry := await reply(chat, agent_id, agent, HOME / "chats" / id, events.put_nowait, confirm):
                path = find("chats", id)
                save_chat([*load_chat(path), entry], path)  # read again, because it may have changed in another window
            events.put_nowait({"entry": entry})
        except Problem as error:
            events.put_nowait({"error": str(error)})
    async def lines():
        try:
            while (event := await events.get()) is not None:
                yield json.dumps(event) + "\n"
        finally:
            task.cancel()  # the window was closed, so nobody is waiting for the rest
    task = running[id] = asyncio.create_task(write())
    task.add_done_callback(lambda _: (running.pop(id), events.put_nowait(None)))
    return StreamingResponse(lines(), media_type="application/x-ndjson")

ACTIONS = {action.__name__: action for action in (list_models, get_all, save_agent, send, get_chat, get_log, delete, stop, decide, answer)}

async def api(request):
    # Another website cannot send JSON here without the browser asking first.
    require(request.headers.get("content-type") == "application/json", "Send JSON.")
    result = await ACTIONS[request.path_params["action"]](**await request.json())
    return result if isinstance(result, Response) else JSONResponse(result)

async def page(request):
    name = request.path_params.get("name", "index.html")
    # no-cache makes changes visible when the page is reloaded.
    return Response((Path(__file__).parent / name).read_bytes(), 200, {"Cache-Control": "no-cache"}, PAGES[name])

def refuse(_, error):
    return JSONResponse(str(error) if isinstance(error, Problem) else "Something is wrong with the request.", 400)

errors = dict.fromkeys((Problem, ValueError, KeyError, TypeError, AttributeError, Exception), refuse)
app = Starlette(False, [Route("/api/{action}", api, methods=["POST"]), Route("/", page), Route("/{name}", page)], exception_handlers=errors)
# Only requests to this computer are let in, not from other websites.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

if __name__ == "__main__":
    prepare_home(HOME)
    uvicorn.run(app, host="127.0.0.1", port=8000, **OPTIONS)
