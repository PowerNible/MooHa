import sys
from types import SimpleNamespace

sys.modules.setdefault("webview", SimpleNamespace())  # testerna öppnar inget fönster

from mooha.gui.app import open_socket, prepare_agents


def test_starter_agent_is_only_added_once(tmp_path):
    starter, folder = tmp_path / "starter", tmp_path / "data" / "agents"
    starter.mkdir()
    (starter / "assistent.toml").write_text("start")

    prepare_agents(folder, starter)
    (folder / "assistent.toml").write_text("ändrad", encoding="utf-8")
    prepare_agents(folder, starter)
    assert (folder / "assistent.toml").read_text(encoding="utf-8") == "ändrad"


def test_second_window_gets_another_port():
    with open_socket() as first, open_socket() as second:
        assert first.getsockname()[1] != second.getsockname()[1]
