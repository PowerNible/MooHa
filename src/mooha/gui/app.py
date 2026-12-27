"""MooHa as an ordinary program with its own window."""
import os
import shutil
import socket
import sys
from pathlib import Path
from threading import Thread

import uvicorn
import webview

from mooha.gui import server

DATA = Path(os.environ.get("APPDATA", Path.home() / ".local" / "share")) / "MooHa"  # kept when the program is updated

def open_socket() -> socket.socket:
    """The same port every time if possible, otherwise any free one."""
    try:
        return socket.create_server(("127.0.0.1", 8765))
    except OSError:
        return socket.create_server(("127.0.0.1", 0))

def use_folder(home: Path, starter: Path) -> None:
    """Save everything in home. The starter agent is put there the first time the program runs."""
    if not (home / "agents").exists():
        shutil.copytree(starter, home / "agents")
    server.HOME = home

class Api:  # what the page can ask the window for, through window.pywebview.api
    def pick_folder(self) -> str | None:
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        return (webview.windows[0].create_file_dialog(kind) or [None])[0]

def main():
    if getattr(sys, "frozen", False):  # running as MooHa.exe
        use_folder(DATA, Path(sys._MEIPASS) / "agents")
    sock = open_socket()
    # log_config=None, because a program without a console has nowhere to log.
    backend = uvicorn.Server(uvicorn.Config(server.app, log_config=None, **server.OPTIONS))
    Thread(target=backend.run, kwargs={"sockets": [sock]}, daemon=True).start()
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    webview.create_window("MooHa", url, width=1200, height=800, min_size=(420, 500), text_select=True, js_api=Api())
    # private_mode=False makes the window remember which agents are selected.
    webview.start(private_mode=False, storage_path=str(DATA / "webview"))

if __name__ == "__main__":
    main()
