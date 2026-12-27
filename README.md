# MooHa

A small, modular harness for running AI agents on your own computer. Give each agent a role and a model, and let several of them answer one after another in the same chat.

![MooHa start screen](docs/screenshot.png)

## Features

- **Local models** through [Ollama](https://ollama.com). Your chats stay on your computer.
- **Agents you define yourself:** role, model, temperature, and whether the model should think before answering.
- **Several agents in one chat.** They answer in the order you pick them, and each one sees what the others wrote.
- **Replies appear as they are written,** and you can stop them at any time. What was written so far is kept.
- **Agents that read your files,** in a folder you choose. They can never change anything.
- **Saved chats.** Open an earlier chat from the sidebar and carry on.
- **Desktop app, web interface and terminal chat** built on the same code.

The interface is currently in Swedish.

## Requirements

- Python 3.11 or later
- [Ollama](https://ollama.com/download), running
- At least one model. The starter agent uses `qwen3.5:9b` (7.6 GB):

  ```
  ollama pull qwen3.5:9b
  ```

  On a smaller machine, pull a smaller model and select it in the agent's settings.

## Getting started

**Windows (PowerShell)**

```powershell
git clone https://github.com/PowerNible/MooHa.git
cd MooHa
py -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\python -m mooha.gui.server
```

**macOS and Linux**

```bash
git clone https://github.com/PowerNible/MooHa.git
cd MooHa
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m mooha.gui.server
```

Then open http://localhost:8000. Stop the server with Ctrl+C.

### Install as a Windows app

To start MooHa from the desktop or the Start menu, run this from the project folder after the steps above:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

It builds `MooHa.exe` and adds shortcuts. Ollama still needs to be installed. Run it again to update. The app keeps its agents and chats in `%APPDATA%\MooHa`, separate from the project folder.

To uninstall, delete the two shortcuts, `%LOCALAPPDATA%\Programs\MooHa` and `%APPDATA%\MooHa`.

To chat in the terminal instead, run `python -m mooha.cli` with the same Python, from the project folder.

## Using agents

MooHa starts with a single agent. Click **Ny agent** to add more, or **⋯** next to an agent to change it. The numbers in the sidebar show who answers first.

Each agent is a file in `agents/`, so you can also edit it by hand:

```toml
name = "Kritiker"
model = "qwen3.5:9b"
system_prompt = "You look for mistakes and weak arguments. Be specific."
tools = []
temperature = 0.3
thinking = false
```

Agents you create are ignored by Git and stay on your computer.

### Reading files

Choose a folder in an agent's settings, and the agent can list and read the text files in it, including subfolders. Each file it opens is shown above its reply. Files outside the folder are refused, and nothing can be changed. The files are only sent to your model server.

The model must support tools, as `qwen3.5` does. Other agents in the chat see the reply, not the files. In the `.toml` file this is `folder` together with `tools = ["list_files", "read_file"]`.

Long files are read in parts and fill up the context quickly, see [Long chats](#long-chats).

### Saved chats

Every chat is saved as a JSON file in `chats/` after each message. The files are ignored by Git. Chats in the terminal are not saved.

### Long chats

Ollama uses a short context window by default on many graphics cards, so agents may forget the start of a long chat. Set `OLLAMA_CONTEXT_LENGTH`, for example to `16384`, and restart Ollama. A longer context uses more memory.

## How it works

| File | Responsibility |
|---|---|
| `models.py` | Talks to the model server |
| `agent.py` | An agent: its settings, and how it answers |
| `tools.py` | The tools an agent can use |
| `chat.py` | The conversation, how each agent sees it, and saving it to a file |
| `cli.py` | Terminal chat |
| `gui/server.py` | Web server for the interface |
| `gui/app.py` | Opens the interface in its own window |

The GUI depends on the core, never the other way around. A model only knows the roles *user* and *assistant*, so `chat.py` gives every agent its own view: its own replies become *assistant*, and everything else becomes *user*, labelled with who wrote it.

## Limitations

- Agents can read files, but not write them, search the web or run programs.
- PDF and Word files cannot be read, only text.
- The server only accepts connections from your own computer.

## Roadmap

- [ ] More tools, such as searching in files
- [ ] Test tasks for comparing agents and models
- [ ] Ready-made `.exe` to download

## Development

```
python -m pip install -e ".[dev]"
python -m pytest
```

The tests use a fake model, so they run without Ollama.
