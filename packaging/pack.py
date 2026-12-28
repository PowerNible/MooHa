"""Checks that the built program starts, and packs it into one file to download."""
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

dist = Path(__file__).parents[1] / "dist"
program = {"win32": "MooHa/MooHa.exe", "darwin": "MooHa.app/Contents/MacOS/MooHa"}.get(sys.platform, "MooHa/MooHa")
settings = {"env": os.environ | {"MOOHA_HOME": tempfile.mkdtemp()}}

hello = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}})
answer = subprocess.run([dist / program, "acp"], input=hello + "\n", capture_output=True, text=True, timeout=60, **settings)
assert json.loads(answer.stdout)["result"]["protocolVersion"] == 1, answer

window = subprocess.Popen([dist / program], **settings)
try:
    for _ in range(60):
        try:
            page = urllib.request.urlopen("http://127.0.0.1:8765", timeout=5).read()
            break
        except OSError:
            assert window.poll() is None, "The program has stopped."
            time.sleep(1)
    assert b"<title>MooHa" in page
finally:
    window.kill()

name = f"MooHa-{ {'win32': 'windows', 'darwin': 'macos'}.get(sys.platform, 'linux')}-{platform.machine().lower()}"
if sys.platform == "darwin":  # keeps the links inside the program
    subprocess.run(["ditto", "-c", "-k", "--keepParent", dist / "MooHa.app", dist / f"{name}.zip"], check=True)
else:
    shutil.make_archive(dist / name, "zip" if sys.platform == "win32" else "gztar", dist, "MooHa")
print(f"The program works and is in {name}.", flush=True)

if sys.platform != "linux":  # the window must get the key that lets it use the server, or nothing in it works
    os.environ |= settings["env"]
    from mooha.gui import server
    loaded, get_all = threading.Event(), server.ACTIONS["get_all"]
    server.ACTIONS["get_all"] = lambda: (get_all(), loaded.set())[0]
    def finish():
        print("The window is connected." if loaded.wait(60) else "The window is NOT connected.", flush=True)
        os._exit(not loaded.is_set())
    threading.Thread(target=finish).start()
    server.main()
