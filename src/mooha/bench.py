"""Arbetsbänken som verktygen delar under ett svar. Här avgörs vad som är tillåtet, vad som sparas och vad som loggas."""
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

from mooha import Problem, mcp, require, sandbox
from mooha.model import parse
from mooha.tools import TOOLS, Tool, decode, load, text

NOTES = ".mooha"  # sökvägar som börjar så leder till samtalets egen mapp i stället för agentens
FEW = 5  # så många verktyg från MCP-servrar får alltid följa med. Är de fler får modellen leta upp dem.

def allowed(rule: str, allow: list[str]) -> bool:
    """Om något i listan tillåter regeln. En * betyder vad som helst, men tillåter inte flera kommandon på en gång."""
    kind = rule.partition(" ")[0]
    combined = kind == "kör" and re.search(r"[;&|<>`$()%\n\r]", rule)
    return any(pattern in (rule, f"{kind} *") or not combined and fnmatchcase(rule, pattern) for pattern in allow)

def read_arguments(tool: Tool, written: str) -> dict:
    """Modellens argument, rättade efter vad verktyget vill ha."""
    given = parse(written or "{}")
    if isinstance(given, str):  # ibland kommer JSON inuti JSON
        given = parse(given)
    require(isinstance(given, dict), "Argumenten ska vara ett JSON-objekt.")
    given = {name: value for name, value in given.items() if value is not None}
    missing = [name for name in tool.parameters.get("required", []) if name not in given]
    require(not missing, f"Det saknas argument: {', '.join(missing)}.")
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
    require(best, "Inget verktyg passar. Prova ett annat ord, eller ett av namnen i beskrivningen.")
    bench.hidden -= set(best)
    return f"Nu kan du använda: {', '.join(best)}"

class Bench:
    def __init__(self, agent, state: Path, confirm: Callable[[str, str], Awaitable[bool]]):
        self.agent, self.state, self.confirm = agent, state.resolve(), confirm
        self.folder = Path(agent.folder).resolve()
        self.limit = min(agent.context * 3 // 4, 30_000)  # tecken i ett svar från ett verktyg, så högst en fjärdedel av kontexten
        self.tools = {name: TOOLS[name] for name in agent.tools if agent.folder and name in TOOLS}
        self.hidden: set[str] = set()
        self.changed, self.failure, self.waited = False, "", 0.0

    async def connect(self) -> list[str]:
        """Lägg till verktygen från agentens MCP-servrar. Ger en rad om varje server som inte gick att starta."""
        if not self.tools or not self.agent.mcp:
            return []
        servers = await asyncio.gather(*(mcp.connect(command, self.folder) for command in self.agent.mcp), return_exceptions=True)
        extra = {name: tool for server in servers if isinstance(server, mcp.Server) for name, tool in server.tools_for_agent()}
        if len(extra) > FEW:
            self.hidden = set(extra)
            about = f"Leta upp fler verktyg innan du använder dem. Det finns: {', '.join(extra)}"
            query = text("Ord ur verktygets namn eller vad det ska göra, på engelska")
            wanted = {"type": "object", "properties": {"query": query}, "required": ["query"]}
            self.tools["find_tools"] = Tool(find_tools, "Letade efter verktyg: {query}", wanted, about)
        self.tools |= extra
        failed = [(command, server) for command, server in zip(self.agent.mcp, servers) if isinstance(server, BaseException)]
        return [f"Kunde inte starta {command}: {error}" for command, error in failed]

    def describe(self) -> list[dict]:
        """Verktygen i den form som modellservern vill ha, utom de som modellen först måste leta upp."""
        shown = ((name, tool) for name, tool in self.tools.items() if name not in self.hidden)
        return [{"type": "function", "function": {"name": name, "description": tool.description, "parameters": tool.parameters}}
                for name, tool in shown]  # fmt: skip

    def resolve(self, path: str) -> Path:
        """Gör om modellens sökväg till en riktig. Vägra om den ligger utanför mappen."""
        wanted = Path(path)
        # Kontrolleras före resolve, som annars kan ansluta till en nätverksadress i Windows.
        require(not (wanted.drive or wanted.root or ".." in wanted.parts), "Ange en sökväg inom mappen, till exempel src/main.py.")
        own = wanted.parts[:1] == (NOTES,)
        home = self.state if own else self.folder
        target = (home / (wanted.relative_to(NOTES) if own else wanted)).resolve()  # följer länkar, som kan peka ut ur mappen
        require(target.is_relative_to(home), "Sökvägen ligger utanför mappen.")
        return target

    async def ask(self, rule: str, detail: str) -> None:
        """Fortsätt bara om agenten får göra detta. Står det inte i dess lista får användaren avgöra."""
        if allowed(rule, self.agent.allow):
            return
        began = monotonic()
        answer = await self.confirm(rule, detail)
        self.waited += monotonic() - began
        self.log("approval", began, rule=rule, allowed=answer)
        require(answer, "Användaren sa nej. Försök inte igen, utan fråga vad du ska göra i stället.")

    async def write(self, path: str, change: Callable[[str], str]) -> str:
        """Ändra en textfil. Teckenkodningen behålls, och användaren får se skillnaden först."""
        file = self.resolve(path)
        before = load(file) if file.exists() else b""
        old, encoding = decode(before)
        new = change(old)
        require(new != old, "Filen är redan så.")
        data = new.encode(encoding)
        if not file.is_relative_to(self.state):
            name = file.relative_to(self.folder)
            require(".git" not in map(str.lower, name.parts), "Det som ligger i .git får inte ändras.")
            lines = await asyncio.to_thread(lambda: list(unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2))[2:])
            await self.ask(f"skriv {name.as_posix()}", "\n".join(lines))
            require(before == (load(file) if file.exists() else b""), "Filen ändrades av någon annan under tiden. Läs den igen.")
            self.changed = True
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return "Filen är sparad."

    async def run(self, call: dict) -> tuple[str, str]:
        """Kör ett verktygsanrop. Ger svaret till modellen och en kort rad att visa i samtalet. Ett misstag blir ett svar, inte ett avbrott."""
        name, began, given, self.waited = call["name"], monotonic(), {}, 0.0
        tool = self.tools.get(name)
        try:
            require(tool, f"Verktyget finns inte. Du har: {', '.join(self.tools)}.")
            given = read_arguments(tool, call["arguments"])
            result = await (tool.function(self, **given) if iscoroutinefunction(tool.function) else asyncio.to_thread(tool.function, self, **given))
            result = result if name == "read_file" else self.shorten(result)  # read_file delar upp filen själv
            step = self.label(tool, given)
        except Exception as error:
            reason = str(error) if isinstance(error, Problem) else f"{type(error).__name__}: {error}"
            result = f"Fel: {reason}" + (f"\nArgumenten ska följa {json.dumps(tool.parameters, ensure_ascii=False)}" if tool and not given else "")
            step = f"Det gick inte att använda {name[:60]}: {reason[:300]}"
        call["arguments"] = json.dumps(given)  # trasig JSON får inte följa med nästa gång samtalet skickas
        self.log("tool", began + self.waited, name=name, arguments=given, result=result)
        return result, step

    def label(self, tool: Tool, given: dict) -> str:
        shown = {"path": "mappen"} | {name: "\n".join(f"☐ {item}" for item in value) if isinstance(value, list) else str(value)[:200]
                                      for name, value in given.items() if value != "."}  # fmt: skip
        return tool.label.format(**shown)

    def shorten(self, result: str) -> str:
        """Spara ett långt svar i en fil, så att modellen kan söka i det i stället för att få allt på en gång."""
        if len(result) <= self.limit:
            return result
        name, part = f"svar-{len(list(self.state.glob('svar-*'))) + 1}.txt", self.limit // 4
        self.note(name, result, "w")
        about = f"[Svaret har {len(result)} tecken. Allt finns i {NOTES}/{name}. Använd search_files eller read_file för att se mer.]"
        return f"{result[:part]}\n[...]\n{result[-part:]}\n{about}"

    async def check(self) -> str:
        """Kör agentens kontroll om den har ändrat något. Ger en rad att visa i samtalet. Modellen får felen, som sparas i failure."""
        if not self.changed or not self.agent.check:
            return ""
        self.changed, began = False, monotonic()
        try:
            output, code = await sandbox.run(self.agent.check, self.folder, self.agent.sandbox)
        except Problem as error:
            return f"Kontrollen gick inte att köra: {error}"
        self.failure = f"Kontrollen {self.agent.check} hittade fel. Rätta dem:\n{self.shorten(output)}" if code != 0 else ""
        self.log("check", began, command=self.agent.check, code=code, result=output)
        return "Kontrollen hittade fel" if self.failure else "Kontrollen gick bra"

    def unfinished(self) -> str:
        """Det som är kvar att göra när modellen verkar tro att den är klar. Tomt om agenten ändå inte kan ändra något."""
        left = re.findall(r"^- \[ \] (.*)", self.recall("plan.md"), re.MULTILINE)
        plan = f"Planen är inte klar. Nästa steg: {left[0]}\nGör det och bocka av det med finish_step, eller förklara vad som hindrar dig." if left else ""
        return (self.failure or plan) if any(tool.changes for tool in self.tools.values()) else ""

    def memory(self) -> str:
        """Planen och anteckningarna, som modellen får se på nytt i varje svar."""
        plan, notes = (self.recall(name) if self.tools else "" for name in ("plan.md", "anteckningar.md"))
        parts = {"Planen": plan if "- [ ] " in plan else "", "Dina anteckningar": notes[-self.limit // 2 :]}
        return "".join(f"\n\n[{title}]\n{content}" for title, content in parts.items() if content)

    def note(self, name: str, content: str, mode: str = "a") -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        with (self.state / name).open(mode, encoding="utf-8", errors="replace") as file:
            file.write(content)

    def recall(self, name: str) -> str:
        file = self.state / name
        return file.read_text(encoding="utf-8") if file.exists() else ""

    def log(self, kind: str, began: float, **data) -> None:
        """Skriv en rad i samtalets logg, som ligger bredvid samtalet."""
        about = {"time": datetime.now().isoformat(timespec="seconds"), "kind": kind, "seconds": round(monotonic() - began, 3)}
        self.state.parent.mkdir(parents=True, exist_ok=True)
        with (self.state.parent / f"{self.state.name}.jsonl").open("a", encoding="utf-8", errors="replace") as file:
            file.write(json.dumps(about | data, ensure_ascii=False) + "\n")
