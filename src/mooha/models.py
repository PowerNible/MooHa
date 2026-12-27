import httpx


class ChatModel:
    """Pratar med modellservern. Vet inget om agenter eller verktyg."""

    def __init__(self, name: str, base_url: str = "http://localhost:11434/v1"):
        self.name = name
        self.base_url = base_url

    def chat(self, messages: list[dict]) -> str:
        """Skicka hela samtalet och returnera modellens svar."""
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            json={"model": self.name, "messages": messages},
            timeout=300,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]


def explain_error(error: httpx.HTTPError, model: str) -> str:
    """Gör om ett nätverksfel till något man kan agera på."""
    if isinstance(error, httpx.ConnectError):
        return "Når inte modellservern. Är Ollama igång?"
    if isinstance(error, httpx.TimeoutException):
        return "Modellen svarade inte i tid."
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 404:
        return f"Modellen finns inte. Kör: ollama pull {model}"
    return f"Fel från modellservern: {error}"
