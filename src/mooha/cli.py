import asyncio
import sys
from pathlib import Path

from mooha.core import Agent, Problem, reply, user_entry

def main():
    """Chatta med en agent i terminalen."""
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "agents/assistent.toml")
    agent, chat = Agent.load(path), []
    show = lambda event: print(event.get("text") or f"\n[{event['step']}]\n", end="", flush=True)  # noqa: E731
    print(f"{agent.name} ({agent.model}). Skriv exit för att avsluta. Ctrl+C stoppar ett svar.")
    with asyncio.Runner() as runner:
        while (text := input("Du: ").strip()) != "exit":
            if not text:
                continue
            chat.append(user_entry(text))
            print("AI: ", end="", flush=True)
            try:
                entry = runner.run(reply(chat, path.stem, agent, show))
                chat += [entry] if entry else []
                print()
            except Problem as error:
                print(f"\n{error}")

if __name__ == "__main__":
    main()
