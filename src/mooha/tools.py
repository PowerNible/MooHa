from pathlib import Path


def read_file(path: str, workspace: Path) -> str:
    """Läs en fil. Vägra om den ligger utanför workspace."""
    raise NotImplementedError


TOOLS = {"read_file": read_file}
