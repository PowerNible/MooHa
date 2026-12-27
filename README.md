# MooHa
Run AI agents on your own computer. Give each agent a role and a model, and let several of them answer one after another in the same chat.

![MooHa start screen](docs/screenshot.png)
- **Local models** through [Ollama](https://ollama.com/download), so your chats stay on your computer.
- **Several agents in one chat.** They answer in the order you pick them, and each one sees what the others wrote.
- **Agents that read your files,** in a folder you choose. They can never change anything.
- **See how they think.** Each reply has a log with the model's thoughts, the files it opened and what it got from them. It fills in while the agent works and is saved with the chat.
- **Replies appear as they are written.** If you stop one, what was written so far is kept.
- **Saved chats** in the sidebar, as a **desktop app, web interface or terminal chat**.

## Getting started
You need Python 3.11 or later, and Ollama running with at least one model. The starter agent uses `ollama pull qwen3.5:9b` (6.6 GB). On a smaller machine, pull a smaller model and select it in the agent's settings.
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
Click **New agent** to add one, or **⋯** to change one. Each agent is a `.toml` file in `agents/`, see [`assistent.toml`](agents/assistent.toml), and each chat a `.json` file in `chats/`. Git ignores both, except the starter agent.
- **Reading files:** choose a folder in the agent's settings. It can then read the text files there, including subfolders and hidden files, but not PDF or Word. Each file it opens is listed in the log above its reply, and the text it read is saved there. The model must support tools, as `qwen3.5` does. Other agents see the reply, not the files.
- **The log:** click the line above a reply to open or close it. Thoughts are only there if **Think before answering** is on and the model can think, as `qwen3.5` can. Turn it off for faster replies. Other agents never see the log, and a reply that fails is not saved.
- **Long chats:** Ollama often uses a short context window, so agents may forget the start of a long chat or file. Set `OLLAMA_CONTEXT_LENGTH`, for example to `16384`, and restart Ollama. This uses more memory.

## Development
`core.py` talks to the model and keeps agents and chats, `tools.py` holds what agents can do, and `cli.py` and `gui/` build on them, never the other way around. The server only accepts connections from your own computer. Test with `pip install -e ".[dev]"` and `python -m pytest`. Ideas: more tools, such as searching in files, test tasks for comparing agents and models, and a ready-made `.exe`.
