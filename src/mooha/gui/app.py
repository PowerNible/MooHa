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

PORT = 8765


def data_dir() -> Path:
    """Här sparas agenter och samtal, så att de finns kvar när programmet uppdateras."""
    return Path(os.environ.get("APPDATA", Path.home() / ".local" / "share")) / "MooHa"


def prepare_agents(folder: Path, starter: Path) -> Path:
    """Lägg in startagenten första gången programmet körs."""
    if not folder.exists():
        shutil.copytree(starter, folder)
    return folder


def open_socket() -> socket.socket:
    """Samma port varje gång om det går, annars vilken ledig som helst."""
    for port in (PORT, 0):
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", port))
            sock.listen()
            return sock
        except OSError:
            sock.close()
    raise OSError("Hittar ingen ledig port.")


class Api:
    """Det som sidan kan be fönstret om, via window.pywebview.api."""

    def pick_folder(self) -> str | None:
        """Låt användaren välja en mapp. None om det avbryts."""
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        chosen = webview.windows[0].create_file_dialog(kind)
        return chosen[0] if chosen else None


def main():
    if getattr(sys, "frozen", False):  # körs som MooHa.exe
        server.AGENTS_DIR = prepare_agents(data_dir() / "agents", Path(sys._MEIPASS) / "agents")
        server.CHATS_DIR = data_dir() / "chats"

    sock = open_socket()
    # log_config=None, eftersom ett program utan konsol inte har någonstans att logga.
    backend = uvicorn.Server(uvicorn.Config(server.app, log_config=None))
    Thread(target=backend.run, kwargs={"sockets": [sock]}, daemon=True).start()

    webview.create_window(
        "MooHa",
        f"http://127.0.0.1:{sock.getsockname()[1]}",
        width=1200,
        height=800,
        min_size=(420, 500),
        text_select=True,
        js_api=Api(),
    )
    # private_mode=False gör att fönstret minns vilka agenter som är valda.
    webview.start(private_mode=False, storage_path=str(data_dir() / "webview"))


if __name__ == "__main__":
    main()
