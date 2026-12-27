import asyncio
import json
import re
import unicodedata
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Annotated

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints

from mooha.agent import AgentConfig, load_config, make_agent, save_config
from mooha.chat import Chat, load_chat, save_chat
from mooha.models import explain_error, list_models
from mooha.tools import READ_TOOLS

AGENTS_DIR = Path("agents")
CHATS_DIR = Path("chats")
GUI_DIR = Path(__file__).parent
FRESH = {"Cache-Control": "no-cache"}  # så att ändringar syns när sidan laddas om

app = FastAPI()
# Bara anrop till den egna datorn släpps in, inte från andra webbplatser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

lock = Lock()  # en ändring av filerna i taget
running: dict[str, asyncio.Task] = {}  # svaren som skrivs just nu, efter samtalets id

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class Message(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Settings(BaseModel):
    """Det som går att ändra om en agent i fönstret."""

    name: Name
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    system_prompt: str
    temperature: float = Field(ge=0, le=2)
    thinking: bool = False
    folder: str = ""


def apply(settings: Settings, config: AgentConfig) -> AgentConfig:
    """Lägg in inställningarna och behåll det som inte syns i fönstret, till exempel max_steps."""
    # Windows sätter citattecken runt en sökväg som kopieras i Utforskaren.
    folder = settings.folder.strip().strip('"')
    if folder:
        path = Path(folder).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise HTTPException(400, "Mappen finns inte. Ange hela sökvägen.")
        folder = str(path)
    tools = config.tools or (READ_TOOLS if folder else [])
    return replace(config, **settings.model_dump() | {"folder": folder, "tools": tools})


def agent_files() -> dict[str, Path]:
    return {path.stem: path for path in sorted(AGENTS_DIR.glob("*.toml"))}


def find_file(agent_id: str) -> Path:
    # Slår upp bland filer som finns, så att ett id aldrig kan peka utanför mappen.
    files = agent_files()
    if agent_id not in files:
        raise HTTPException(404, "Agenten finns inte.")
    return files[agent_id]


def new_id(name: str) -> str:
    """Gör ett ledigt filnamn av agentens namn: "Min kritiker" blir "agent-min-kritiker"."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    # Prefixet undviker namn som Windows reserverar, till exempel "con".
    base = f"agent-{slug}" if slug else "agent"
    agent_id, number = base, 2
    while agent_id in agent_files():
        agent_id, number = f"{base}-{number}", number + 1
    return agent_id


def chat_files() -> dict[str, Path]:
    return {path.stem: path for path in CHATS_DIR.glob("*.json")}


def find_chat(chat_id: str) -> Path:
    files = chat_files()
    if chat_id not in files:
        raise HTTPException(404, "Samtalet finns inte.")
    return files[chat_id]


def open_chat(path: Path) -> Chat:
    try:
        return load_chat(path)
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(500, "Samtalet går inte att läsa.")


def new_chat_id() -> str:
    """Tiden då samtalet började, till exempel "2026-01-31-154502"."""
    base = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    chat_id, number = base, 2
    while chat_id in chat_files():
        chat_id, number = f"{base}-{number}", number + 1
    return chat_id


@app.get("/")
def page():
    return FileResponse(GUI_DIR / "index.html", headers=FRESH)


@app.get("/style.css")
def style():
    return FileResponse(GUI_DIR / "style.css", headers=FRESH)


@app.get("/icon.svg")
def icon():
    return FileResponse(GUI_DIR / "icon.svg", media_type="image/svg+xml", headers=FRESH)


@app.get("/app.js")
def script():
    # Typen sätts här, eftersom Windows ibland gissar fel för .js.
    return FileResponse(GUI_DIR / "app.js", media_type="text/javascript", headers=FRESH)


@app.get("/api/models")
def models():
    try:
        return list_models()
    except httpx.HTTPError as error:
        raise HTTPException(502, explain_error(error, ""))


@app.get("/api/agents")
def list_agents():
    return [{"id": agent_id, **asdict(load_config(path))} for agent_id, path in agent_files().items()]


@app.post("/api/agents")
def create_agent(settings: Settings):
    with lock:
        config = apply(settings, AgentConfig("", "", "", []))
        AGENTS_DIR.mkdir(exist_ok=True)
        agent_id = new_id(settings.name)
        save_config(config, AGENTS_DIR / f"{agent_id}.toml")
        return {"id": agent_id}


@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: str, settings: Settings):
    with lock:
        path = find_file(agent_id)
        save_config(apply(settings, load_config(path)), path)
        return {"id": agent_id}


@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: str):
    with lock:
        find_file(agent_id).unlink()


@app.get("/api/chats")
def list_chats():
    """Sparade samtal, det senast använda först."""
    found = []
    for chat_id, path in chat_files().items():
        try:
            found.append((path.stat().st_mtime_ns, chat_id, load_chat(path).title))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # en trasig eller nyss borttagen fil ska inte dölja de andra
    return [{"id": chat_id, "title": title} for _, chat_id, title in sorted(found, reverse=True)]


@app.post("/api/chats")
def create_chat(message: Message):
    """Samtalet skapas med sitt första inlägg, så att det aldrig sparas tomma samtal."""
    with lock:
        CHATS_DIR.mkdir(parents=True, exist_ok=True)
        chat, chat_id = Chat(), new_chat_id()
        entry = chat.add_user(message.text)
        save_chat(chat, CHATS_DIR / f"{chat_id}.json")
        return {"id": chat_id, "entry": asdict(entry)}


@app.get("/api/chats/{chat_id}")
def get_chat(chat_id: str):
    return [asdict(entry) for entry in open_chat(find_chat(chat_id)).entries]


@app.post("/api/chats/{chat_id}/messages")
def add_message(chat_id: str, message: Message):
    with lock:
        path = find_chat(chat_id)
        chat = open_chat(path)
        entry = chat.add_user(message.text)
        save_chat(chat, path)
        return {"id": chat_id, "entry": asdict(entry)}


@app.post("/api/chats/{chat_id}/replies/{agent_id}")
async def reply(chat_id: str, agent_id: str):
    """Låt en agent svara. Fönstret anropar detta en gång per agent, i tur och ordning.

    Svaret är en JSON-rad per händelse: först många {"text": ...} och
    {"step": ...}, och sist {"entry": ...} eller {"error": ...}.
    """
    if chat_id in running:
        raise HTTPException(409, "En agent svarar redan i samtalet.")
    chat = open_chat(find_chat(chat_id))
    # Filen läses varje gång, så ändrade inställningar gäller direkt.
    config = load_config(find_file(agent_id))
    events: asyncio.Queue[dict | None] = asyncio.Queue()

    async def answer():
        try:
            entry = await chat.ask(
                agent_id,
                make_agent(config),
                on_text=lambda piece: events.put_nowait({"text": piece}),
                on_step=lambda step: events.put_nowait({"step": step}),
            )
        except httpx.HTTPError as error:
            events.put_nowait({"error": explain_error(error, config.model)})
            return
        if entry:
            with lock:
                # Läses om, eftersom samtalet kan ha ändrats i ett annat fönster.
                path = find_chat(chat_id)
                latest = open_chat(path)
                latest.entries.append(entry)
                save_chat(latest, path)
        events.put_nowait({"entry": asdict(entry) if entry else None})

    def finished(_):
        del running[chat_id]
        events.put_nowait(None)

    async def lines():
        try:
            while (event := await events.get()) is not None:
                yield json.dumps(event) + "\n"
        finally:
            task.cancel()  # fönstret stängdes, så ingen väntar på resten

    task = running[chat_id] = asyncio.create_task(answer())
    task.add_done_callback(finished)
    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/chats/{chat_id}/stop")
async def stop(chat_id: str):
    """Avbryt svaret som skrivs. Det som hann skrivas sparas."""
    if task := running.get(chat_id):
        task.cancel()


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: str):
    with lock:
        find_chat(chat_id).unlink()


def main():
    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
