# MooHa
Run AI agents on your own computer. Give each agent a role and a model, and let several of them answer one after another in the same chat. The interface is in Swedish.

![MooHa start screen](docs/screenshot.png)
- **Local models** through [Ollama](https://ollama.com/download), so your chats stay on your computer.
- **Several agents in one chat.** They answer in the order you pick them, and each one sees what the others wrote.
- **Agents that work in a folder you choose.** They read and search files, and if you allow it, they edit code, run commands in a sandbox and fetch web pages.
- **You decide.** An agent asks before it changes anything, and shows the difference first.
- **Nothing goes to the cloud.** MooHa refuses model servers on the internet and Ollama's cloud models, and never contacts anything on its own.
- **Replies appear as they are written.** If you stop one, what was written so far is kept.
- **Saved chats** in the sidebar, as a **desktop app, web interface or terminal chat**.

## Getting started
You need Python 3.11 or later, and Ollama running with at least one model. The starter agent uses `ollama pull qwen3.5:9b` (7.6 GB). On a smaller machine, pull a smaller model and select it in the agent's settings.
```
git clone https://github.com/PowerNible/MooHa.git
cd MooHa
python -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m mooha.gui.server
```
- **On Windows,** write `py` instead of `python` and `.venv\Scripts\python` instead of `.venv/bin/python`. Then open http://localhost:8000. To chat in the terminal, run `mooha.cli` instead of `mooha.gui.server`; those chats are not saved.
- **Windows app:** `powershell -ExecutionPolicy Bypass -File install.ps1` builds `MooHa.exe` and adds shortcuts. Run it again to update. Agents and chats are kept in `%APPDATA%\MooHa`. To uninstall, delete that folder, `%LOCALAPPDATA%\Programs\MooHa` and the two shortcuts.

## Using agents
Click **Ny agent** to add one, or **⋯** to change one. Each agent is a `.toml` file in `agents/`, see [`assistent.toml`](agents/assistent.toml), and each chat a `.json` file in `chats/`. Git ignores both, except the starter agent.
- **Reading files:** choose a folder in the agent's settings. It can then read the text files there, including subfolders and hidden files, but not PDF or Word. Everything it does is shown above its reply. The model must support tools, as `qwen3.5` does. Other agents see the reply, not the files.
- **Changing files and running commands:** turn on **Får ändra filer och köra kommandon**. Commands run in [Docker](https://docs.docker.com/get-started/get-docker/), where they only reach the folder, have no network and cannot change `.git`. Run `docker pull python:3.13-slim` first, or enter an image with the tools your project needs. If you leave **Sandlåda** empty, commands run directly on your computer, with access to everything you have access to.
- **Long chats:** Ollama often uses a short context window. Set `OLLAMA_CONTEXT_LENGTH`, for example to `16384`, restart Ollama and enter the same number in the agent's settings. This uses more memory. When the window is almost full, MooHa clears old results and then summarizes the chat.
- **Plans and notes:** agents write a plan for larger tasks, tick off one step at a time and are reminded if they stop too early. The plan, their notes and long results are saved with the chat, so they can continue after a restart.
- **Finding out what went wrong:** click **Logg** to see what the model was sent, what it answered, what each tool did and how long it took.

Under **Avancerat** in the agent's settings:
| Setting | What it does |
|---|---|
| Tillåt utan att fråga | One rule per line: `kör python -m pytest*`, `skriv src/*`, `hämta docs.python.org` or `använd server__tool`. `*` means anything. Commands that combine several, for example with `;` or `&&`, only match the exact same text or `kör *`. |
| Kontroll efter ändringar | A command, such as `python -m pytest`, that runs after each change. The agent gets the errors and has to fix them. |
| MCP-servrar | One command per line that starts a [Model Context Protocol](https://modelcontextprotocol.io) server over stdio. The servers run outside the sandbox, so only add ones you trust. With more than five tools, the agent looks up the ones it needs instead of getting them all. |
| Modellserver | Any server with an OpenAI-compatible API on your computer or local network, such as LM Studio, llama.cpp or vLLM. If it needs a key, set `MOOHA_API_KEY` before you start MooHa. |
| Högst antal steg | How many times the model may be called for one reply. |

## Development
`core.py` runs the agents and keeps the chats, on top of `model.py` (the model server), `bench.py` (permissions, notes and the log), `tools.py` (what agents can do), `sandbox.py` and `mcp.py`. `cli.py` and `gui/` build on them, never the other way around. A new tool is a function in `tools.py` with `@tool`; if it changes anything, it must call `bench.ask` first. The server only accepts connections from your own computer. Test with `pip install -e ".[dev]"` and `python -m pytest`. Ideas: test tasks for comparing agents and models, and a ready-made `.exe`.
