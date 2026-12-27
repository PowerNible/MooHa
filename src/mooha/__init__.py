class Problem(Exception):
    """Ett fel som är skrivet så att mottagaren, en modell eller användaren, kan göra något åt det."""

def require(fine: object, message: str) -> None:
    if not fine:
        raise Problem(message)
