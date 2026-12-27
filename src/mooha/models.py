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

    def chat(self, messages: list[dict]) -> str:
        """Skicka hela samtalet och returnera modellens svar."""
        body = {"model": self.name, "messages": messages, "temperature": self.temperature}
        if not self.thinking:
            body["reasoning_effort"] = "none"
        response = httpx.post(f"{self.base_url}/chat/completions", json=body, timeout=600)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]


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
