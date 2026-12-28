import ast, json, re
from html.parser import HTMLParser
from pathlib import Path

import mooha

source = Path(mooha.__file__).parent

def shown_texts():
    """Every text that MooHa can show in the window, with {} for what varies."""
    found = set()
    class Page(HTMLParser):
        def handle_starttag(self, _, attributes):
            found.update(value for name, value in attributes if name in ("placeholder", "title", "aria-label"))
        def handle_data(self, data):
            found.add(data.strip())
    Page().feed((source / "gui/index.html").read_text(encoding="utf-8"))
    script = (source / "gui/app.js").read_text(encoding="utf-8")
    found |= {plain or re.sub(r"\$\{[^}]*\}", "{}", pieces) for plain, pieces in re.findall(r"""\bt\((?:"([^"]+)"|`((?:[^`$]|\$\{[^}]*\})+)`)\)""", script)}
    def pattern(node):
        parts = node.values if isinstance(node, ast.JoinedStr) else [node]
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in parts)
    for file in [*source.glob("*.py"), source / "gui/server.py"]:
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))) if file.stem not in ("acp", "__main__") else ():  # these are not shown in the window
            if isinstance(node, ast.Call):
                name, steps = getattr(node.func, "id", ""), [word.value for word in node.keywords if word.arg == "step"]
                texts = {"require": node.args[1:2], "Problem": node.args[:1], "tool": node.args[:1], "Tool": node.args[1:2]}.get(name, []) + steps
                found |= {re.sub(r"\{\w+\}", "{}", pattern(text)) for text in texts if isinstance(text, (ast.JoinedStr, ast.Constant))}
    return found - {"", "MooHa", "English", "Svenska"}

def test_everything_is_translated():
    swedish = json.loads((source / "gui/sv.json").read_text(encoding="utf-8"))
    # These are put together in ways that the search above does not see.
    others = {"Could not use {}: {}", "Could not start {}: {}", "The check could not run: {}", "The check found errors", "The check passed", "Search for {}",
              "Error from the model server: {}", "Something is wrong with the request.", "{} has stopped. Check that it is installed {}.", "in the sandbox {}", "on the computer", "the folder",
              "No files have been changed, because you can only read them.", "No files have been changed, because you can only read them. If they have to be changed, use delegate to give that to an agent that can."}
    code = {"run python -m pytest*\nwrite src/*\nfetch docs.python.org", "uvx mcp-server-time"}
    wanted = shown_texts() - code | others
    assert wanted == swedish.keys(), (wanted - swedish.keys(), swedish.keys() - wanted)
    assert all(text and text.count("{") == key.count("{}") for key, text in swedish.items())
