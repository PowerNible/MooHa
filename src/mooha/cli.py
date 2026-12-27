import asyncio
import sys
from pathlib import Path

from mooha import Problem
from mooha.core import Agent, reply, user_entry

def show(event: dict) -> None:
    print(event.get("text") or f"\n[{event['step']}]\n", end="", flush=True)

def main():
    """Chatta med en agent i terminalen."""
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "agents/assistent.toml")
    agent, chat, state = Agent.load(path), [], Path("chats") / f"terminal-{path.stem}"
    async def confirm(rule: str, detail: str) -> bool:
        choice = input(f"\n{detail}\n\nTillåt: {rule}? [j]a, [n]ej, [a]lltid: ").strip().lower()[:1]
        agent.allow += [rule] if choice == "a" else []  # gäller tills programmet avslutas
        return choice in ("j", "a")
    print(f"{agent.name} ({agent.model}). Skriv exit för att avsluta. Ctrl+C stoppar ett svar.")
    with asyncio.Runner() as runner:
        while (text := input("Du: ").strip()) != "exit":
            if not text:
                continue
            chat.append(user_entry(text))
            print("AI: ", end="", flush=True)
            try:
                entry = runner.run(reply(chat, path.stem, agent, state, show, confirm))
                chat += [entry] if entry else []
                print()
            except Problem as error:
                print(f"\n{error}")

if __name__ == "__main__":
    main()
