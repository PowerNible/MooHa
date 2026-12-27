from dataclasses import dataclass

from mooha.agent import Agent

USER = "user"


@dataclass
class Entry:
    author: str  # USER eller agentens id
    name: str
    text: str


class Chat:
    """Ett samtal som flera agenter kan delta i. Äger historiken."""

    def __init__(self):
        self.entries: list[Entry] = []

    def add_user(self, text: str) -> Entry:
        entry = Entry(USER, "Användaren", text)
        self.entries.append(entry)
        return entry

    def ask(self, agent_id: str, agent: Agent) -> Entry:
        """Låt en agent svara på samtalet så här långt."""
        others = any(entry.author not in (USER, agent_id) for entry in self.entries)
        text = agent.answer(self.messages_for(agent_id), in_group=others)
        # Sparas först när svaret har kommit, så att ett fel inte stör historiken.
        entry = Entry(agent_id, agent.config.name, text)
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
