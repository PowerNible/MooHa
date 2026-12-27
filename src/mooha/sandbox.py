"""Runs commands. In a Docker image they only reach the agent's folder, and never the network."""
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
# The programs get their own group, so that everything they start can be stopped. On Windows, no extra window opens.
APART = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}

def in_docker(command: str, folder: Path, image: str, name: str) -> list[str]:
    args = ["docker", "run", "--rm", "--init", "--name", name, "--pull", "never", "--network", "none", "--cap-drop", "ALL"]
    args += ["--security-opt", "no-new-privileges", "--pids-limit", "512", "--memory", "4g", "-e", "HOME=/tmp", "-w", "/work", "-v", f"{folder}:/work"]
    if (folder / ".git").exists():
        args += ["-v", f"{folder / '.git'}:/work/.git:ro"]  # it must always be possible to recover the history
    if hasattr(os, "getuid"):
        args += ["--user", f"{os.getuid()}:{os.getgid()}"]  # otherwise new files are owned by root on Linux
    return [*args, image, "timeout", str(SECONDS), "sh", "-c", command]

async def stop(process, container: str) -> None:
    """Stop the command and everything it has started."""
    if os.name == "nt" or container:
        args = ["docker", "kill", container] if container else ["taskkill", "/F", "/T", "/PID", str(process.pid)]
        await (await asyncio.create_subprocess_exec(*args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **APART)).wait()
    with suppress(ProcessLookupError):
        process.kill() if os.name == "nt" else os.killpg(process.pid, signal.SIGKILL)
    with suppress(TimeoutError):
        async with asyncio.timeout(5):
            await process.wait()

async def run(command: str, folder: Path, image: str) -> tuple[str, int | None]:
    """Return the output and the exit code, which is None if the command had to be stopped. Without an image it runs directly on the computer."""
    container = f"mooha-{uuid4().hex}" if image else ""
    pipes = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, **APART}
    try:
        process = await (asyncio.create_subprocess_exec(*in_docker(command, folder, image, container), **pipes) if image
                         else asyncio.create_subprocess_shell(command, cwd=folder, **pipes))  # fmt: skip
    except FileNotFoundError:
        raise Problem("The sandbox needs Docker, which is not installed. Install Docker, or clear Sandbox in the agent's settings.")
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
    if image and code == 125:  # the error comes from Docker, not from the command
        raise Problem(f"The sandbox is missing. Run: docker pull {image}" if "No such image" in text else f"Docker answered: {text[:300]}")
    return text, code
