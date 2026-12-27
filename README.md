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

To use another model, change `model` in `agents/assistent.toml`.
