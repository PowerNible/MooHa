"""JSON-RPC, which MCP servers, language servers and code editors all speak, with one message per line."""
import asyncio
import json
from itertools import count
from pathlib import Path

from mooha import Problem, __version__, require, sandbox

ABOUT = {"name": "MooHa", "version": __version__}  # how MooHa presents itself
START_SECONDS = 60
MAX_LINE = 10_000_000
running: dict[tuple, asyncio.Task] = {}  # the servers keep running between replies, because they take time to start

class NotSupported(Problem):
    """The other program asked for something that MooHa does not have."""

class Connection:
    options: dict = {}  # how the server is started, see sandbox.start
    seconds: int | None = sandbox.SECONDS  # how long an answer may take

    def __init__(self, process=None, container: str = "", gone: str = "The other program has stopped."):
        self.process, self.container, self.gone, self.ids, self.waiting = process, container, gone, count(1), {}
        self.listener = asyncio.create_task(self.listen())

    def send(self, **message) -> None:
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    async def messages(self):
        async for line in self.process.stdout:
            if line.lstrip().startswith(b"{"):  # anything else is output that the server should not write
                yield json.loads(line)

    async def ask(self, method: str, **params):
        require(not self.listener.done(), self.gone)
        id = next(self.ids)
        answer = self.waiting[id] = asyncio.get_running_loop().create_future()
        self.send(id=id, method=method, params=params)
        try:
            async with asyncio.timeout(self.seconds):
                return await answer
        except TimeoutError:
            raise Problem(f"{method} was not answered in time.")
        finally:
            self.waiting.pop(id, None)

    async def listen(self) -> None:
        tasks = set()  # a question may take long to answer, so it must not stop other messages
        try:
            async for message in self.messages():
                if "method" in message:
                    tasks.add(task := asyncio.create_task(self.receive(message.get("id"), message["method"], message.get("params") or {})))
                    task.add_done_callback(tasks.discard)
                elif (answer := self.waiting.get(message.get("id"))) and not answer.done():
                    error = message.get("error")
                    answer.set_exception(Problem(error.get("message", "Unknown error"))) if error else answer.set_result(message.get("result"))
        finally:
            for answer in self.waiting.values():
                answer.done() or answer.set_exception(Problem(self.gone))
            if self.process:
                await sandbox.stop(self.process, self.container)

    async def receive(self, id, method: str, params: dict) -> None:
        try:
            answer = {"result": await self.respond(method, params)}
        except Exception as error:
            answer = {"error": {"code": -32601 if isinstance(error, NotSupported) else -32603, "message": str(error) or type(error).__name__}}
        if id is not None:
            self.send(id=id, **answer)

    async def respond(self, method: str, params: dict):
        """Answer a question from the other program."""
        raise NotSupported(method)

    async def begin(self, folder: Path) -> None:
        """What has to be said before the first question."""

async def start(kind: type[Connection], command: str, folder: Path, image: str) -> Connection:
    process, container = await sandbox.start(command, folder, image, stdin=asyncio.subprocess.PIPE, limit=MAX_LINE, **kind.options)
    place = f"in the sandbox {image}" if image else "on the computer"
    server = kind(process, container, f"{command.split()[0]} has stopped. Check that it is installed {place}.")
    try:
        await server.begin(folder)
    except BaseException:
        server.listener.cancel()
        await asyncio.wait([server.listener])
        raise
    return server

async def connect(kind: type[Connection], command: str, folder: Path, image: str) -> Connection:
    task = running.get(key := (kind, command, folder, image))
    if not task or task.done() and (task.exception() or task.result().listener.done()):
        task = running[key] = asyncio.create_task(start(*key))
    try:
        async with asyncio.timeout(START_SECONDS):
            return await asyncio.shield(task)  # the server may finish starting even if nobody waits any longer
    except TimeoutError:
        raise Problem(f"{command.split()[0]} is still starting. Try again in a moment.")
