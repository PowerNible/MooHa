import tomllib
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


def load_config(path: Path) -> AgentConfig:
    """Läs en agent från en .toml-fil."""
    with open(path, "rb") as file:
        return AgentConfig(**tomllib.load(file))


def save_config(config: AgentConfig, path: Path) -> None:
    """Skriv en agent till en .toml-fil."""
    text = tomli_w.dumps(asdict(config))
    path.write_text(text, encoding="utf-8")


class Agent:
    def __init__(self, config: AgentConfig, model: ChatModel):
        self.config = config
        self.model = model
        self.messages = [{"role": "system", "content": config.system_prompt}]

    def configure(self, config: AgentConfig, model: ChatModel) -> None:
        """Byt inställningar utan att glömma samtalet."""
        self.config = config
        self.model = model
        self.messages[0] = {"role": "system", "content": config.system_prompt}

    def run(self, text: str) -> str:
        """Ta emot ett meddelande och returnera agentens slutsvar."""
        question = {"role": "user", "content": text}
        answer = self.model.chat(self.messages + [question])
        # Sparas först när modellen har svarat, så att ett fel inte
        # lämnar kvar en obesvarad fråga i samtalet.
        self.messages.append(question)
        self.messages.append({"role": "assistant", "content": answer})
        return answer
