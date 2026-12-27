"""Client for the Model Context Protocol, with which other programs offer tools."""
import json
import re
from functools import partial
from pathlib import Path

from mooha import require
from mooha.rpc import ABOUT, Connection
from mooha.tools import Tool

class Server(Connection):
    options = {"network": True}  # npx and uvx download the server, and many servers are there to reach something on the internet

    async def respond(self, method: str, params: dict) -> dict:
        return {} if method == "ping" else await super().respond(method, params)

    async def begin(self, folder: Path) -> None:
        about = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": ABOUT}
        self.name, self.tools, cursor = (await self.ask("initialize", **about))["serverInfo"]["name"], [], {}
        self.send(method="notifications/initialized")
        while cursor is not None:
            page = await self.ask("tools/list", **cursor)
            self.tools += page["tools"]
            cursor = {"cursor": page["nextCursor"]} if page.get("nextCursor") else None

    async def call(self, name: str, given: dict) -> str:
        result = await self.ask("tools/call", name=name, arguments=given)
        texts = [part.get("text") or part.get("resource", {}).get("text") or f"[{part['type']}]" for part in result["content"]]
        require(not result.get("isError"), "\n".join(texts))
        return "\n".join(texts)

    def tools_for_agent(self):
        """The server's tools with names that start with the name of the server, so that two servers can have tools with the same name."""
        for spec in self.tools:
            name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{self.name}__{spec['name']}")[:64]
            use = partial(self.use, name, spec["name"])
            yield name, Tool(use, f"Used {name}", spec["inputSchema"], spec.get("description") or "", True)

    async def use(self, name: str, original: str, bench, /, **given) -> str:  # / because the arguments may have the same names
        await bench.ask(f"use {name}", json.dumps(given, ensure_ascii=False, indent=2))
        return await self.call(original, given)
