"""Verktygen som en agent kan använda. De får bara läsa, och bara i agentens mapp."""

import json
from pathlib import Path

MAX_CHARS = 8000  # per anrop, eftersom lokala modeller ofta har kort minne
MAX_ENTRIES = 200
MAX_BYTES = 10_000_000


class ToolError(Exception):
    """Ett fel som modellen får läsa, så att den kan försöka på ett annat sätt."""


def resolve(path: str, workspace: Path) -> Path:
    """Gör om modellens sökväg till en riktig. Vägra om den ligger utanför workspace."""
    wanted = Path(path)
    # Kontrolleras före resolve, som annars kan ansluta till en nätverksadress i Windows.
    if wanted.drive or wanted.root or ".." in wanted.parts:
        raise ToolError("Ange en sökväg inom mappen, till exempel src/main.py.")
    root = workspace.resolve()
    target = (root / wanted).resolve()  # följer länkar, som kan peka ut ur mappen
    if not target.is_relative_to(root):
        raise ToolError("Sökvägen ligger utanför mappen.")
    return target


def list_files(workspace: Path, path: str = ".") -> str:
    """Namnen på det som finns direkt i en mapp. Undermappar slutar med snedstreck."""
    folder = resolve(path, workspace)
    if not folder.is_dir():
        raise ToolError("Mappen finns inte.")
    entries = sorted(folder.iterdir(), key=lambda entry: (entry.is_file(), entry.name.lower()))
    names = [entry.name + ("/" if entry.is_dir() else "") for entry in entries[:MAX_ENTRIES]]
    if len(entries) > MAX_ENTRIES:
        names.append(f"[{len(entries) - MAX_ENTRIES} till visas inte]")
    return "\n".join(names) or "[Mappen är tom]"


def read_file(workspace: Path, path: str, start_line: int = 1) -> str:
    """Texten i en fil, från start_line och så långt som får plats."""
    file = resolve(path, workspace)
    if not file.is_file():
        raise ToolError("Filen finns inte. Använd list_files för att se vad som finns.")
    if file.stat().st_size > MAX_BYTES:
        raise ToolError("Filen är för stor.")
    data = file.read_bytes()
    if b"\0" in data:
        raise ToolError("Filen innehåller inte text.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # vanligt i äldre Windowsfiler

    lines = text.splitlines()
    first = max(start_line, 1) - 1
    if lines and first >= len(lines):
        raise ToolError(f"Filen har bara {len(lines)} rader.")
    shown, size = [], 0
    for line in lines[first:]:
        if shown and size + len(line) > MAX_CHARS:
            break
        if len(line) > MAX_CHARS:
            line = line[:MAX_CHARS] + " [raden är avkortad]"
        shown.append(line)
        size += len(line) + 1
    end = first + len(shown)
    if end < len(lines):
        shown.append(f"[Rad {first + 1} till {end} av {len(lines)}. Läs vidare med start_line={end + 1}.]")
    return "\n".join(shown) or "[Filen är tom]"


PATH = {"type": "string", "description": "Sökväg inom mappen, till exempel src/main.py"}

# Funktionen, texten som visas i samtalet, och beskrivningen som modellen får.
TOOLS = {
    "list_files": (
        list_files,
        "Tittade i",
        {
            "description": "Visa vilka filer och undermappar som finns i en mapp.",
            "parameters": {"type": "object", "properties": {"path": PATH | {"default": "."}}},
        },
    ),
    "read_file": (
        read_file,
        "Läste",
        {
            "description": "Läs en textfil. Långa filer läses en bit i taget.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": PATH,
                    "start_line": {"type": "integer", "description": "Första raden att läsa", "default": 1},
                },
                "required": ["path"],
            },
        },
    ),
}
READ_TOOLS = ["list_files", "read_file"]


def describe_tools(names: list[str]) -> list[dict]:
    """Verktygen i den form som modellservern vill ha."""
    return [
        {"type": "function", "function": {"name": name, **TOOLS[name][2]}} for name in names if name in TOOLS
    ]


def run_tool(name: str, arguments: str, allowed: list[str], workspace: Path) -> tuple[str, str]:
    """Kör ett verktyg. Ger svaret till modellen och en kort rad att visa i samtalet."""
    if name not in allowed or name not in TOOLS:
        return "Fel: Verktyget finns inte.", f"Försökte använda {name[:60]}, som inte finns"
    function, label, _ = TOOLS[name]
    shown = name
    try:
        given = json.loads(arguments or "{}")
        if not isinstance(given, dict):
            raise ToolError("Argumenten ska vara ett objekt.")
        options = {"path": str(given.get("path") or ".")}
        shown = options["path"][:200]
        if name == "read_file" and given.get("start_line"):
            options["start_line"] = int(given["start_line"])
        return function(workspace, **options), f"{label} {'mappen' if shown == '.' else shown}"
    except ToolError as error:
        message = str(error)
    except OSError:
        message = "Det gick inte att läsa."
    except (ValueError, TypeError):
        message = "Argumenten är felaktiga."
    return f"Fel: {message}", f"Kunde inte läsa {shown}: {message}"
