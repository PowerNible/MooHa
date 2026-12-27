import asyncio
import sys
from pathlib import Path

from mooha.core import Agent, Problem, reply, user_entry

def main():
    """Chatta med en agent i terminalen."""
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "agents/assistent.toml")
    agent, chat = Agent.load(path), []
    before = ""
    def show(event):
        nonlocal before
        kind = next(iter(event))
        shown = {"text": "{}", "thinking": "\033[2m{}\033[0m", "step": "[{}]"}[kind].format(event[kind])  # tankar visas svagare
        print("\n" * (kind != before or kind == "step") + shown, end="", flush=True)
        before = kind
    print(f"{agent.name} ({agent.model}). Type exit to quit. Ctrl+C stops a reply.")
    with asyncio.Runner() as runner:
        while (text := input("You: ").strip()) != "exit":
            if not text:
                continue
            chat.append(user_entry(text))
            print("AI: ", end="", flush=True)
            before = "text"
            try:
                entry = runner.run(reply(chat, path.stem, agent, show))
                chat += [entry] if entry else []
                print()
            except Problem as error:
                print(f"\n{error}")

if __name__ == "__main__":
    main()
