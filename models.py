class ChatModel:
    """Pratar med modellservern. Vet inget om agenter eller verktyg."""

    def __init__(self, name: str, base_url: str = "http://localhost:11434/v1"):
        self.name = name
        self.base_url = base_url

    def chat(self, messages: list[dict]) -> str:
        """Skicka hela samtalet och returnera modellens svar."""
        raise NotImplementedError
