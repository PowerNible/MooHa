__version__ = "0.5.1"

class Problem(Exception):
    """An error written so that whoever gets it, a model or the user, can do something about it."""

class Stopped(BaseException):
    """The user has stopped the reply."""

def require(fine: object, message: str) -> None:
    if not fine:
        raise Problem(message)
