"""Runs commands. In a Docker image they only reach the agent's folder, and only servers from the agent's settings reach the network."""
import asyncio
import os
import shlex
import signal
import subprocess
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from mooha import Problem, require

SECONDS = 300
FETCH_SECONDS = 1800
MAX_BYTES = 5_000_000
OWN_IMAGE, RECIPE = "mooha-sandbox", Path(__file__).with_name("Dockerfile")  # built here, all others are downloaded
# The programs get their own group, so that everything they start can be stopped. On Windows, no extra window opens.
APART = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
NO_DOCKER = "The sandbox needs Docker, which is not installed. Get it at https://docs.docker.com/get-started/get-docker/"
ready: set[str] = set()  # the images that are known to exist

def in_docker(command: str, folder: Path, image: str, name: str, network: bool, read_only: bool) -> list[str]:
    args = ["docker", "run", "--rm", "--init", "--interactive", "--name", name, "--pull", "never", "--cap-drop", "ALL"]
    args += ["--security-opt", "no-new-privileges", "--pids-limit", "512", "--memory", "4g", "-e", "HOME=/tmp", "-w", "/work"]
    args += ["-v", f"{folder}:/work" + ":ro" * read_only, "--network", "bridge" if network else "none"]
    if (folder / ".git").exists():
        args += ["-v", f"{folder / '.git'}:/work/.git:ro"]  # it must always be possible to recover the history
    if hasattr(os, "getuid"):
        args += ["--user", f"{os.getuid()}:{os.getgid()}"]  # otherwise new files are owned by root on Linux
    return [*args, image, "sh", "-c", command]

async def start(command: str, folder: Path, image: str, network=False, read_only=False, stderr=subprocess.DEVNULL, **more):
    """Start a program. Returns it and the name of its container. Without an image it runs directly on the computer."""
    container, more = f"mooha-{uuid4().hex}" if image else "", {"stdout": subprocess.PIPE, "stderr": stderr, **APART, **more}
    if not image:
        return await asyncio.create_subprocess_shell(command, cwd=folder, **more), ""
    try:
        return await asyncio.create_subprocess_exec(*in_docker(command, folder, image, container, network, read_only), **more), container
    except FileNotFoundError:
        raise Problem(NO_DOCKER)

async def stop(process, container: str) -> None:
    """Stop a program and everything it has started."""
    if os.name == "nt" or container:
        args = ["docker", "kill", container] if container else ["taskkill", "/F", "/T", "/PID", str(process.pid)]
        await (await asyncio.create_subprocess_exec(*args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **APART)).wait()
    with suppress(ProcessLookupError):
        process.kill() if os.name == "nt" else os.killpg(process.pid, signal.SIGKILL)
    with suppress(TimeoutError):
        async with asyncio.timeout(5):
            await process.wait()

async def finish(process, container: str, seconds: int) -> tuple[str, int | None]:
    """Wait for a program. Returns the output and the exit code, which is None if it had to be stopped."""
    output, code = bytearray(), None
    try:
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                while len(output) < MAX_BYTES and (data := await process.stdout.read(65536)):
                    output += data
                code = await process.wait() if len(output) < MAX_BYTES else None
    finally:
        if code is None:
            await stop(process, container)
    return output.decode(errors="replace").replace("\r\n", "\n").strip(), code

async def run(command: str, folder: Path, image: str) -> tuple[str, int | None]:
    limited = f"timeout {SECONDS + 9} sh -c {shlex.quote(command)}" if image else command  # stops even if MooHa is closed before it is done
    text, code = await finish(*await start(limited, folder, image, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT), SECONDS)
    if image and code == 125:  # the error comes from Docker, not from the command
        ready.discard(image)
        raise Problem(f"Docker answered: {text[:300]}")
    return text, code

async def docker(*args: str, stdin=subprocess.DEVNULL) -> tuple[str, int | None]:
    try:
        process = await asyncio.create_subprocess_exec("docker", *args, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **APART)
    except FileNotFoundError:
        raise Problem(NO_DOCKER)
    return await finish(process, "", FETCH_SECONDS)

async def prepare(image: str, ask) -> None:
    """Get the image the first time it is needed, if the user agrees."""
    if image in ready:
        return
    text, code = await docker("image", "inspect", image)
    if code:
        require("No such image" in text, f"Docker answered: {text[-300:]}")
        await ask(f"download {image}", RECIPE.read_text(encoding="utf-8") if image == OWN_IMAGE else f"docker pull {image}")
        with RECIPE.open("rb") as recipe:
            text, code = await (docker("build", "--tag", image, "-", stdin=recipe) if image == OWN_IMAGE else docker("pull", image))
        require(code == 0, f"The sandbox could not be prepared: {text[-300:]}")
    ready.add(image)
