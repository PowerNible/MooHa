# Builds the program for the computer it runs on: pyinstaller --noconfirm packaging/mooha.spec
import sys

from PyInstaller.utils.hooks import collect_data_files

analysis = Analysis(["../src/mooha/__main__.py"], pathex=["../src"], datas=[*collect_data_files("mooha"), ("../LICENSE", ".")], hiddenimports=["webview"] * (sys.platform != "linux"))
program = EXE(PYZ(analysis.pure), analysis.scripts, exclude_binaries=True, name="MooHa", console=sys.platform == "linux", icon="mooha.ico")
folder = COLLECT(program, analysis.binaries, analysis.datas, name="MooHa")
if sys.platform == "darwin":
    BUNDLE(folder, name="MooHa.app", icon="mooha.ico", bundle_identifier="com.github.powernible.mooha")
