import json
from collections.abc import AsyncIterator

import httpx

OLLAMA_URL = "http://localhost:11434/v1"


class ChatModel:
    """Pratar med modellservern. Vet inget om agenter eller verktyg."""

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

    async def stream(self, messages: list[dict]) -> AsyncIterator[str]:
        """Skicka hela samtalet och ge tillbaka svaret bit för bit."""
        body = {
            "model": self.name,
            "messages": messages,
            "temperature": self.temperature,
            "stream": True,
        }
        if not self.thinking:
            body["reasoning_effort"] = "none"
        timeout = httpx.Timeout(600, connect=10)
        async with (
            httpx.AsyncClient(timeout=timeout) as client,
            client.stream("POST", f"{self.base_url}/chat/completions", json=body) as response,
        ):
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
    return f"Fel från modellservern: {error}"
