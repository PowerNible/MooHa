import re
import unicodedata
from dataclasses import asdict, replace
from pathlib import Path
from threading import Lock
from typing import Annotated

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints

from mooha.agent import Agent, AgentConfig, load_config, save_config
from mooha.models import ChatModel, explain_error, list_models

AGENTS_DIR = Path("agents")
PAGE = Path(__file__).parent / "index.html"

app = FastAPI()
# Bara anrop till den egna datorn släpps in, inte från andra webbplatser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

running: dict[str, Agent] = {}  # ett pågående samtal per agent
lock = Lock()  # en ändring eller ett meddelande i taget

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class Message(BaseModel):
    text: str


class Settings(BaseModel):
    """Det som går att ändra om en agent i fönstret."""

    name: Name
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    system_prompt: str
    temperature: float = Field(ge=0, le=2)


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


def make_model(config: AgentConfig) -> ChatModel:
    return ChatModel(config.model, config.temperature)


def get_agent(agent_id: str) -> Agent:
    """Hämta agentens samtal, eller starta ett nytt."""
    path = find_file(agent_id)
    if agent_id not in running:
        config = load_config(path)
        running[agent_id] = Agent(config, make_model(config))
    return running[agent_id]


@app.get("/")
def page():
    return FileResponse(PAGE)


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
        AGENTS_DIR.mkdir(exist_ok=True)
        agent_id = new_id(settings.name)
        save_config(AgentConfig(tools=[], **settings.model_dump()), AGENTS_DIR / f"{agent_id}.toml")
        return {"id": agent_id}


@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: str, settings: Settings):
    with lock:
        path = find_file(agent_id)
        # replace behåller det som inte syns i fönstret, till exempel tools.
        config = replace(load_config(path), **settings.model_dump())
        save_config(config, path)
        if agent_id in running:
            running[agent_id].configure(config, make_model(config))
        return {"id": agent_id}


@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: str):
    with lock:
        find_file(agent_id).unlink()
        running.pop(agent_id, None)


@app.get("/api/agents/{agent_id}/messages")
def messages(agent_id: str):
    return get_agent(agent_id).messages[1:]  # hoppa över systemprompten


@app.post("/api/agents/{agent_id}/messages")
def send(agent_id: str, message: Message):
    with lock:
        agent = get_agent(agent_id)
        try:
            return {"answer": agent.run(message.text)}
        except httpx.HTTPError as error:
            raise HTTPException(502, explain_error(error, agent.config.model))


@app.delete("/api/agents/{agent_id}/messages")
def reset(agent_id: str):
    """Glöm samtalet. Agentens fil läses om vid nästa meddelande."""
    with lock:
        running.pop(agent_id, None)


def main():
    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
