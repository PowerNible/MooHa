"""Chatta med en agent i terminalen."""
import asyncio, sys
from pathlib import Path
from mooha.core import Problem, load_agent, reply, user_entry

def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "agents/assistent.toml")
    agent, chat, kinds = load_agent(path), [], ["text"]
    def show(event):
        kinds.append(next(iter(event)))
        shown = {"text": "{}", "thinking": "\033[2m{}\033[0m", "step": "[{}]"}[kinds[-1]].format(event[kinds[-1]])  # tankar visas svagare
        print("\n" * (kinds[-1] == "step" or kinds[-1] != kinds[-2]) + shown, end="", flush=True)
    print(f"{agent.name} ({agent.model}). Type exit to quit. Ctrl+C stops a reply.")
    with asyncio.Runner() as runner:
        while (text := input("You: ").strip()) != "exit":
            if not text: continue
            print("AI: ", end="", flush=True)
            chat, kinds = [*chat, user_entry(text)], ["text"]
            try: chat += filter(None, [runner.run(reply(chat, path.stem, agent, show))])
            except Problem as error: print(f"\n{error}", end="")
            print()
if __name__ == "__main__": main()
