"""The model server. Any server with OpenAI's interface will do, but only on this computer or the local network."""
import ast, json, os, re, socket
from contextlib import nullcontext
from urllib.parse import urlsplit

from mooha import Problem, require

OLLAMA = "http://localhost:11434/v1"
CLOUD = re.compile(r"[-:]cloud$")  # Ollama passes everything on to the internet when the name of the model ends like this

class BrokenCall(Problem):
    """The model wrote a tool call that cannot be understood."""

def explain(reason: str, model: str) -> Problem:
    """Turn the server's error message into something that can be acted on."""
    if "support tools" in reason:
        return Problem(f"{model} cannot use tools. Choose another model, or remove the agent's folder and turn off its access to the web.")
    if model and reason.startswith("404"):
        return Problem(f"The model does not exist. Run: ollama pull {model}")
    return (BrokenCall if re.search(r"pars\w* tool call", reason) else Problem)(f"Error from the model server: {reason[:500]}")

def ask_server(server: str, path: str, stoppable=nullcontext, body: dict | None = None):
    """Yield the lines of the model server's response. Addresses on the internet are refused, so that no chat can end up in the cloud."""
    from http.client import HTTPConnection, HTTPException, HTTPSConnection  # these take time to load, so they wait until they are needed
    from ipaddress import ip_address
    url, key, connection = urlsplit(server), os.environ.get("MOOHA_API_KEY"), None
    def reach(place, *more):
        for address in found:  # not the name, because it could lead somewhere else the next time it is looked up
            try:
                return socket.create_connection((str(address), place[1]), *more)
            except OSError:
                if address == found[-1]:
                    raise
    try:
        # IPv4 comes first, because Windows needs two seconds to find out that nothing answers on the other address of localhost.
        found = sorted({ip_address(address[4][0]) for address in socket.getaddrinfo(url.hostname, None)}, key=lambda address: address.version)
        require(not any(address.is_global for address in found), f"{server} is on the internet. MooHa only uses models on this computer or the local network.")
        connection = (HTTPSConnection if url.scheme == "https" else HTTPConnection)(url.netloc, timeout=10)
        connection._create_connection = reach
        connection.connect()
        connection.sock.settimeout(600 if body else 10)
        with stoppable(lambda sock=connection.sock: sock.shutdown(socket.SHUT_RDWR)):
            headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {key}"} if key else {})
            connection.request("POST" if body else "GET", url.path.rstrip("/") + path, json.dumps(body) if body else None, headers)
            response, rest = connection.getresponse(), b""
            if response.status >= 300:
                raise explain(f"{response.status} {response.read().decode(errors='replace')}", body and body["model"])
            while data := response.read1(65536):
                *lines, rest = (rest + data).split(b"\n")
                yield from lines
            yield rest
    except TimeoutError:
        raise Problem("The model did not answer in time.")
    except (OSError, ValueError, HTTPException):
        raise Problem(f"Cannot reach the model server at {server}. Is the address right, and is it running?")
    finally:
        connection and connection.close()

def list_models(server: str = OLLAMA) -> list[str]:
    return sorted(model["id"] for model in json.loads(b"".join(ask_server(server, "/models")))["data"] or [] if not CLOUD.search(model["id"]))

def think(agent, messages: list[dict], tools: list[dict], stoppable, show) -> dict:
    """Ask the model once, and show the text as it is written. Returns the text, the tool calls, the number of tokens and what is wrong with the calls."""
    require(not CLOUD.search(agent.model), f"{agent.model} runs in the cloud. Choose a model that is on this computer.")
    body = {"model": agent.model, "messages": messages, "temperature": agent.temperature, "stream": True, "stream_options": {"include_usage": True}}
    body |= ({"tools": tools} if tools else {}) | ({} if agent.thinking else {"reasoning_effort": "none"})
    texts, calls, usage, problem, start = [], [], None, "", ""
    try:
        for line in ask_server(agent.server, "/chat/completions", stoppable, body):
            chunk = json.loads(line[6:]) if line.startswith(b"data: {") else {}
            if error := chunk.get("error"):  # it can arrive even after the answer has started
                raise explain(str(error.get("message", error) if isinstance(error, dict) else error), agent.model)
            usage = chunk.get("usage") or usage
            for delta in (choice["delta"] for choice in chunk.get("choices") or []):
                if text := delta.get("content"):
                    texts.append(text)
                    start = start or text.lstrip()[:1]
                    if not tools or start not in ("{", "<"):  # otherwise it may be a tool call, which should not be shown
                        show(text)
                for part in delta.get("tool_calls") or []:
                    # A call can arrive whole or in parts. A new id means a new call.
                    if not calls or part.get("id") not in (None, "", calls[-1]["id"]):
                        calls.append(new_call(part.get("id") or "call"))
                    for key in ("name", "arguments"):
                        calls[-1]["function"][key] += (part.get("function") or {}).get(key) or ""
        if tools and not calls and (calls := calls_in_text("".join(texts), [tool["function"]["name"] for tool in tools])) and start in ("{", "<"):
            texts = []
        elif tools and not calls and start in ("{", "<"):
            show("".join(texts))
    except BrokenCall as error:
        problem = f"{error}\nRepeat the call with valid JSON."
    return {"text": "".join(texts), "calls": calls, "usage": usage, "problem": problem}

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

def calls_in_text(text: str, names: list[str]) -> list[dict]:
    """Tool calls that the model wrote in the answer itself instead of in the right way."""
    marked = re.findall(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", text, re.DOTALL)
    try:
        found = [parse(item) for item in marked or [text] if marked or text.lstrip()[:1] == "{"]
    except BrokenCall:
        if marked:
            raise
        found = []  # it was an ordinary answer
    found = [call for call in found if isinstance(call, dict) and call.get("name") in names]
    return [new_call(f"call-{n}", call["name"], json.dumps(call.get("arguments", call.get("parameters")))) for n, call in enumerate(found)]
