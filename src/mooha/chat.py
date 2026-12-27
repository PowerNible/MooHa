import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Lock

from mooha.agent import Agent, Step

USER = "user"

_files = Lock()  # Windows kan inte byta ut en fil medan den läses


@dataclass
class Entry:
    author: str  # USER eller agentens id
    name: str
    text: str
    steps: list[str] = field(default_factory=list)  # vad agenten gjorde, till exempel läste en fil


class Chat:
    """Ett samtal som flera agenter kan delta i. Äger historiken."""

    def __init__(self):
        self.entries: list[Entry] = []

    @property
    def title(self) -> str:
        """Första raden i första inlägget, avkortad."""
        line = self.entries[0].text.strip().split("\n")[0] if self.entries else ""
        return line if len(line) <= 60 else line[:59].rstrip() + "…"

    def add_user(self, text: str) -> Entry:
        entry = Entry(USER, "Användaren", text)
        self.entries.append(entry)
        return entry

    async def ask(
        self,
        agent_id: str,
        agent: Agent,
        on_text: Callable[[str], None],
        on_step: Callable[[str], None] = lambda step: None,
    ) -> Entry | None:
        """Låt en agent svara på samtalet så här långt.

        on_text får varje bit av svaret när den kommer, och on_step det agenten
        gör på vägen. Avbryts anropet behålls det som hann skrivas. Var det ingenting returneras None.
        """
        others = any(entry.author not in (USER, agent_id) for entry in self.entries)
        text, steps = "", []
        try:
            async for piece in agent.answer(self.messages_for(agent_id), in_group=others):
                if isinstance(piece, Step):
                    steps.append(piece.text)
                    on_step(piece.text)
                else:
                    text += piece
                    on_text(piece)
        except asyncio.CancelledError:
            if not text.strip():
                return None
        # Sparas först när svaret är slut, så att ett fel inte stör historiken.
        entry = Entry(agent_id, agent.config.name, text, steps)
        self.entries.append(entry)
        return entry

    def messages_for(self, agent_id: str) -> list[dict]:
        """Samtalet sett från en agent.

        En modell känner bara till rollerna user och assistant. Agentens egna
        svar blir assistant. Allt annat blir user, märkt med vem som skrev det
        om fler än en agent är med.
        """
        others = any(entry.author not in (USER, agent_id) for entry in self.entries)
        messages: list[dict] = []
        for entry in self.entries:
            if entry.author == agent_id:
                role, text = "assistant", entry.text
            else:
                role, text = "user", f"[{entry.name}]: {entry.text}" if others else entry.text
            # Många modeller kräver att rollerna turas om, så inlägg i rad slås ihop.
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += "\n\n" + text
            else:
                messages.append({"role": role, "content": text})
        return messages


def load_chat(path: Path) -> Chat:
    """Läs ett samtal från en .json-fil."""
    with _files:
        data = json.loads(path.read_text(encoding="utf-8"))
    chat = Chat()
    chat.entries = [Entry(**entry) for entry in data["entries"]]
    return chat


def save_chat(chat: Chat, path: Path) -> None:
    """Skriv ett samtal till en .json-fil."""
    data = {"entries": [asdict(entry) for entry in chat.entries]}
    # Skrivs bredvid och byts sedan ut, så att ett avbrott aldrig lämnar en halv fil.
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    with _files:
        draft.replace(path)
