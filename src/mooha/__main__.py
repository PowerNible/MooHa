"""The mooha command."""
import signal, socket
from argparse import ArgumentParser
from contextlib import suppress
from threading import Event, Thread

from mooha import Problem, core

def chat(agent_id: str) -> None:
    """Chat with an agent in the terminal."""
    def confirm(rule, detail):
        choice = input(f"\n{detail}\n\nAllow: {rule}? [y]es, [n]o, [a]lways: ").strip().lower()
        return {"y": "yes", "a": "always"}.get(choice[:1], "no")
    def listen():
        while ear.recv(1):
            for bench in [*core.running.values()]:
                bench.stop()
            heard.set()
    heard = Event()
    ear, mouth = socket.socketpair()  # Windows does not let Ctrl+C interrupt a thread that waits, but it can reach another one this way
    mouth.setblocking(False)
    signal.set_wakeup_fd(mouth.fileno())
    Thread(target=listen, daemon=True).start()
    agent, id = core.load_agent(core.find("agents", agent_id)), None
    print(f"{agent.name} ({agent.model}). Type exit to quit. Ctrl+C stops a reply.")
    while (text := input("You: ").strip()) != "exit":
        if text:
            id = core.send(text, id)["id"]
            print("AI: ", end="", flush=True)
            heard.clear()
            try:
                entry = core.answer(id, agent_id, lambda event: print(event.get("text") or f"\n[{event['step']}]\n", end="", flush=True), confirm)
                print()
                if not entry or "stopped" in entry:  # wait for the other thread to notice Ctrl+C too, or it could stop the next reply
                    heard.wait(1)
            except Problem as error:
                print(f"\n{error}")

def main() -> None:
    parser = ArgumentParser("mooha", description="Run AI agents on your own computer.")
    parser.add_argument("mode", nargs="?", choices=["window", "chat", "acp"], default="window", help="open the window (default), chat in the terminal, or serve a code editor")
    parser.add_argument("agent", nargs="?", default="assistant", help="the agent for chat and acp: the name of its file in the agents folder, without .toml")
    given = parser.parse_args()
    core.prepare()
    agents = sorted(file.stem for file in (core.HOME / "agents").glob("*.toml"))
    if given.mode == "window":
        from mooha.gui import server
        server.main()
    elif given.agent not in agents:
        parser.error(f"There is no agent {given.agent}. You have: {', '.join(agents)}.")
    elif given.mode == "chat":
        with suppress(EOFError, KeyboardInterrupt):  # Ctrl+D, or Ctrl+C when there is nothing to stop
            chat(given.agent)
    else:
        from mooha import acp
        acp.Editor(given.agent).listen()

if __name__ == "__main__":
    main()
