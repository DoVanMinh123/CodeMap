# PyInstaller spec for the CodeMap app (run through build.ps1, not by hand).
# One folder, two programs sharing it:
#   CodeMap.exe      the window (app.py; no console)
#   codemap-cli.exe  the command line + the steps the app runs as processes (cli.py; console)
# Inside _internal/: the skill's web page, chat rules, the indexer's C# sources (their hash keys the build cache, the
# same as the skill's) and the prebuilt self-contained indexer (indexer/CodeMapIndexer.exe).
from pathlib import Path

APP = Path(SPECPATH)
SKILL = APP.parent / "iw-code-map"
SCRIPTS = str(SKILL / "scripts")
BUILD = APP / "build"

datas = [
    (str(SKILL / "assets" / "web"), "iw-code-map/assets/web"),
    (str(SKILL / "assets" / "codemap-chat"), "iw-code-map/assets/codemap-chat"),
    (str(BUILD / "indexer" / "CodeMapIndexer.exe"), "indexer"),
    (str(BUILD / "version.txt"), "."),
    (str(BUILD / "update.json"), "."),          # which GitHub repo the app checks for new versions
    (str(APP / "codemap.ico"), "."),
]
datas += [(str(f), "iw-code-map/assets/indexer") for f in sorted((SKILL / "assets" / "indexer").iterdir())
          if f.suffix in (".cs", ".csproj")]

# every skill script (some are imported inside functions)
hidden = sorted(p.stem for p in Path(SCRIPTS).glob("*.py"))
drop = ["tkinter", "unittest", "pydoc_data", "test", "lib2to3"]

a_app = Analysis([str(APP / "app.py")], pathex=[SCRIPTS], datas=datas, hiddenimports=hidden + ["webview", "updater"],
                 excludes=drop, noarchive=False)
a_cli = Analysis([str(APP / "cli.py")], pathex=[SCRIPTS], hiddenimports=hidden,
                 excludes=drop + ["webview", "clr", "clr_loader", "pythonnet", "bottle"], noarchive=False)

pyz_app = PYZ(a_app.pure)
pyz_cli = PYZ(a_cli.pure)

exe_app = EXE(pyz_app, a_app.scripts, [], exclude_binaries=True, name="CodeMap", console=False,
              icon=str(APP / "codemap.ico"), version=str(BUILD / "file_version.txt"), upx=False)
exe_cli = EXE(pyz_cli, a_cli.scripts, [], exclude_binaries=True, name="codemap-cli", console=True,
              icon=str(APP / "codemap.ico"), version=str(BUILD / "file_version.txt"), upx=False)

coll = COLLECT(exe_app, a_app.binaries, a_app.datas, exe_cli, a_cli.binaries, a_cli.datas,
               name="CodeMap", upx=False)
