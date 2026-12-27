# MooHa

Modular harness for running local AI models, with a graphical interface for adding agents and customizing their behavior.

## Requirements

- Python 3.11+
- [Ollama](https://ollama.com/download)
- A model, for example: `ollama pull qwen3.5:9b`

## Getting started (Windows)

```powershell
git clone https://github.com/PowerNible/MooHa.git
cd MooHa
py -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\python -m mooha.gui.server
```

Open http://localhost:8000.

Create and edit agents directly in the window: role, model and temperature. Each agent is saved as a file in `agents/`.
