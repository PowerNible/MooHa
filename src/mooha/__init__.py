__version__ = "0.3.0"

class Problem(Exception):
    """An error written so that whoever gets it, a model or the user, can do something about it."""

def require(fine: object, message: str) -> None:
    if not fine:
        raise Problem(message)
