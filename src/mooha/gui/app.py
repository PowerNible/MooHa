"""MooHa as an ordinary program with its own window, or in the browser where windows are not supported."""
import socket
import webbrowser
from pathlib import Path
from threading import Thread

import uvicorn

from mooha.gui import server

try:
    import webview
except ImportError:
    webview = None

def open_socket() -> socket.socket:
    """The same port every time if possible, otherwise any free one."""
    try:
        return socket.create_server(("127.0.0.1", 8765))
    except OSError:
        return socket.create_server(("127.0.0.1", 0))

class Api:  # what the page can ask the window for, through window.pywebview.api
    def pick_folder(self) -> str | None:
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        return (webview.windows[0].create_file_dialog(kind) or [None])[0]

def main(home: Path) -> None:
    server.HOME = home
    sock = open_socket()
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    # log_config=None, because a program without a console has nowhere to log.
    backend = uvicorn.Server(uvicorn.Config(server.app, log_config=None, **server.OPTIONS))
    if webview:
        Thread(target=backend.run, kwargs={"sockets": [sock]}, daemon=True).start()
        webview.create_window("MooHa", url, width=1200, height=800, min_size=(420, 500), text_select=True, js_api=Api())
        # private_mode=False makes the window remember which agents are selected.
        webview.start(private_mode=False, storage_path=str(home / "webview"))
    else:
        print(f"MooHa is running at {url}. Press Ctrl+C to quit.")
        webbrowser.open(url)
        backend.run(sockets=[sock])
