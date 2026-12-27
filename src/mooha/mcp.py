"""Client for the Model Context Protocol. A server is a program that receives and answers with JSON, one message per line."""
import asyncio
import json
import os
import re
import shlex
import shutil
import subprocess
from contextlib import suppress
from functools import partial
from itertools import count
from pathlib import Path

from mooha import Problem, require
from mooha.sandbox import APART, SECONDS
from mooha.tools import Tool

MAX_LINE = 10_000_000
START_SECONDS = 60
running: dict[tuple[str, Path], asyncio.Task] = {}  # the servers keep running between replies, because they take time to start

class Server:
    def __init__(self, process):
        self.process, self.ids, self.waiting, self.tools = process, count(1), {}, []
        self.listener = asyncio.create_task(self.listen())

    def send(self, **message) -> None:
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    async def ask(self, method: str, **params) -> dict:
        require(not self.listener.done(), "The MCP server has stopped.")
        id = next(self.ids)
        answer = self.waiting[id] = asyncio.get_running_loop().create_future()
        self.send(id=id, method=method, params=params)
        try:
            async with asyncio.timeout(SECONDS):
                return await answer
        except TimeoutError:
            raise Problem("The MCP server did not answer in time.")
        finally:
            self.waiting.pop(id, None)

    async def listen(self) -> None:
        try:
            async for line in self.process.stdout:
                if line.lstrip().startswith(b"{"):  # anything else is output that the server should not write
                    self.receive(json.loads(line))
        finally:
            for answer in self.waiting.values():
                answer.done() or answer.set_exception(Problem("The MCP server stopped."))
            with suppress(ProcessLookupError):
                self.process.kill()

    def receive(self, message: dict) -> None:
        if "method" in message:
            if "id" in message:  # the server asks something. MooHa can only answer that it is alive.
                known = message["method"] == "ping"
                self.send(id=message["id"], **({"result": {}} if known else {"error": {"code": -32601, "message": "Not supported"}}))
        elif (answer := self.waiting.get(message.get("id"))) and not answer.done():
            if "error" in message:
                answer.set_exception(Problem(message["error"].get("message", "Unknown error")))
            else:
                answer.set_result(message["result"])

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

async def start(command: str, folder: Path) -> Server:
    program, *args = [word.strip('"') for word in shlex.split(command, posix=os.name != "nt")]
    path = shutil.which(program)  # also finds npx.cmd on Windows
    require(path, f"The program {program} does not exist.")
    process = await asyncio.create_subprocess_exec(path, *args, cwd=folder, limit=MAX_LINE, stdin=subprocess.PIPE,
                                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **APART)  # fmt: skip
    server = Server(process)
    try:
        about = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "MooHa", "version": "0.2.0"}}
        server.name = (await server.ask("initialize", **about))["serverInfo"]["name"]
        server.send(method="notifications/initialized")
        cursor = {}
        while cursor is not None:
            page = await server.ask("tools/list", **cursor)
            server.tools += page["tools"]
            cursor = {"cursor": page["nextCursor"]} if page.get("nextCursor") else None
    except BaseException:
        server.listener.cancel()
        raise
    return server

async def connect(command: str, folder: Path) -> Server:
    task = running.get((command, folder))
    if not task or task.done() and (task.exception() or task.result().listener.done()):
        task = running[command, folder] = asyncio.create_task(start(command, folder))
    try:
        async with asyncio.timeout(START_SECONDS):
            return await asyncio.shield(task)  # the server may finish starting even if nobody waits any longer
    except TimeoutError:
        raise Problem("The server is still starting. Try again in a moment.")
