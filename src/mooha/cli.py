"""Chat with an agent in the terminal."""
import asyncio
from pathlib import Path

from mooha import Problem
from mooha.core import Agent, reply, user_entry

def show(event: dict) -> None:
    print(event.get("text") or f"\n[{event['step']}]\n", end="", flush=True)

def main(agent: Agent, id: str, home: Path) -> None:
    chat = []
    async def confirm(rule: str, detail: str) -> bool:
        choice = input(f"\n{detail}\n\nAllow: {rule}? [y]es, [n]o, [a]lways: ").strip().lower()[:1]
        agent.allow += [rule] if choice == "a" else []  # applies until the program ends
        return choice in ("y", "a")
    print(f"{agent.name} ({agent.model}). Type exit to quit. Ctrl+C stops a reply.")
    with asyncio.Runner() as runner:
        while (text := input("You: ").strip()) != "exit":
            if not text:
                continue
            chat.append(user_entry(text))
            print("AI: ", end="", flush=True)
            try:
                entry = runner.run(reply(chat, id, agent, home / "chats" / f"terminal-{id}", show, confirm))
                chat += [entry] if entry else []
                print()
            except Problem as error:
                print(f"\n{error}")
