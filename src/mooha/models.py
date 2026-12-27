import json
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

OLLAMA_URL = "http://localhost:11434/v1"


@dataclass
class ToolCall:
    """Modellen vill använda ett verktyg. arguments är JSON som modellen har skrivit."""

    id: str
    name: str
    arguments: str


class ChatModel:
    """Pratar med modellservern. Vet inget om agenter eller vad verktygen gör."""

    def __init__(
        self,
        name: str,
        temperature: float = 0.7,
        thinking: bool = False,
        base_url: str = OLLAMA_URL,
    ):
        self.name = name
        self.temperature = temperature
        self.thinking = thinking
        self.base_url = base_url

    async def stream(
        self, messages: list[dict], tools: list[dict] | None = None
    ) -> AsyncIterator[str | ToolCall]:
        """Skicka hela samtalet och ge tillbaka svaret bit för bit, och sist verktygsanropen."""
        body = {
            "model": self.name,
            "messages": messages,
            "temperature": self.temperature,
            "stream": True,
        }
        if tools:
            body["tools"] = tools
        calls: dict[int, list[ToolCall]] = {}
        if not self.thinking:
            body["reasoning_effort"] = "none"
        timeout = httpx.Timeout(600, connect=10)
        async with (
            httpx.AsyncClient(timeout=timeout) as client,
            client.stream("POST", f"{self.base_url}/chat/completions", json=body) as response,
        ):
            if response.is_error:
                await response.aread()  # så att felets orsak går att visa
            response.raise_for_status()
            async for line in response.aiter_lines():
                data = line.removeprefix("data:").strip()
                if not line.startswith("data:") or data == "[DONE]":
                    continue
                chunk = json.loads(data)
                if error := chunk.get("error"):  # felet kom efter att svaret hade börjat
                    message = error.get("message") if isinstance(error, dict) else error
                    raise httpx.RemoteProtocolError(str(message))
                for choice in chunk.get("choices") or []:
                    if text := choice["delta"].get("content"):
                        yield text
                    for part in choice["delta"].get("tool_calls") or []:
                        collect_call(calls, part)
        for group in calls.values():
            for call in group:
                yield call


def collect_call(calls: dict[int, list[ToolCall]], part: dict) -> None:
    """Lägg till en bit av ett verktygsanrop. Ett anrop kan komma helt eller uppdelat."""
    group = calls.setdefault(part.get("index", 0), [])
    function = part.get("function") or {}
    call_id = part.get("id")
    # Vissa servrar ger alla anrop samma index, så ett nytt id betyder ett nytt anrop.
    if not group or (call_id and call_id != group[-1].id):
        group.append(ToolCall(call_id or f"call_{len(calls)}", "", ""))
    group[-1].name += function.get("name") or ""
    group[-1].arguments += function.get("arguments") or ""


def list_models(base_url: str = OLLAMA_URL) -> list[str]:
    """Namnen på de modeller som är installerade på modellservern."""
    response = httpx.get(f"{base_url}/models", timeout=5)
    response.raise_for_status()
    return sorted(model["id"] for model in response.json()["data"] or [])


def explain_error(error: httpx.HTTPError, model: str) -> str:
    """Gör om ett nätverksfel till något man kan agera på."""
    if isinstance(error, httpx.ConnectError):
        return "Når inte modellservern. Är Ollama igång?"
    if isinstance(error, httpx.TimeoutException):
        return "Modellen svarade inte i tid."
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 404:
        return f"Modellen finns inte. Kör: ollama pull {model}"
    if isinstance(error, httpx.HTTPStatusError) and "support tools" in error.response.text:
        return f"{model} kan inte läsa filer. Välj en modell med stöd för verktyg, eller ta bort agentens mapp."
    return f"Fel från modellservern: {error}"
