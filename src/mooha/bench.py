"""The workbench that the tools share during a reply. It decides what is allowed, what is saved and what is logged."""
import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from difflib import unified_diff
from fnmatch import fnmatchcase
from inspect import iscoroutinefunction
from pathlib import Path
from time import monotonic

from mooha import Problem, lsp, mcp, require, rpc, sandbox
from mooha.documents import KINDS
from mooha.model import parse
from mooha.tools import TOOLS, Tool, decode, load, text

NOTES = ".mooha"  # paths that start like this lead to the chat's own folder instead of the agent's
OUTSIDE = "unsandboxed "  # starts everything that runs directly on the computer although it comes from an agent or an MCP server
FEW = 5  # this many tools from MCP servers are always sent. If there are more, the model has to look them up.

def allowed(rule: str, allow: list[str]) -> bool:
    """Whether anything in the list allows the rule. A * means anything, but does not allow several commands at once."""
    kind = rule.partition(" ")[0]
    combined = kind in ("run", "unsandboxed") and re.search(r"[;&|<>`$()%\n\r]", rule)
    return any(pattern in (rule, f"{kind} *") or not combined and fnmatchcase(rule, pattern) for pattern in allow)

def read_arguments(tool: Tool, written: str) -> dict:
    """The model's arguments, corrected to what the tool expects."""
    given = parse(written or "{}")
    if isinstance(given, str):  # sometimes there is JSON inside the JSON
        given = parse(given)
    require(isinstance(given, dict), "The arguments must be a JSON object.")
    given = {name: value for name, value in given.items() if value is not None}
    missing = [name for name in tool.parameters.get("required", []) if name not in given]
    require(not missing, f"Missing arguments: {', '.join(missing)}.")
    kinds = {name: about.get("type") for name, about in tool.parameters.get("properties", {}).items()}
    for name, value in given.items():
        if kinds.get(name) == "string" and not isinstance(value, str):
            given[name] = json.dumps(value, ensure_ascii=False)
        elif kinds.get(name) == "integer":
            given[name] = int(value)
    return given

def find_tools(bench, query: str) -> str:
    words = query.lower().split()
    points = {name: sum(word in f"{name} {bench.tools[name].description}".lower() for word in words) for name in bench.tools if name in bench.hidden}
    best = sorted(filter(points.get, points), key=points.get, reverse=True)[:FEW]
    require(best, "No tool matches. Try another word, or one of the names in the description.")
    bench.hidden -= set(best)
    return f"You can now use: {', '.join(best)}"

class Bench:
    def __init__(self, agent, state: Path, confirm: Callable[[str, str], Awaitable[bool]]):
        self.agent, self.state, self.confirm = agent, state.resolve(), confirm
        self.folder = Path(agent.folder).resolve()
        self.limit = min(agent.context * 3 // 4, 30_000)  # characters in one tool result, so at most a quarter of the context
        self.tools = {name: TOOLS[name] for name in agent.tools if agent.folder and name in TOOLS}
        self.hidden: set[str] = set()
        self.changed, self.failure, self.waited, self.refused = False, "", 0.0, set()

    async def connect(self) -> list[str]:
        """Add the tools from the agent's MCP servers. Returns a line about each server that could not be started."""
        if not self.tools or not self.agent.mcp:
            return []
        extra, failed = {}, []
        for command in self.agent.mcp:
            try:
                image = "" if command.startswith(OUTSIDE) else await self.place()
                extra |= (await rpc.connect(mcp.Server, command.removeprefix(OUTSIDE), self.folder, image)).tools_for_agent()
            except Problem as error:
                failed.append(f"Could not start {command}: {error}")
        if len(extra) > FEW:
            self.hidden = set(extra)
            about = f"Look up more tools before you use them. These exist: {', '.join(extra)}"
            query = text("Words from the name of the tool or what it should do")
            wanted = {"type": "object", "properties": {"query": query}, "required": ["query"]}
            self.tools["find_tools"] = Tool(find_tools, "Looked for tools: {query}", wanted, about)
        self.tools |= extra
        return failed

    def describe(self) -> list[dict]:
        """The tools in the form that the model server wants, except those the model has to look up first."""
        shown = ((name, tool) for name, tool in self.tools.items() if name not in self.hidden)
        return [{"type": "function", "function": {"name": name, "description": tool.description, "parameters": tool.parameters}}
                for name, tool in shown]  # fmt: skip

    def resolve(self, path: str) -> Path:
        """Turn the model's path into a real one. Refuse if it is outside the folder."""
        wanted = Path(path)
        # Checked before resolve, which could otherwise connect to a network address on Windows.
        require(not (wanted.drive or wanted.root or ".." in wanted.parts or "\0" in path), "Give a path inside the folder, for example src/main.py.")
        own = wanted.parts[:1] == (NOTES,)
        home = self.state if own else self.folder
        target = (home / (wanted.relative_to(NOTES) if own else wanted)).resolve()  # follows links, which may point out of the folder
        require(target.is_relative_to(home), "The path is outside the folder.")
        return target

    async def ask(self, rule: str, detail: str) -> None:
        """Continue only if the agent may do this. If its list does not say so, the user decides. The same question is not asked twice."""
        if allowed(rule, self.agent.allow):
            return
        require((rule, detail) not in self.refused, "The user has already said no to this.")
        began = monotonic()
        answer = await self.confirm(rule, detail)
        self.waited += monotonic() - began
        self.log("approval", began, rule=rule, allowed=answer)
        self.refused |= set() if answer else {(rule, detail)}
        require(answer, "The user said no. Do not try again, but ask what to do instead.")

    async def place(self, command: str = "") -> str:
        """The image that a command runs in. Without one it runs directly on the computer, and then the user has to allow it."""
        if self.agent.sandbox:
            await sandbox.prepare(self.agent.sandbox, self.ask)
        elif command:
            await self.ask(OUTSIDE + command, command)
        return self.agent.sandbox

    async def write(self, path: str, change: Callable[[str], str]) -> str:
        """Change a text file. The encoding is kept, and the user sees the difference first."""
        file = self.resolve(path)
        require(file.suffix.lower() not in KINDS, "Documents can only be read. Write a text file instead, for example with .md at the end.")
        before = load(file) if file.exists() else b""
        old, encoding = decode(before)
        new = change(old)
        require(new != old, "The file is already like that.")
        data = new.encode(encoding)
        if not file.is_relative_to(self.state):
            name = file.relative_to(self.folder)
            require(".git" not in map(str.lower, name.parts), "Nothing in .git may be changed.")
            lines = await asyncio.to_thread(lambda: list(unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2))[2:])
            await self.ask(f"write {name.as_posix()}", "\n".join(lines))
            require(before == (load(file) if file.exists() else b""), "Someone else changed the file in the meantime. Read it again.")
            self.changed = True
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return "The file is saved." + ("" if file.is_relative_to(self.state) else await lsp.new_errors(self, name.as_posix(), old, new))

    async def run(self, call: dict) -> tuple[str, str]:
        """Run a tool call. Returns the result for the model and a short line to show in the chat. A mistake becomes a result, not a crash."""
        name, began, given, self.waited = call["name"], monotonic(), {}, 0.0
        tool = self.tools.get(name)
        try:
            require(tool, f"There is no such tool. You have: {', '.join(self.tools)}.")
            given = read_arguments(tool, call["arguments"])
            result = await (tool.function(self, **given) if iscoroutinefunction(tool.function) else asyncio.to_thread(tool.function, self, **given))
            result = result if name == "read_file" else self.shorten(result)  # read_file splits the file itself
            step = self.label(tool, given)
        except Exception as error:
            reason = str(error) if isinstance(error, Problem) else f"{type(error).__name__}: {error}"
            result = f"Error: {reason}" + (f"\nThe arguments must follow {json.dumps(tool.parameters, ensure_ascii=False)}" if tool and not given else "")
            step = f"Could not use {name[:60]}: {reason[:300]}"
        call["arguments"] = json.dumps(given)  # broken JSON must not be included the next time the chat is sent
        self.log("tool", began + self.waited, name=name, arguments=given, result=result)
        return result, step

    def label(self, tool: Tool, given: dict) -> str:
        shown = {"path": "the folder"} | {name: "\n".join(f"☐ {item}" for item in value) if isinstance(value, list) else str(value)[:200]
                                      for name, value in given.items() if value != "."}  # fmt: skip
        return tool.label.format(**shown)

    def shorten(self, result: str) -> str:
        """Save a long result to a file, so that the model can search it instead of getting everything at once."""
        if len(result) <= self.limit:
            return result
        name, part = f"result-{len(list(self.state.glob('result-*'))) + 1}.txt", self.limit // 4
        self.note(name, result, "w")
        about = f"[The result has {len(result)} characters. All of it is in {NOTES}/{name}. Use search_files or read_file to see more.]"
        return f"{result[:part]}\n[...]\n{result[-part:]}\n{about}"

    async def check(self) -> str:
        """Run the agent's check if it has changed anything. Returns a line to show in the chat. The errors for the model are kept in failure."""
        if not self.changed or not self.agent.check:
            return ""
        self.changed, began = False, monotonic()
        try:
            output, code = await sandbox.run(self.agent.check, self.folder, await self.place(self.agent.check))
        except Problem as error:
            return f"The check could not run: {error}"
        self.failure = f"The check {self.agent.check} found errors. Fix them:\n{self.shorten(output)}" if code != 0 else ""
        self.log("check", began, command=self.agent.check, code=code, result=output)
        return "The check found errors" if self.failure else "The check passed"

    def unfinished(self) -> str:
        """What is left to do when the model seems to think it is done. Empty if the agent cannot change anything anyway."""
        left = re.findall(r"^- \[ \] (.*)", self.recall("plan.md"), re.MULTILINE)
        plan = f"The plan is not finished. Next step: {left[0]}\nDo it and tick it off with finish_step, or explain what is stopping you." if left else ""
        return (self.failure or plan) if any(tool.changes for tool in self.tools.values()) else ""

    def memory(self) -> str:
        """The plan and the notes, which the model sees again in every reply."""
        plan, notes = (self.recall(name) if self.tools else "" for name in ("plan.md", "notes.md"))
        parts = {"The plan": plan if "- [ ] " in plan else "", "Your notes": notes[-self.limit // 2 :]}
        return "".join(f"\n\n[{title}]\n{content}" for title, content in parts.items() if content)

    def note(self, name: str, content: str, mode: str = "a") -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        with (self.state / name).open(mode, encoding="utf-8", errors="replace") as file:
            file.write(content)

    def recall(self, name: str) -> str:
        file = self.state / name
        return file.read_text(encoding="utf-8") if file.exists() else ""

    def log(self, kind: str, began: float, **data) -> None:
        """Write a line in the chat's log, which is next to the chat."""
        about = {"time": datetime.now().isoformat(timespec="seconds"), "kind": kind, "seconds": round(monotonic() - began, 3)}
        self.state.parent.mkdir(parents=True, exist_ok=True)
        with (self.state.parent / f"{self.state.name}.jsonl").open("a", encoding="utf-8", errors="replace") as file:
            file.write(json.dumps(about | data, ensure_ascii=False) + "\n")
