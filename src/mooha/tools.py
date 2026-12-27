"""Verktygen som en agent kan använda. De får bara läsa, och bara i agentens mapp."""
import json
from pathlib import Path

MAX_CHARS = 8000  # per anrop, eftersom lokala modeller ofta har kort minne
MAX_ENTRIES = 200
MAX_BYTES = 10_000_000

class Problem(Exception):
    """Ett fel som är skrivet så att mottagaren, en modell eller användaren, kan göra något åt det."""

def require(fine: bool, message: str) -> None:
    if not fine:
        raise Problem(message)

def resolve(path: str, workspace: Path) -> Path:
    """Gör om modellens sökväg till en riktig. Vägra om den ligger utanför workspace."""
    wanted = Path(path)
    # Kontrolleras före resolve, som annars kan ansluta till en nätverksadress i Windows.
    require(not (wanted.drive or wanted.root or ".." in wanted.parts), "Ange en sökväg inom mappen, till exempel src/main.py.")
    target = (workspace / wanted).resolve()  # följer länkar, som kan peka ut ur mappen
    require(target.is_relative_to(workspace.resolve()), "Sökvägen ligger utanför mappen.")
    return target

def list_files(folder: Path, _) -> str:
    require(folder.is_dir(), "Mappen finns inte.")
    entries = sorted(folder.iterdir(), key=lambda entry: (entry.is_file(), entry.name.lower()))
    names = [entry.name + "/" * entry.is_dir() for entry in entries[:MAX_ENTRIES]]
    return "\n".join(names + ["[Fler visas inte]"] * (len(entries) > MAX_ENTRIES)) or "[Mappen är tom]"

def read_file(file: Path, start_line: int) -> str:
    """Texten från start_line och så långt som får plats."""
    require(file.is_file(), "Filen finns inte. Använd list_files för att se vad som finns.")
    data = file.read_bytes() if file.stat().st_size <= MAX_BYTES else b"\0"
    require(b"\0" not in data, "Filen är för stor eller innehåller inte text.")
    try:
        lines = data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        lines = data.decode("cp1252", errors="replace").splitlines()  # vanligt i äldre Windowsfiler
    first = end = max(start_line, 1) - 1
    require(first < max(len(lines), 1), f"Filen har bara {len(lines)} rader.")
    shown = ""
    while end < len(lines) and (end == first or len(shown) + len(lines[end]) <= MAX_CHARS):
        shown += lines[end][:MAX_CHARS] + (" [raden är avkortad]" if len(lines[end]) > MAX_CHARS else "") + "\n"
        end += 1
    if end < len(lines):
        shown += f"[Rad {first + 1} till {end} av {len(lines)}. Läs vidare med start_line={end + 1}.]"
    return shown.removesuffix("\n") or "[Filen är tom]"

PATH = {"type": "string", "description": "Sökväg inom mappen, till exempel src/main.py. Själva mappen är ."}
LINE = {"type": "integer", "description": "Första raden att läsa", "default": 1}
# Funktionen, texten som visas i samtalet, beskrivningen som modellen får, och argumenten.
TOOLS = {
    "list_files": (list_files, "Tittade i", "Visa filer och undermappar i en mapp.", {"path": PATH}),
    "read_file": (read_file, "Läste", "Läs en textfil, en bit i taget.", {"path": PATH, "start_line": LINE}),
}

def describe_tool(name: str) -> dict:
    """Verktyget i den form som modellservern vill ha."""
    parameters = {"type": "object", "properties": TOOLS[name][3], "required": ["path"]}
    return {"type": "function", "function": {"name": name, "description": TOOLS[name][2], "parameters": parameters}}

def run_tool(name: str, arguments: str, allowed: list[str], workspace: Path) -> tuple[str, str]:
    """Kör ett verktyg. Ger svaret till modellen och en kort rad att visa i samtalet."""
    if name not in allowed:
        return "Fel: Verktyget finns inte.", f"Försökte använda {name[:60]}, som inte finns"
    shown = name
    try:
        given = json.loads(arguments or "{}")
        path = str(given.get("path") or ".")
        shown = "mappen" if path == "." else path[:200]
        result = TOOLS[name][0](resolve(path, workspace), int(given.get("start_line") or 1))
        return result, f"{TOOLS[name][1]} {shown}"
    except Problem as error:
        message = str(error)
    except (OSError, ValueError, TypeError, AttributeError):
        message = "Det gick inte att läsa. Kontrollera argumenten."
    return f"Fel: {message}", f"Kunde inte läsa {shown}: {message}"
