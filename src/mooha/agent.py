import tomllib
from dataclasses import dataclass
from pathlib import Path

from mooha.models import ChatModel


@dataclass
class AgentConfig:
    name: str
    model: str
    system_prompt: str
    tools: list[str]
    max_steps: int = 10


def load_config(path: Path) -> AgentConfig:
    """Läs en agent från en .toml-fil."""
    with open(path, "rb") as file:
        return AgentConfig(**tomllib.load(file))


class Agent:
    def __init__(self, config: AgentConfig, model: ChatModel):
        self.config = config
        self.model = model
        self.messages = [{"role": "system", "content": config.system_prompt}]

    def run(self, text: str) -> str:
        """Ta emot ett meddelande och returnera agentens slutsvar."""
        question = {"role": "user", "content": text}
        answer = self.model.chat(self.messages + [question])
        # Sparas först när modellen har svarat, så att ett fel inte
        # lämnar kvar en obesvarad fråga i samtalet.
        self.messages.append(question)
        self.messages.append({"role": "assistant", "content": answer})
        return answer
