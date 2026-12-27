import json

import pytest

from mooha import tools
from mooha.tools import READ_TOOLS, run_tool


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "hemlig.txt").write_text("hemlig", encoding="utf-8")
    inside = tmp_path / "mapp"
    (inside / "under").mkdir(parents=True)
    (inside / "a.txt").write_text("rad 1\nåäö", encoding="utf-8")
    return inside


def run(folder, name="read_file", **arguments):
    return run_tool(name, json.dumps(arguments), READ_TOOLS, folder)


def test_read_and_list(folder):
    assert run(folder, path="a.txt") == ("rad 1\nåäö", "Läste a.txt")
    assert run(folder, "list_files") == ("under/\na.txt", "Tittade i mappen")
    assert run(folder, "list_files", path="under")[0] == "[Mappen är tom]"


def link(path, target):
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("länkar kräver särskild behörighet i Windows")


@pytest.mark.parametrize("path", ["../hemlig.txt", "under/../../hemlig.txt", "{abs}"])
def test_nothing_outside_the_folder(folder, path):
    path = path.replace("{abs}", str(folder.parent / "hemlig.txt"))
    assert run(folder, path=path)[0].startswith("Fel:")


def test_links_cannot_lead_out_of_the_folder(folder):
    neighbour = folder.parent / "mapp2"  # börjar på samma sätt som mappens namn
    neighbour.mkdir()
    link(folder / "länk.txt", folder.parent / "hemlig.txt")
    link(folder / "uppåt", folder.parent)
    link(folder / "granne", neighbour)
    for path in ("länk.txt", "uppåt/hemlig.txt"):
        assert "utanför" in run(folder, path=path)[0]
    assert "utanför" in run(folder, "list_files", path="granne")[0]


def test_long_file_is_read_in_parts(folder, monkeypatch):
    monkeypatch.setattr(tools, "MAX_CHARS", 20)
    lines = [f"rad {n}" for n in range(1, 8)] + ["x" * 50, "slut"]
    (folder / "lång.txt").write_text("\n".join(lines), encoding="utf-8")
    seen, start = [], 1
    while start:
        *part, last = run(folder, path="lång.txt", start_line=start)[0].split("\n")
        start = int(last.split("start_line=")[1].rstrip(".]")) if "start_line=" in last else None
        seen += part if start else [*part, last]
    assert seen == [*lines[:7], "x" * 20 + " [raden är avkortad]", "slut"]


def test_other_files(folder):
    (folder / "bild.png").write_bytes(b"\x89PNG\0")
    (folder / "gammal.txt").write_bytes("åäö".encode("cp1252"))
    assert "inte text" in run(folder, path="bild.png")[0]
    assert run(folder, path="gammal.txt")[0] == "åäö"


@pytest.mark.parametrize("arguments", ["{", "[]", '{"path": "a.txt", "start_line": "x"}', '{"path": "\\u0000"}', "{}"])
def test_bad_arguments_become_an_error_message(folder, arguments):
    assert run_tool("read_file", arguments, READ_TOOLS, folder)[0].startswith("Fel:")


def test_only_allowed_tools(folder):
    assert run_tool("read_file", '{"path": "a.txt"}', ["list_files"], folder)[0].startswith("Fel:")
    assert run_tool("rm", "{}", READ_TOOLS, folder)[0].startswith("Fel:")
