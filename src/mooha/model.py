"""Modellservern. Vilken som helst med OpenAI:s gränssnitt duger, men bara på den egna datorn eller det egna nätverket."""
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
CLOUD = re.compile(r"[-:]cloud$")  # Ollama skickar vidare till internet när modellens namn slutar så

class BrokenCall(Problem):
    """Modellen skrev ett verktygsanrop som inte går att tolka."""

@cache
def client(server: str):
    import httpx  # tar tid att ladda, så det väntar tills det behövs
    key = os.environ.get("MOOHA_API_KEY")
    # trust_env=False gör att inget kan ta vägen genom en proxy någon annanstans.
    return httpx.AsyncClient(base_url=server, timeout=httpx.Timeout(600, connect=10), trust_env=False,
                             headers={"Authorization": f"Bearer {key}"} if key else None)  # fmt: skip

async def require_local(server: str) -> None:
    """Vägra adresser ute på internet, så att inget som sägs i samtalen kan hamna i molnet."""
    try:
        found = await asyncio.get_running_loop().getaddrinfo(urlsplit(server).hostname or "", None)
    except (OSError, ValueError):
        raise Problem(f"Hittar inte modellservern {server}. Kontrollera adressen.")
    require(not any(ip_address(address[4][0]).is_global for address in found),
            f"{server} ligger på internet. MooHa använder bara modeller på den egna datorn eller det egna nätverket.")  # fmt: skip

def explain(reason: str, model: str) -> Problem:
    """Gör om serverns felmeddelande till något som går att åtgärda."""
    if "support tools" in reason:
        return Problem(f"{model} kan inte använda verktyg. Välj en annan modell, eller ta bort agentens mapp.")
    return (BrokenCall if re.search(r"pars\w* tool call", reason) else Problem)(f"Fel från modellservern: {reason[:500]}")

async def ask_server(server: str, method: str, path: str, model: str = "", **options):
    """Ge modellserverns svar rad för rad, grupperat efter hur det kom över nätet."""
    import httpx
    await require_local(server)
    rest = b""
    try:
        async with client(server).stream(method, path, **options) as response:
            require(response.status_code != 404, f"Modellen finns inte. Kör: ollama pull {model}" if model else f"Hittar inget på {server}{path}.")
            if response.is_error:
                raise explain((await response.aread()).decode(errors="replace") or f"kod {response.status_code}", model)
            async for data in response.aiter_bytes():
                *lines, rest = (rest + data).split(b"\n")
                yield lines
            yield [rest]
    except httpx.ConnectError:
        raise Problem(f"Når inte modellservern på {server}. Är den igång?")
    except httpx.TimeoutException:
        raise Problem("Modellen svarade inte i tid.")
    except httpx.HTTPError as error:
        raise explain(str(error), model)

async def list_models(server: str = OLLAMA) -> list[str]:
    lines = [line async for group in ask_server(server, "GET", "/models", timeout=5) for line in group]
    return sorted(model["id"] for model in json.loads(b"\n".join(lines))["data"] or [] if not CLOUD.search(model["id"]))

async def stream(agent, messages: list[dict], tools: list[dict]):
    """Ge modellens svar bit för bit som text, sedan antalet tokens om servern räknar dem, och sist en lista med verktygsanropen."""
    require(not CLOUD.search(agent.model), f"{agent.model} körs i molnet. Välj en modell som finns på datorn.")
    body = {"model": agent.model, "messages": messages, "temperature": agent.temperature, "stream": True, "stream_options": {"include_usage": True}}
    body |= ({"tools": tools} if tools else {}) | ({} if agent.thinking else {"reasoning_effort": "none"})
    calls, usage = [], None
    async for lines in ask_server(agent.server, "POST", "/chat/completions", agent.model, json=body):
        text = ""
        for line in lines:
            if not line.startswith(b"data:") or line.strip().endswith(b"[DONE]"):
                continue
            chunk = json.loads(line[5:])
            # Ett fel kan komma även efter att svaret har börjat.
            if error := chunk.get("error"):
                raise explain(str(error.get("message", error) if isinstance(error, dict) else error), agent.model)
            usage = chunk.get("usage") or usage
            for choice in chunk.get("choices") or []:
                text += choice["delta"].get("content") or ""
                for part in choice["delta"].get("tool_calls") or []:
                    # Ett anrop kan komma helt eller uppdelat. Ett nytt id betyder ett nytt anrop.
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
    """Tolka JSON. Små modeller glömmer ibland att skriva radbrytningar som \\n, eller skriver som i Python."""
    try:
        return json.loads(text, strict=False)
    except ValueError as error:
        try:
            return ast.literal_eval(text.strip())
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            raise BrokenCall(f"Verktygsanropet är inte giltig JSON: {error}")

def calls_in_text(text: str, names) -> list[dict]:
    """Verktygsanrop som modellen skrev i själva svaret i stället för på rätt sätt."""
    marked = re.findall(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", text, re.DOTALL)
    try:
        found = [parse(item) for item in marked or [text]]
    except BrokenCall:
        if marked:
            raise
        return []  # det var ett vanligt svar
    found = [call for call in found if isinstance(call, dict) and call.get("name") in names]
    return [new_call(f"call-{n}", call["name"], json.dumps(call.get("arguments", call.get("parameters")))) for n, call in enumerate(found)]
