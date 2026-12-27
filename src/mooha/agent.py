import tomllib
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from pathlib import Path

import tomli_w

from mooha.models import ChatModel


@dataclass
class AgentConfig:
    name: str
    model: str
    system_prompt: str
    tools: list[str]
    max_steps: int = 10
    temperature: float = 0.7
    thinking: bool = False


def load_config(path: Path) -> AgentConfig:
    """Läs en agent från en .toml-fil."""
    with open(path, "rb") as file:
        return AgentConfig(**tomllib.load(file))


def save_config(config: AgentConfig, path: Path) -> None:
    """Skriv en agent till en .toml-fil."""
    text = tomli_w.dumps(asdict(config))
    path.write_text(text, encoding="utf-8")


class Agent:
    """En roll kopplad till en modell. Minns inget själv, historiken finns i Chat."""

    def __init__(self, config: AgentConfig, model: ChatModel):
        self.config = config
        self.model = model

    def answer(self, messages: list[dict], in_group: bool = False) -> AsyncIterator[str]:
        """Svara på ett samtal och ge tillbaka svaret bit för bit."""
        prompt = self.config.system_prompt
        if in_group:
            prompt += (
                "\n\nFlera deltar i samtalet. Inlägg från andra börjar med deras namn inom "
                f"hakparentes. Du är {self.config.name}. Svara bara för dig själv och skriv "
                "inte ditt eget namn först."
            )
        return self.model.stream([{"role": "system", "content": prompt}, *messages])


def make_agent(config: AgentConfig) -> Agent:
    return Agent(config, ChatModel(config.model, config.temperature, config.thinking))
