"""Remembers what a reply did to the files, so that the user can undo it and change their mind again."""
import json
from base64 import b64decode, b64encode
from pathlib import Path

from mooha import Problem, require

def current(file: Path) -> bytes | None:
    """What is in a file now, or None if there is none. A link does not count, because it could lead out of the agent's folder."""
    return file.read_bytes() if file.resolve() == file and file.is_file() else None

def put(file: Path, content: bytes | None) -> None:
    if content is None:
        return file.unlink(missing_ok=True)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)

def pack(before: dict[Path, tuple[str, bytes | None]]) -> tuple[list[str], str]:
    """The names of the files that are different after a reply, and all that is needed to undo it. Before has each file's name and what was in it."""
    kept = []
    for file, (name, old) in before.items():
        try:
            new = current(file)
        except OSError:  # the reply is worth more than being able to undo it
            continue
        if new != old:
            kept.append({"path": str(file), "name": name} | {key: None if data is None else b64encode(data).decode() for key, data in {"old": old, "new": new}.items()})
    return [file["name"] for file in kept], json.dumps(kept, ensure_ascii=False)

def swap(kept: str, undone: bool) -> None:
    """Put the files back as they were before the reply, or as they were after it if that is already done. All of them, or none."""
    files = {}
    for file in json.loads(kept):
        old, new = (None if file[key] is None else b64decode(file[key]) for key in ("old", "new"))
        files[Path(file["path"])] = (file["name"], old, new) if undone else (file["name"], new, old)
    now = {file: current(file) for file in files}
    moved = [name for file, (name, expected, wanted) in files.items() if now[file] not in (expected, wanted) or file.resolve() != file]
    require(not moved, f"Nothing was changed, because these files have been changed since then: {', '.join(moved)}")
    try:
        for file, (_, _, wanted) in files.items():
            put(file, wanted)
    except OSError as error:
        for file, content in now.items():
            if current(file) != content:
                put(file, content)
        raise Problem(f"Nothing was changed, because a file could not be written: {error}")
