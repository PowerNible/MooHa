"""Kör kommandon. I en Docker-avbildning når de bara agentens mapp, och aldrig nätverket."""
import asyncio
import os
import signal
import subprocess
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from mooha import Problem

SECONDS = 300
MAX_BYTES = 5_000_000
# Programmen får en egen grupp, så att allt de startar kan stoppas. I Windows öppnas inget extra fönster.
APART = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}

def in_docker(command: str, folder: Path, image: str, name: str) -> list[str]:
    args = ["docker", "run", "--rm", "--init", "--name", name, "--pull", "never", "--network", "none", "--cap-drop", "ALL"]
    args += ["--security-opt", "no-new-privileges", "--pids-limit", "512", "--memory", "4g", "-e", "HOME=/tmp", "-w", "/work", "-v", f"{folder}:/work"]
    if (folder / ".git").exists():
        args += ["-v", f"{folder / '.git'}:/work/.git:ro"]  # historiken ska alltid gå att få tillbaka
    if hasattr(os, "getuid"):
        args += ["--user", f"{os.getuid()}:{os.getgid()}"]  # annars ägs nya filer av root i Linux
    return [*args, image, "timeout", str(SECONDS), "sh", "-c", command]

async def stop(process, container: str) -> None:
    """Stoppa kommandot och allt som det har startat."""
    if os.name == "nt" or container:
        args = ["docker", "kill", container] if container else ["taskkill", "/F", "/T", "/PID", str(process.pid)]
        await (await asyncio.create_subprocess_exec(*args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **APART)).wait()
    with suppress(ProcessLookupError):
        process.kill() if os.name == "nt" else os.killpg(process.pid, signal.SIGKILL)
    with suppress(TimeoutError):
        async with asyncio.timeout(5):
            await process.wait()

async def run(command: str, folder: Path, image: str) -> tuple[str, int | None]:
    """Ge utskriften och slutkoden, som är None om kommandot fick avbrytas. Utan image körs det direkt på datorn."""
    container = f"mooha-{uuid4().hex}" if image else ""
    pipes = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, **APART}
    try:
        process = await (asyncio.create_subprocess_exec(*in_docker(command, folder, image, container), **pipes) if image
                         else asyncio.create_subprocess_shell(command, cwd=folder, **pipes))  # fmt: skip
    except FileNotFoundError:
        raise Problem("Sandlådan kräver Docker, som inte finns på datorn. Installera Docker, eller töm Sandlåda i agentens inställningar.")
    output, code = bytearray(), None
    try:
        with suppress(TimeoutError):
            async with asyncio.timeout(SECONDS):
                while len(output) < MAX_BYTES and (data := await process.stdout.read(65536)):
                    output += data
                code = await process.wait() if len(output) < MAX_BYTES else None
    finally:
        if code is None:
            await stop(process, container)
    text = output.decode(errors="replace").replace("\r\n", "\n").strip()
    if image and code == 125:  # felet kommer från Docker, inte från kommandot
        raise Problem(f"Sandlådan saknas. Kör: docker pull {image}" if "No such image" in text else f"Docker svarade: {text[:300]}")
    return text, code
