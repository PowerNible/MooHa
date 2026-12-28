# MooHa
Run AI agents on your own computer. Give each agent a role and a model, and let several of them answer one after another in the same chat.

![A coder fixes an error after asking for permission, and a critic comments on the solution](https://raw.githubusercontent.com/PowerNible/MooHa/main/docs/demo.gif)
*Real replies from `qwen3.5:4b` on a computer without a graphics card. The waiting is played faster.*

- **Local models** through [Ollama](https://ollama.com/download), so your chats stay on your computer.
- **Several agents in one chat.** They answer in the order you pick them, and each one sees what the others wrote.
- **A main agent that leads the others.** Flip a switch, and one agent splits up the work, gives tasks to its subagents and tells you the result. It can suggest new subagents, and you decide.
- **Agents that work in a folder you choose.** They read and search code, text, PDF, Word, PowerPoint and OpenDocument files. If you allow it, they edit code and run commands in a sandbox.
- **At home in your code editor.** Use your agents in Zed, JetBrains, Neovim or VS Code. They see type errors right after each change and look up where a name is defined and used.
- **Agents that use the web.** Turn it on for an agent, and it can search for recent facts and read pages. It asks before it visits a site you have not allowed.
- **You decide.** An agent asks before it changes anything, and shows the difference first. You can undo what a reply changed in your files.
- **Your chats stay with you.** MooHa refuses model servers on the internet and Ollama's cloud models, and never contacts anything on its own. An agent that uses the web only sends the searches and addresses you allow.
- **Replies appear as they are written.** If you stop one, what was written so far is kept.
- **Saved chats** in the sidebar, on Windows, macOS and Linux. Use MooHa in the browser, in the terminal or, on Windows and macOS, as a program with its own window.
- **In English or Swedish.** Choose the language of the window at the bottom of the sidebar.

## Getting started
1. Install [Ollama](https://ollama.com/download) and get a model. The starter agent uses `ollama pull qwen3.5:9b` (6.6 GB). On a smaller machine, pull a smaller model and select it in the agent's settings.
2. Download MooHa and start it. You need nothing else.
   - **Windows:** [the installer](https://github.com/PowerNible/MooHa/releases/latest/download/MooHa-windows-amd64-setup.exe), or [a zip file](https://github.com/PowerNible/MooHa/releases/latest/download/MooHa-windows-amd64.zip) that runs without being installed.
   - **macOS** with Apple silicon: [the app](https://github.com/PowerNible/MooHa/releases/latest/download/MooHa-macos-arm64.zip).
   - **Linux:** [the program](https://github.com/PowerNible/MooHa/releases/latest/download/MooHa-linux-x86_64.tar.gz). It opens in your browser.
3. If agents should run commands, install [Docker](https://docs.docker.com/get-started/get-docker/) and start it. MooHa asks before it builds the sandbox the first time, which takes a few minutes and about 2 GB.

- **The programs are not signed,** so Windows and macOS warn the first time you open them. All versions are under [Releases](https://github.com/PowerNible/MooHa/releases).
- **With [uv](https://docs.astral.sh/uv/getting-started/installation/)** instead, which also gets Python if you need it. MooHa then opens in your browser and runs until you press Ctrl+C in the terminal. Update it with `uv tool upgrade mooha`.
```
uv tool install mooha
mooha
```
- **To update** a program, download it again. Agents and chats are kept in `%APPDATA%\MooHa` on Windows and `~/.local/share/MooHa` on other systems, or in the folder `MOOHA_HOME` points to.
- **In the terminal:** `mooha chat` talks to the starter agent, and `mooha chat agent-coder` to the one in `agents/agent-coder.toml`. Ctrl+C stops a reply, and `exit` ends the chat. These chats are saved with the others.

## In your code editor
MooHa speaks the [Agent Client Protocol](https://agentclientprotocol.com/get-started/clients). In Zed, add this to the settings. Other editors need the same command and arguments. If you use a ready-made program, write the full path to it instead of `mooha`.
```json
{"agent_servers": {"MooHa": {"type": "custom", "command": "mooha", "args": ["acp", "assistant"]}}}
```
The agent works in the folder that is open, and the editor shows its questions. `assistant` is the name of the agent's file. An agent that has no folder in its own settings gets all tools here, but still asks before it changes anything. The chats also appear in the MooHa window.

## Using agents
Click **New agent** to add one, or **⋯** to change one. Each agent is a `.toml` file in `agents/`, and each chat a `.json` file in `chats/`.
- **Reading files:** choose a folder in the agent's settings. It can then read the files there, including subfolders and hidden files. PDF files that are scanned images have no text to read. Everything it does is shown above its reply. The model must support tools, as `qwen3.5` does. Other agents see the reply, not the files.
- **Changing files and running commands:** turn on **Can change files and run commands**. Commands run in Docker, where they only reach the folder and normally have no network. They cannot change the `.git` at the top of the folder. If there is none, MooHa makes an empty one that they cannot use either, so run `git init` yourself. They can change everything else in the folder, so look at the changes before you run the code outside the sandbox. A folder that has MooHa's own files, such as your whole home folder, cannot be used with the sandbox. All commands in a folder share one container until you close MooHa, so each one starts at once, and programs left running in the background are still there for the next one. The sandbox has Python, Node.js, Git and a compiler. If your project needs more, enter another image under **Advanced**.
- **Undoing changes:** below a reply that has changed files, click **Undo**, and **Redo** if you change your mind. The agent is told about it. If one of the files has been changed since then, nothing is touched. Files that commands have changed are not included. MooHa keeps a copy of the files next to the chat, until you delete the chat.
- **Using the web:** turn on **Can search and read the web**. This works without a folder too, but the model must support tools. The agent asks before each search and page until you choose **Always allow** for that site. The rule `fetch *` allows every site. An agent that also reads your files could put parts of them in an address, so look at what it asks for. Searches go to [Parallel](https://parallel.ai/mcp), which is free up to a limit and needs no account. Its [terms](https://parallel.ai/customer-terms) let it keep what is searched for and train its models on it, so do not let the agent search for secrets. Pages are read straight from their sites.
- **Internet for commands:** commands have no network unless you turn on **Commands can reach the internet** under **Advanced**, for example to install packages. They can then also send files from the folder, and reach other computers on your network and programs on your own.
- **Errors in the code:** after each change, a language server in the sandbox tells the agent which new errors it caused. This works for Python, JavaScript and TypeScript, and for Go, Rust, C and C++ if your image has `gopls`, `rust-analyzer` or `clangd`. An agent made before version 0.3 only looks up names after you turn one of its switches off, save, and turn it on again.
- **Long chats:** Ollama often uses a short context window. Set `OLLAMA_CONTEXT_LENGTH`, for example to `16384`, restart Ollama and enter the same number in the agent's settings. This uses more memory. When the window is almost full, MooHa clears old results and then summarizes the chat.
- **Plans and notes:** agents write a plan for larger tasks, tick off one step at a time and are reminded if they stop too early. The plan, their notes and long results are saved with the chat, so they can continue after a restart.
- **Finding out what went wrong:** click **Log** to see what the model was sent, what it answered, what each tool did and how long it took.

### Main agent and subagents
Turn on **Main agent leads** above the list of agents. The first agent you pick is then the main agent (★), and the others you pick are its subagents. Click ☆ to let another one lead.

![A planner has let a coder fix an error, and tells the user what was done](https://raw.githubusercontent.com/PowerNible/MooHa/main/docs/main-agent.png)

- **Tasks:** the main agent can do things itself, or give tasks to its subagents, one at a time. Each task is a card in its reply. Click a card to see what the subagent did and answered.
- **What subagents know:** only their task, not the chat. That leaves more room in the memory of a small model. A subagent cannot give tasks to others.
- **What subagents may do:** what their own settings say. If only one of them can change files, only that one does. You see who is asking, and **Always allow** only counts for that agent.
- **Suggestions:** if someone is missing, the main agent can suggest one of your other agents, or a new one that it writes a role for. You see the task, and nobody is added unless you say yes. A new agent gets the same model and folder as the main agent, but can only read until you change its settings.
- **When to use it:** for larger jobs with different parts. It takes longer than asking one agent, because every task takes several calls to the model. It is fastest when all of them use the same model, because then Ollama does not have to switch. The switch is only in the window, not in the terminal or your code editor.

### Advanced settings
Under **Advanced** in the agent's settings:
| Setting | What it does |
|---|---|
| Allow without asking | One rule per line: `run python -m pytest*`, `write src/*`, `fetch docs.python.org`, `use server__tool` or `download mooha-sandbox`. `*` means anything. **Always allow** adds a rule here when an agent asks. If a web page redirects to another site, that site needs a rule or an answer too. Commands that combine several, for example with `;` or `&&`, only match the exact same text or `run *`. |
| Sandbox | The Docker image for commands, language servers and MCP servers. If you leave it empty, everything runs directly on your computer and reaches what you reach, including the internet. Commands then need rules that start with `unsandboxed` instead of `run`, so what you allowed in the sandbox is not allowed outside it. |
| Check after changes | A command, such as `python -m pytest`, that runs after each change. The agent gets the errors and has to fix them. |
| Commands can reach the internet | Commands then need rules that start with `online` instead of `run`, so what you allowed without a network is not allowed with it. The check gets the network too. |
| Search engine | A search service for agents, with an address that ends in `/mcp`, for example `https://mcp.exa.ai/mcp`. It must work without a key. Or any search engine that shows its results as a web page. Write its address up to where the search words go, for example `http://localhost:8080/search?q=` for your own [SearXNG](https://docs.searxng.org). |
| MCP servers | One command per line that starts a [Model Context Protocol](https://modelcontextprotocol.io) server over stdio, such as `uvx mcp-server-time` or `npx -y some-server`. The servers run in the sandbox, where the folder is called `/work`. They always have network access and could send files from the folder, so only add ones you trust. Begin the line with `unsandboxed` if a server has to reach the rest of your computer. MooHa then asks before it starts. With more than five tools, the agent looks up the ones it needs instead of getting them all. |
| Model server | Any server with an OpenAI-compatible API on your computer or local network, such as LM Studio, llama.cpp or vLLM. If it needs a key, set `MOOHA_API_KEY` before you start MooHa. |
| Maximum steps | How many times the model may be called for one reply. |

## Development
You need Python 3.11 or later.
```
git clone https://github.com/PowerNible/MooHa.git
cd MooHa
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest
```
- **On Windows,** write `py` instead of `python` and `.venv\Scripts\python` instead of `.venv/bin/python`. `powershell -ExecutionPolicy Bypass -File install.ps1` builds `MooHa.exe` from the code and adds shortcuts.
- **Try your changes** with `.venv/bin/python -m mooha`. Set `MOOHA_HOME` to another folder first if you want to keep your own agents and chats out of it. The server only accepts connections from your own computer, and only with the key in the address that MooHa opens. The key is new each time.
- **How it fits together:** `core.py` runs the agents and keeps the chats, on top of `model.py` (the model server), `bench.py` (permissions, notes and the log), `tools.py` (what agents can do) and `web.py` (searches and web pages). `servers.py` talks to MCP servers and language servers, and `sandbox.py` starts them. `acp.py` (code editors), `__main__.py` (the terminal) and `gui/` build on the rest, never the other way around. Everything that can be stopped runs inside `bench.stoppable`.
- **A new tool** is a function with `@tool`. If it changes anything, it must call `bench.ask` first. A new language is one line in `servers.py`.
- **Every push** is tested on Windows, macOS and Linux. The test of the sandbox is skipped if Docker or the image `mooha-sandbox` is missing. To publish a version, change it in `src/mooha/__init__.py`. When that reaches `main` and all checks pass, the programs are added to a release and the package is sent to PyPI.

## License
[MIT](LICENSE)
