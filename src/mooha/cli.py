import sys
from pathlib import Path

import httpx

from mooha.agent import Agent, load_config
from mooha.models import ChatModel, explain_error


def main():
    """Ladda agenten, läs input, kör agent.run() och skriv ut svaret."""
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "agents/assistent.toml")
    config = load_config(path)
    agent = Agent(config, ChatModel(config.model, config.temperature))
    print(f"{config.name} ({config.model}). Skriv exit för att avsluta.")

    while True:
        text = input("Du: ").strip()
        if text == "exit":
            break
        if not text:
            continue
        try:
            print(f"AI: {agent.run(text)}")
        except httpx.HTTPError as error:
            print(explain_error(error, config.model))


if __name__ == "__main__":
    main()
