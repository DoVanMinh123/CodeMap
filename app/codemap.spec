# PyInstaller spec for the CodeMap app (run through build.ps1 / build.sh, not by hand).
# Two programs sharing one folder:
#   CodeMap.exe      the window (app.py; no console)
#   codemap-cli.exe  the command line + the steps the app runs as processes (cli.py; console)
# Inside _internal/: the skill's web page, chat rules, the indexer's C# sources (their hash keys the build cache, the
# same as the skill's) and the prebuilt self-contained indexer (indexer/CodeMapIndexer.exe).
# macOS: the same as CodeMap.app, both programs in Contents/MacOS; build.sh puts the indexer next to them.
import sys
from pathlib import Path

APP = Path(SPECPATH)
SKILL = APP.parent / "iw-code-map"
SCRIPTS = str(SKILL / "scripts")
BUILD = APP / "build"
MAC = sys.platform == "darwin"

datas = [
    (str(SKILL / "assets" / "web"), "iw-code-map/assets/web"),
    (str(SKILL / "assets" / "codemap-chat"), "iw-code-map/assets/codemap-chat"),
    (str(BUILD / "version.txt"), "."),
    (str(BUILD / "update.json"), "."),          # which GitHub repo the app checks for new versions
]
if not MAC:
    datas += [(str(BUILD / "indexer" / "CodeMapIndexer.exe"), "indexer"), (str(APP / "codemap.ico"), ".")]
datas += [(str(f), "iw-code-map/assets/indexer") for f in sorted((SKILL / "assets" / "indexer").iterdir())
          if f.suffix in (".cs", ".csproj")]

# every skill script (some are imported inside functions)
hidden = sorted(p.stem for p in Path(SCRIPTS).glob("*.py"))
drop = ["tkinter", "unittest", "pydoc_data", "test", "lib2to3"]
exe_info = {} if MAC else {"icon": str(APP / "codemap.ico"), "version": str(BUILD / "file_version.txt")}

a_app = Analysis([str(APP / "app.py")], pathex=[SCRIPTS], datas=datas,
                 hiddenimports=hidden + ["webview", "updater"] + (["mac_update"] if MAC else []),
                 excludes=drop, noarchive=False)
a_cli = Analysis([str(APP / "cli.py")], pathex=[SCRIPTS], hiddenimports=hidden,
                 excludes=drop + ["webview", "clr", "clr_loader", "pythonnet", "bottle"], noarchive=False)

pyz_app = PYZ(a_app.pure)
pyz_cli = PYZ(a_cli.pure)

exe_app = EXE(pyz_app, a_app.scripts, [], exclude_binaries=True, name="CodeMap", console=False, upx=False, **exe_info)
exe_cli = EXE(pyz_cli, a_cli.scripts, [], exclude_binaries=True, name="codemap-cli", console=True, upx=False, **exe_info)

coll = COLLECT(exe_app, a_app.binaries, a_app.datas, exe_cli, a_cli.binaries, a_cli.datas,
               name="CodeMap", upx=False)

if MAC:
    version = (BUILD / "version.txt").read_text(encoding="utf-8")
    why = "CodeMap đọc project Unity bạn chọn để dựng bản đồ. App không sửa file nào."
    BUNDLE(coll, name="CodeMap.app", icon=str(APP / "codemap.icns"), version=version,
           # keep this id: the page's settings and the folder permissions belong to it
           bundle_identifier="app.codemap.desktop",
           info_plist={
               "CFBundleExecutable": "CodeMap",
               "CFBundleVersion": version,
               "LSBackgroundOnly": False,           # PyInstaller sets it because codemap-cli is a console program
               "NSHighResolutionCapable": True,
               "LSMinimumSystemVersion": "14.0",    # what .NET 10 (the C# reader) supports
               "LSApplicationCategoryType": "public.app-category.developer-tools",
               "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},      # the page is http://127.0.0.1
               "NSDocumentsFolderUsageDescription": why,
               "NSDesktopFolderUsageDescription": why,
               "NSDownloadsFolderUsageDescription": why,
               "NSRemovableVolumesUsageDescription": why,
               "NSNetworkVolumesUsageDescription": why,
           })
