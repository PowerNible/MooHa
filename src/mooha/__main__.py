"""The mooha command."""
from argparse import ArgumentParser

from mooha.core import HOME, Agent, prepare_home

def main() -> None:
    parser = ArgumentParser("mooha", description="Run AI agents on your own computer.")
    parser.add_argument("mode", nargs="?", choices=["window", "chat", "acp"], default="window", help="open the window (default), chat in the terminal, or serve a code editor")
    parser.add_argument("agent", nargs="?", default="assistant", help="the agent for chat and acp: the name of its file in the agents folder, without .toml")
    given, home = parser.parse_args(), prepare_home(HOME)
    if given.mode == "window":
        from mooha.gui import app
        return app.main(home)
    path = home / "agents" / f"{given.agent}.toml"
    path.is_file() or parser.error(f"There is no agent {given.agent}. You have: {', '.join(sorted(file.stem for file in path.parent.glob('*.toml')))}.")
    from mooha import acp, cli
    (cli if given.mode == "chat" else acp).main(Agent.load(path), given.agent, home)

if __name__ == "__main__":
    main()
