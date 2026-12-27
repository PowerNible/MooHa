import asyncio
import sys
from pathlib import Path

import httpx

from mooha.agent import load_config, make_agent
from mooha.chat import Chat
from mooha.models import explain_error


def main():
    """Chatta med en agent i terminalen."""
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "agents/assistent.toml")
    config = load_config(path)
    agent = make_agent(config)
    chat = Chat()
    print(f"{config.name} ({config.model}). Skriv exit för att avsluta. Ctrl+C stoppar ett svar.")

    while True:
        text = input("Du: ").strip()
        if text == "exit":
            break
        if not text:
            continue
        chat.add_user(text)
        try:
            print("AI: ", end="", flush=True)
            asyncio.run(
                chat.ask(
                    path.stem,
                    agent,
                    on_text=lambda piece: print(piece, end="", flush=True),
                    on_step=lambda step: print(f"\n[{step}]", flush=True),
                )
            )
            print()
        except httpx.HTTPError as error:
            print()
            print(explain_error(error, config.model))


if __name__ == "__main__":
    main()
