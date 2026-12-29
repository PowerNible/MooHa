"""Runs programs. In a Docker image they only reach the agent's folder. MCP servers also reach the network, and commands
do if the user allows it."""
import os, re, shlex, signal, sys
from collections import defaultdict
from contextlib import suppress
from pathlib import Path
from subprocess import DEVNULL, PIPE, STDOUT, Popen
from threading import Thread

from mooha import Problem, require

SECONDS, FETCH_SECONDS, MAX_BYTES = 300, 1800, 5_000_000
OUTSIDE = "unsandboxed "  # starts everything that runs directly on the computer although it comes from an agent or an MCP server
OWN_IMAGE, RECIPE = "mooha-sandbox", Path(__file__).with_name("Dockerfile")  # built here, all others are downloaded
# The programs get their own group, so that everything they start can be stopped. On Windows, no extra window opens.
APART = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
LIMITS = "docker run --rm --init --interactive --pull never --cap-drop ALL --security-opt no-new-privileges --pids-limit 512 --memory 4g -e HOME=/tmp -w /work"
if sys.platform == "darwin":  # a program that is opened from Finder only looks in the system's own folders, and Docker, uvx and npx are not there
    PLACES = ["/usr/local/bin", "/opt/homebrew/bin", *(str(Path.home() / name / "bin") for name in (".docker", ".orbstack", ".local"))]
    os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", os.defpath), *PLACES])
idle: dict[tuple, list] = defaultdict(list)  # shells in the sandbox that wait for the next command, because a container takes time to start

class Program:
    """A program in an image, or directly on the computer if there is none."""
    def __init__(self, command: str | list[str], folder: Path | None = None, image: str = "", network=False, read_only=False, **more):
        self.container, self.stopped = image and f"mooha-{os.urandom(8).hex()}", False
        if image:
            # Without a user, root owns new files on Linux.
            git = ["-v", f"{folder / '.git'}:/work/.git:ro"] if (folder / ".git").exists() else []
            user = ["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
            command = [*LIMITS.split(), "--name", self.container, "--network", "bridge" if network else "none",
                       "-v", f"{folder}:/work" + ":ro" * read_only, *git, *user, image, "sh", "-c", command]
        try:
            self.process = Popen(command, shell=isinstance(command, str), cwd=folder, **{"stdin": PIPE, "stdout": PIPE, "stderr": STDOUT} | APART | more)
        except FileNotFoundError:
            raise Problem("The sandbox needs Docker, which is not installed. Get it at https://docs.docker.com/get-started/get-docker/")

    def stop(self) -> None:
        """Stop the program and everything it has started."""
        self.stopped = True
        if self.container or os.name == "nt":
            Popen(f"docker kill {self.container}" if self.container else f"taskkill /F /T /PID {self.process.pid}", shell=True, stdout=DEVNULL, stderr=DEVNULL, **APART).wait()
        with suppress(OSError):
            self.process.kill() if os.name == "nt" else os.killpg(self.process.pid, signal.SIGKILL)

    def output(self, bench, seconds: int, mark: bytes = b"") -> tuple[str, int | None]:
        """What the program writes until it ends, or until the mark, and the exit code. The code is None if the program had to be stopped."""
        text, codes = bytearray(), []
        def read():
            while len(text) < MAX_BYTES and (data := self.process.stdout.read1(65536)):
                text.extend(data)
                if mark and (end := re.search(mark + rb" (\d+)\n", text[-len(data) - 99 :])):
                    del text[text.rfind(mark) :]
                    return codes.append(int(end[1]))
            if len(text) < MAX_BYTES:
                codes.append(self.process.wait())
        reader = Thread(target=read, daemon=True)
        reader.start()
        with bench.stoppable(self.stop):
            reader.join(seconds)
        code = codes[0] if codes and not self.stopped else self.stop()
        return text.decode(errors="replace").replace("\r\n", "\n").strip(), code

def run(command: str, folder: Path, image: str, bench) -> tuple[str, int | None]:
    """Run a command to its end. Returns what it wrote and the exit code."""
    if not image:
        return Program(command, folder, stdin=DEVNULL).output(bench, SECONDS)
    home, git, network = bench.state.parents[1], folder / ".git", bench.agent.network  # MooHa's own files are in home
    require(not home.is_relative_to(folder) and not folder.is_relative_to(home / "agents"),
            "The sandbox cannot be used in a folder that has MooHa's own files, because they decide what agents may do. Choose a smaller folder.")
    if not git.exists():  # Git runs programs that .git names, so the sandbox may not make one either. Git does not mind an empty one.
        with suppress(OSError):
            git.mkdir()
    shells, mark = idle[folder, image, network, git.exists()], os.urandom(16).hex()
    shell = shells.pop() if shells else Program("sh", folder, image, network)
    if shell.process.poll() is not None:  # it has ended since the last command
        return run(command, folder, image, bench)
    # timeout ends the command even if MooHa is closed before it is done.
    shell.process.stdin.write(f"timeout {SECONDS + 9} sh -c {shlex.quote(command)} </dev/null 2>&1; echo {mark} $?\n".encode())
    shell.process.stdin.flush()
    text, code = shell.output(bench, SECONDS, mark.encode())
    if code is not None and shell.process.poll() is None:
        shells.append(shell)
    elif code and re.search(r"docker (api|daemon)|error during connect", text, re.IGNORECASE):  # Docker has different words and codes for it in each version
        raise Problem("Docker is installed but not running. Start Docker, wait until it is ready and try again.")
    elif code == 125:  # the error comes from Docker, not from the command
        require("No such image" in text, f"Docker answered: {text[:300]}")
        fetch(image, bench)
        return run(command, folder, image, bench)
    return text, code

def fetch(image: str, bench) -> None:
    """Get an image the first time it is needed, if the user agrees."""
    own = image == OWN_IMAGE
    bench.ask(f"download {image}", RECIPE.read_text(encoding="utf-8") if own else f"docker pull {image}")
    with RECIPE.open("rb") as recipe:
        text, code = Program(["docker", *(["build", "--tag", image, "-"] if own else ["pull", image])], stdin=recipe).output(bench, FETCH_SECONDS)
    require(code == 0, f"The sandbox could not be prepared: {text[-300:]}")
