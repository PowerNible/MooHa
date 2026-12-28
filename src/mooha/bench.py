"""The workbench that the tools share during a reply. It decides what is allowed, what is saved and what is logged."""
import json, re
from contextlib import contextmanager, suppress
from fnmatch import fnmatchcase
from pathlib import Path
from time import monotonic, strftime

from mooha import Problem, Stopped, require, sandbox, servers
from mooha.documents import KINDS
from mooha.model import parse
from mooha.sandbox import OUTSIDE
from mooha.tools import TOOLS, Tool, decode, load, text

NOTES = ".mooha"  # paths that start like this lead to the chat's own folder instead of the agent's
FEW = 5  # this many tools from MCP servers are always sent. If there are more, the model has to look them up.

def allowed(rule: str, allow: list[str]) -> bool:
    """Whether anything in the list allows the rule. A * means anything, but does not allow several commands at once."""
    kind = rule.partition(" ")[0]
    combined = kind in ("run", "online", "unsandboxed") and re.search(r"[;&|<>`$()%\n\r]", rule)
    return any(pattern in (rule, f"{kind} *") or not combined and fnmatchcase(rule, pattern) for pattern in allow)

def read_arguments(tool: Tool, written: str) -> dict:
    """The model's arguments, corrected to what the tool expects."""
    def fit(name, value):
        kind = tool.parameters.get("properties", {}).get(name, {}).get("type")
        return int(value) if kind == "integer" else json.dumps(value, ensure_ascii=False) if kind == "string" and not isinstance(value, str) else value
    given = parse(written or "{}")
    given = parse(given) if isinstance(given, str) else given  # sometimes there is JSON inside the JSON
    require(isinstance(given, dict), "The arguments must be a JSON object.")
    given = {name: fit(name, value) for name, value in given.items() if value is not None}
    missing = [name for name in tool.parameters.get("required", []) if name not in given]
    require(not missing, f"Missing arguments: {', '.join(missing)}.")
    return given

def find_tools(bench, query: str) -> str:
    points = {name: sum(word in f"{name} {bench.tools[name].description}".lower() for word in query.lower().split()) for name in bench.hidden}
    best = sorted(filter(points.get, points), key=points.get, reverse=True)[:FEW]
    require(best, "No tool matches. Try another word, or one of the names in the description.")
    bench.hidden -= {*best}
    return f"You can now use: {', '.join(best)}"

def tools_for(agent, leads: bool = False) -> dict[str, Tool]:
    """The tools that an agent can use with its settings."""
    names = agent.tools or [name for name in TOOLS if leads and not TOOLS[name].needs]  # the main agent can always make plans
    tools = {name: TOOLS[name] for name in names if name in TOOLS and (agent.folder or TOOLS[name].needs in ("", "can_browse"))}
    # Without a folder, the web or subagents there is nothing to use the others for.
    return tools if agent.folder or leads or any(tool.needs == "can_browse" for tool in tools.values()) else {}

class Bench:
    def __init__(self, agent, state: Path, confirm, leads: bool = False):
        self.agent, self.state, self.confirm = agent, state.resolve(), confirm
        self.folder = Path(agent.folder).resolve() if agent.folder else self.state
        self.limit = min(agent.context * 3 // 4, 30_000)  # characters in one tool result, so at most a quarter of the context
        self.tools = tools_for(agent, leads)
        self.hidden, self.refused, self.changed, self.failure, self.waited = set(), [], False, "", 0.0
        self.done, self.repeated = [], 0  # the calls so far, and how many of the last few that gave the same as the latest one
        self.written: set[str] = set()  # the files that have really been changed, whatever the model says
        self.before: dict[Path, tuple[str, bytes | None]] = {}  # their names and what was in them before the reply, or None if they are new
        self.stopped, self.interrupt = False, lambda: None

    def can(self, need: str) -> bool:
        return any(tool.needs == need for tool in self.tools.values())

    @contextmanager
    def stoppable(self, interrupt):
        """Everything that may take long happens in here, so that the user can stop it. Only then is interrupt called, from another thread."""
        outer, self.interrupt = self.interrupt, interrupt  # a subagent's whole task is stoppable, and so is each question it asks
        try:
            if self.stopped:  # it came just before
                self.stop()
            yield
        except KeyboardInterrupt:
            self.stop()
        finally:
            self.interrupt = outer
            if self.stopped:
                raise Stopped

    def stop(self) -> None:
        self.stopped = True
        with suppress(OSError):
            self.interrupt()

    def connect(self) -> list[str]:
        """Add the tools from the agent's MCP servers. Returns a line about each server that could not be started."""
        extra, failed = {}, []
        for command in self.agent.mcp if self.tools and self.agent.folder else []:
            try:
                image = "" if command.startswith(OUTSIDE) else self.agent.sandbox
                extra |= servers.connect(servers.ToolServer, command.removeprefix(OUTSIDE), self, image).tools
            except Problem as error:
                failed.append(f"Could not start {command}: {error}")
        if len(extra) > FEW:
            self.hidden, about = {*extra}, f"Look up more tools before you use them. These exist: {', '.join(extra)}"
            wanted = {"type": "object", "properties": {"query": text("Words from the name of the tool or what it should do")}, "required": ["query"]}
            self.tools["find_tools"] = Tool(find_tools, "Looked for tools: {query}", wanted, about)
        self.tools |= extra
        return failed

    def describe(self) -> list[dict]:
        """The tools in the form that the model server wants, except those the model has to look up first."""
        return [{"type": "function", "function": {"name": name, "description": tool.description, "parameters": tool.parameters}}
                for name, tool in self.tools.items() if name not in self.hidden]

    def resolve(self, path: str) -> Path:
        """Turn the model's path into a real one. Refuse if it is outside the folder."""
        wanted = Path(path)
        # Checked before resolve, which could otherwise connect to a network address on Windows.
        require(not (wanted.drive or wanted.root or ".." in wanted.parts or "\0" in path), "Give a path inside the folder, for example src/main.py.")
        home, wanted = (self.state, wanted.relative_to(NOTES)) if wanted.parts[:1] == (NOTES,) else (self.folder, wanted)
        target = (home / wanted).resolve()  # follows links, which may point out of the folder
        require(target.is_relative_to(home), "The path is outside the folder.")
        return target

    def ask(self, rule: str, detail: str) -> None:
        """Continue only if the agent may do this. If its list does not say so, the user decides. The same question is not asked twice."""
        if not allowed(rule, self.agent.allow):
            require((rule, detail) not in self.refused, "The user has already said no to this.")
            began = monotonic()
            answer = self.confirm(rule, detail)
            self.waited += monotonic() - began
            self.log("approval", began, rule=rule, allowed=answer)
            self.refused += [] if answer else [(rule, detail)]
            require(answer, "The user said no. Do not try again, but ask what to do instead.")

    def execute(self, command: str) -> str:
        """Run a command that the user has already allowed. If it runs directly on the computer, the user has to allow that too."""
        if not self.agent.sandbox:
            self.ask(OUTSIDE + command, command)
        output, code = sandbox.run(command, self.folder, self.agent.sandbox, self)
        return f"{output}\n[{'Stopped, because it took too long or wrote too much' if code is None else f'Exit code {code}'}]"

    def write(self, path: str, change) -> str:
        """Change a text file. The encoding is kept, and the user sees the difference first."""
        from difflib import unified_diff  # takes time to load, so it waits until it is needed
        file = self.resolve(path)
        require(file.suffix.lower() not in KINDS, "Documents can only be read. Write a text file instead, for example with .md at the end.")
        existed = file.exists()
        before = load(file) if existed else b""
        old, encoding = decode(before)
        new, own = change(old), file.is_relative_to(self.state)
        require(new != old, "The file is already like that.")
        data, name = new.encode(encoding), file.relative_to(self.state if own else self.folder)
        if not own:
            require(".git" not in map(str.lower, name.parts), "Nothing in .git may be changed.")
            self.ask(f"write {name.as_posix()}", "\n".join([*unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2)][2:]))
            require(before == (load(file) if file.exists() else b""), "Someone else changed the file in the meantime. Read it again.")
            self.before.setdefault(file, (name.as_posix(), before if existed else None))
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        if not own:
            self.changed, self.written = True, self.written | {name.as_posix()}
        return "The file is saved." + ("" if own else servers.new_errors(self, name.as_posix(), old, new))

    def run(self, call: dict) -> tuple[str, str]:
        """Run a tool call. Returns the result for the model and a short line to show in the chat. A mistake becomes a result, not a crash."""
        name, given, began, self.waited = call["name"], {}, monotonic(), 0.0
        tool = self.tools.get(name)
        try:
            require(tool, f"There is no such tool. You have: {', '.join(self.tools)}.")
            given = read_arguments(tool, call["arguments"])
            result = tool.function(self, **given)
            result = result if name == "read_file" else self.shorten(result, name != "fetch_url")  # read_file splits the file itself
            step = tool.label.format(**{"path": "the folder"} | {key: "\n".join(f"☐ {item}" for item in value) if isinstance(value, list) else str(value)[:200]
                                                                for key, value in given.items() if value != "."})
        except Exception as error:
            reason = str(error) if isinstance(error, Problem) else f"{type(error).__name__}: {error}"
            result = f"Error: {reason}" + (f"\nThe arguments must follow {json.dumps(tool.parameters, ensure_ascii=False)}" if tool and not given else "")
            step = f"Could not use {name[:60]}: {reason[:300]}"
        call["arguments"] = json.dumps(given)  # broken JSON must not be included the next time the chat is sent
        latest = name, result, len(result) < 100 and given  # other calls may well give the same short result, such as "The file is saved."
        self.repeated = self.done[-7:].count(latest)
        self.done.append(latest)
        if self.repeated:
            result += "\n\n[This is the same result as before. Do something else, or reply with what you know.]"
        self.log("tool", began + self.waited, name=name, arguments=given, result=result)
        return result, step

    def shorten(self, result: str, both_ends: bool = True) -> str:
        """Save a long result to a file, so that the model can search it instead of getting everything at once."""
        if len(result) <= self.limit:
            return result
        name, part = f"result-{len([*self.state.glob('result-*')]) + 1}.txt", self.limit // 4
        self.note(name, result, "w")
        about = f"[The result has {len(result)} characters. All of it is in {NOTES}/{name}. Use search_files or read_file to see more.]"
        return f"{result[:part]}\n[...]\n{result[-part:]}\n{about}" if both_ends else f"{result[: part * 3]}\n[...]\n{about}"

    def check(self) -> str:
        """Run the agent's check if it has changed anything. Returns a line to show in the chat. The errors for the model are kept in failure."""
        if not self.changed or not self.agent.check:
            return ""
        self.changed, began = False, monotonic()
        try:
            result = self.shorten(self.execute(self.agent.check))
        except Problem as error:
            return f"The check could not run: {error}"
        self.log("check", began, command=self.agent.check, result=result)
        self.failure = "" if result.endswith("[Exit code 0]") else f"The check {self.agent.check} found errors. Fix them:\n{result}"
        return "The check found errors" if self.failure else "The check passed"

    def unfinished(self) -> str:
        """What is left to do when the model seems to think it is done. Empty if the agent can only read files, and not carry out a plan."""
        left = re.search(r"^- \[ \] (.*)", self.recall("plan.md"), re.MULTILINE)
        plan = left and f"The plan is not finished. Next step: {left[1]}\nDo it and tick it off with finish_step, or explain what is stopping you."
        return (self.failure or plan) if any(map(self.can, ("can_change", "can_browse", "can_lead"))) else ""

    def memory(self) -> str:
        """The plan and the notes, which the model sees again in every reply."""
        plan, notes = (self.recall(name) if self.tools else "" for name in ("plan.md", "notes.md"))
        return (f"\n\n[The plan]\n{plan}" if "- [ ] " in plan else "") + (f"\n\n[Your notes]\n{notes[-self.limit // 2 :]}" if notes else "")

    def note(self, name: str, content: str, mode: str = "a") -> str:
        self.state.mkdir(parents=True, exist_ok=True)
        with (self.state / name).open(mode, encoding="utf-8", errors="replace") as file:
            file.write(content)
        return content

    def recall(self, name: str) -> str:
        return (self.state / name).read_text(encoding="utf-8") if (self.state / name).exists() else ""

    def log(self, kind: str, began: float, **data) -> None:
        """Write a line in the chat's log, which is next to the chat."""
        about = {"time": strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind, "seconds": round(monotonic() - began, 3)}
        with self.state.with_name(f"{self.state.name}.jsonl").open("a", encoding="utf-8", errors="replace") as file:
            file.write(json.dumps(about | data, ensure_ascii=False) + "\n")
