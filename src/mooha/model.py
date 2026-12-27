"""The model server. Any server with OpenAI's interface will do, but only on this computer or the local network."""
import ast
import asyncio
import json
import os
import re
from functools import cache
from ipaddress import ip_address
from urllib.parse import urlsplit

from mooha import Problem, require

OLLAMA = "http://localhost:11434/v1"
CLOUD = re.compile(r"[-:]cloud$")  # Ollama passes everything on to the internet when the name of the model ends like this

class BrokenCall(Problem):
    """The model wrote a tool call that cannot be understood."""

@cache
def client(server: str):
    import httpx  # takes time to load, so it waits until it is needed
    key = os.environ.get("MOOHA_API_KEY")
    # trust_env=False makes sure that nothing goes through a proxy somewhere else.
    return httpx.AsyncClient(base_url=server, timeout=httpx.Timeout(600, connect=10), trust_env=False,
                             headers={"Authorization": f"Bearer {key}"} if key else None)  # fmt: skip

async def require_local(server: str) -> None:
    """Refuse addresses on the internet, so that nothing said in the chats can end up in the cloud."""
    try:
        found = await asyncio.get_running_loop().getaddrinfo(urlsplit(server).hostname or "", None)
    except (OSError, ValueError):
        raise Problem(f"Cannot find the model server {server}. Check the address.")
    require(not any(ip_address(address[4][0]).is_global for address in found),
            f"{server} is on the internet. MooHa only uses models on this computer or the local network.")  # fmt: skip

def explain(reason: str, model: str) -> Problem:
    """Turn the server's error message into something that can be acted on."""
    if "support tools" in reason:
        return Problem(f"{model} cannot use tools. Choose another model, or remove the agent's folder.")
    return (BrokenCall if re.search(r"pars\w* tool call", reason) else Problem)(f"Error from the model server: {reason[:500]}")

async def ask_server(server: str, method: str, path: str, model: str = "", **options):
    """Yield the model server's response line by line, grouped by how it arrived over the network."""
    import httpx
    await require_local(server)
    rest = b""
    try:
        async with client(server).stream(method, path, **options) as response:
            require(response.status_code != 404, f"The model does not exist. Run: ollama pull {model}" if model else f"Found nothing at {server}{path}.")
            if response.is_error:
                raise explain((await response.aread()).decode(errors="replace") or f"status {response.status_code}", model)
            async for data in response.aiter_bytes():
                *lines, rest = (rest + data).split(b"\n")
                yield lines
            yield [rest]
    except httpx.ConnectError:
        raise Problem(f"Cannot reach the model server at {server}. Is it running?")
    except httpx.TimeoutException:
        raise Problem("The model did not answer in time.")
    except httpx.HTTPError as error:
        raise explain(str(error), model)

async def list_models(server: str = OLLAMA) -> list[str]:
    lines = [line async for group in ask_server(server, "GET", "/models", timeout=5) for line in group]
    return sorted(model["id"] for model in json.loads(b"\n".join(lines))["data"] or [] if not CLOUD.search(model["id"]))

async def stream(agent, messages: list[dict], tools: list[dict]):
    """Yield the model's answer bit by bit as text, then the number of tokens if the server counts them, and finally a list of the tool calls."""
    require(not CLOUD.search(agent.model), f"{agent.model} runs in the cloud. Choose a model that is on this computer.")
    body = {"model": agent.model, "messages": messages, "temperature": agent.temperature, "stream": True, "stream_options": {"include_usage": True}}
    body |= ({"tools": tools} if tools else {}) | ({} if agent.thinking else {"reasoning_effort": "none"})
    calls, usage = [], None
    async for lines in ask_server(agent.server, "POST", "/chat/completions", agent.model, json=body):
        text = ""
        for line in lines:
            if not line.startswith(b"data:") or line.strip().endswith(b"[DONE]"):
                continue
            chunk = json.loads(line[5:])
            # An error can arrive even after the answer has started.
            if error := chunk.get("error"):
                raise explain(str(error.get("message", error) if isinstance(error, dict) else error), agent.model)
            usage = chunk.get("usage") or usage
            for choice in chunk.get("choices") or []:
                text += choice["delta"].get("content") or ""
                for part in choice["delta"].get("tool_calls") or []:
                    # A call can arrive whole or in parts. A new id means a new call.
                    if not calls or part.get("id") not in (None, "", calls[-1]["id"]):
                        calls.append(new_call(part.get("id") or "call"))
                    for key in ("name", "arguments"):
                        calls[-1]["function"][key] += (part.get("function") or {}).get(key) or ""
        if text:
            yield text
    if usage:
        yield usage
    yield calls

def new_call(id: str, name: str = "", arguments: str = "") -> dict:
    return {"id": id, "type": "function", "function": {"name": name, "arguments": arguments}}

def parse(text: str):
    """Parse JSON. Small models sometimes forget to write line breaks as \\n, or write as in Python."""
    try:
        return json.loads(text, strict=False)
    except ValueError as error:
        try:
            return ast.literal_eval(text.strip())
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            raise BrokenCall(f"The tool call is not valid JSON: {error}")

def calls_in_text(text: str, names) -> list[dict]:
    """Tool calls that the model wrote in the answer itself instead of in the right way."""
    marked = re.findall(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", text, re.DOTALL)
    try:
        found = [parse(item) for item in marked or [text]]
    except BrokenCall:
        if marked:
            raise
        return []  # it was an ordinary answer
    found = [call for call in found if isinstance(call, dict) and call.get("name") in names]
    return [new_call(f"call-{n}", call["name"], json.dumps(call.get("arguments", call.get("parameters")))) for n, call in enumerate(found)]
