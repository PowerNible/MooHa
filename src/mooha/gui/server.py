from pathlib import Path
from threading import Lock

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from mooha.agent import Agent, load_config
from mooha.models import ChatModel, explain_error

AGENTS_DIR = Path("agents")
PAGE = Path(__file__).parent / "index.html"

app = FastAPI()
# Bara anrop till den egna datorn släpps in, inte från andra webbplatser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

running: dict[str, Agent] = {}  # ett pågående samtal per agent
lock = Lock()  # ett meddelande i taget


class Message(BaseModel):
    text: str


def agent_files() -> dict[str, Path]:
    return {path.stem: path for path in sorted(AGENTS_DIR.glob("*.toml"))}


def get_agent(agent_id: str) -> Agent:
    """Hämta agentens samtal, eller starta ett nytt."""
    files = agent_files()
    if agent_id not in files:
        raise HTTPException(404, "Agenten finns inte.")
    if agent_id not in running:
        config = load_config(files[agent_id])
        running[agent_id] = Agent(config, ChatModel(config.model))
    return running[agent_id]


@app.get("/")
def page():
    return FileResponse(PAGE)


@app.get("/api/agents")
def list_agents():
    result = []
    for agent_id, path in agent_files().items():
        config = load_config(path)
        result.append({"id": agent_id, "name": config.name, "model": config.model})
    return result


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
