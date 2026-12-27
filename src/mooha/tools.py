"""Verktygen som en agent kan använda. De får bara läsa, och bara i agentens mapp."""
import codecs
from itertools import accumulate
from pathlib import Path

MAX_CHARS, MAX_ENTRIES, MAX_BYTES = 8000, 200, 10_000_000  # per anrop, eftersom lokala modeller ofta har kort minne
# Tecken som inte är UTF-8 läses som cp1252, vanligt i äldre Windowsfiler.
codecs.register_error("cp1252", lambda error: (error.object[error.start:error.end].decode("cp1252", "replace"), error.end))

class Problem(Exception): """Ett fel som är skrivet så att mottagaren, en modell eller användaren, kan göra något åt det."""
def require(fine, message):
    if not fine: raise Problem(message)

def list_files(folder, _):
    require(folder.is_dir(), "The folder does not exist.")
    entries = sorted(folder.iterdir(), key=lambda entry: (entry.is_file(), entry.name.lower()))
    names = [entry.name + "/" * entry.is_dir() for entry in entries[:MAX_ENTRIES]]
    return "\n".join(names + ["[More entries are not shown]"] * (len(entries) > MAX_ENTRIES)) or "[The folder is empty]"
def read_file(file, start_line):  # från start_line och så långt som får plats
    require(file.is_file(), "The file does not exist. Use list_files to see what is there.")
    data = file.read_bytes() if file.stat().st_size <= MAX_BYTES else b"\0"
    require(b"\0" not in data, "The file is too large or does not contain text.")
    lines, first = data.decode("utf-8-sig", "cp1252").splitlines(), max(start_line, 1) - 1
    require(first < max(len(lines), 1), f"The file has only {len(lines)} lines.")
    end = first + max(1, sum(size <= MAX_CHARS for size in accumulate(len(line) + 1 for line in lines[first:])))
    shown = [line[:MAX_CHARS] + " [line shortened]" * (len(line) > MAX_CHARS) for line in lines[first:end]]
    more = [f"[Lines {first + 1} to {end} of {len(lines)}. Continue with start_line={end + 1}.]"] * (end < len(lines))
    return "\n".join(shown + more) or "[The file is empty]"

PATH = {"path": {"type": "string", "description": "Path inside the folder, for example src/main.py. The folder itself is ."}}
LINE = {"start_line": {"type": "integer", "description": "The first line to read", "default": 1}}
# Funktionen, texten som visas i loggen, beskrivningen som modellen får, och argumenten.
TOOLS = {"list_files": (list_files, "Looked in", "List the files and subfolders in a folder.", PATH),
         "read_file": (read_file, "Read", "Read a text file, one part at a time.", PATH | LINE)}

def describe_tool(name):  # i den form som Ollama vill ha
    parameters = {"type": "object", "properties": TOOLS[name][3], "required": ["path"]}
    return {"type": "function", "function": {"name": name, "description": TOOLS[name][2], "parameters": parameters}}
def run_tool(name, arguments, allowed, folder):  # ger en kort rad att visa i loggen, och svaret till modellen
    if name not in allowed: return f"Tried to use {name[:60]}, which does not exist", "Error: There is no such tool."
    path = str(arguments.get("path") or ".")
    shown, wanted = "the folder" if path == "." else path[:200], Path(path)
    try:  # sökvägen kontrolleras före resolve, som annars kan ansluta till en nätverksadress i Windows
        require(not (wanted.drive or wanted.root or ".." in wanted.parts), "Use a path inside the folder, for example src/main.py.")
        target = (folder / wanted).resolve()  # följer länkar, som kan peka ut ur mappen
        require(target.is_relative_to(folder.resolve()), "The path is outside the folder.")
        return f"{TOOLS[name][1]} {shown}", TOOLS[name][0](target, int(arguments.get("start_line") or 1))
    except (Problem, OSError, ValueError, TypeError) as error:
        message = error if isinstance(error, Problem) else "Reading failed. Check the arguments."
        return f"Could not read {shown}: {message}", f"Error: {message}"
