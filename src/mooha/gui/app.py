"""MooHa som ett vanligt program med eget fönster."""
import os
import shutil
import socket
import sys
from pathlib import Path
from threading import Thread

import uvicorn
import webview

from mooha.gui import server

DATA = Path(os.environ.get("APPDATA", Path.home() / ".local" / "share")) / "MooHa"  # finns kvar vid uppdatering

def open_socket() -> socket.socket:
    """Samma port varje gång om det går, annars vilken ledig som helst."""
    try:
        return socket.create_server(("127.0.0.1", 8765))
    except OSError:
        return socket.create_server(("127.0.0.1", 0))

def use_folder(home: Path, starter: Path) -> None:
    """Spara allt i home. Startagenten läggs dit första gången programmet körs."""
    if not (home / "agents").exists():
        shutil.copytree(starter, home / "agents")
    server.HOME = home

class Api:  # det som sidan kan be fönstret om, via window.pywebview.api
    def pick_folder(self) -> str | None:
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        return (webview.windows[0].create_file_dialog(kind) or [None])[0]

def main():
    if getattr(sys, "frozen", False):  # körs som MooHa.exe
        use_folder(DATA, Path(sys._MEIPASS) / "agents")
    sock = open_socket()
    # log_config=None, eftersom ett program utan konsol inte har någonstans att logga.
    backend = uvicorn.Server(uvicorn.Config(server.app, log_config=None, **server.OPTIONS))
    Thread(target=backend.run, kwargs={"sockets": [sock]}, daemon=True).start()
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    webview.create_window("MooHa", url, width=1200, height=800, min_size=(420, 500), text_select=True, js_api=Api())
    # private_mode=False gör att fönstret minns vilka agenter som är valda.
    webview.start(private_mode=False, storage_path=str(DATA / "webview"))

if __name__ == "__main__":
    main()
