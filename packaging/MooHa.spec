# Byggs av install.ps1. Sökvägarna räknas från projektmappen.
from pathlib import Path

root = Path(SPECPATH).parent
gui = root / "src" / "mooha" / "gui"

a = Analysis(
    [str(root / "packaging" / "launch.py")],
    pathex=[str(root / "src")],
    datas=[(str(gui / name), "mooha/gui") for name in ("index.html", "style.css", "app.js", "icon.svg")]
    + [(str(root / "agents" / "assistent.toml"), "agents")],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="MooHa",
    icon=str(root / "packaging" / "mooha.ico"),
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MooHa")
