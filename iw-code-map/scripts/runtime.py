"""Where things are when CodeMap runs as the skill (python scripts) or as the packaged app (PyInstaller).

Skill: scripts/ next to assets/; child Python steps run as `python <script>.py …`; the C# indexer is built with
the .NET SDK on first use.
App:   everything sits in the app folder; child steps run as `codemap-cli.exe --run <module> …`; the indexer comes
prebuilt (indexer/CodeMapIndexer.exe, self-contained), so neither Python nor .NET is needed.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
HERE = Path(__file__).resolve().parent
# Root of the skill folder layout (assets/web, assets/codemap-chat, assets/indexer)
SKILL_ROOT = Path(getattr(sys, "_MEIPASS", "")) / "iw-code-map" if FROZEN else HERE.parent
ASSETS = SKILL_ROOT / "assets"
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else None
CLI_EXE = APP_DIR / "codemap-cli.exe" if APP_DIR else None


def app_version() -> str | None:
    """Version of the packaged app (written by app/build.ps1); None for the skill."""
    if not FROZEN:
        return None
    try:
        return (Path(getattr(sys, "_MEIPASS", "")) / "version.txt").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def bundled_indexer() -> Path | None:
    """The prebuilt indexer shipped with the app (None for the skill)."""
    if not FROZEN:
        return None
    p = Path(getattr(sys, "_MEIPASS", "")) / "indexer" / "CodeMapIndexer.exe"
    return p if p.is_file() else None


def py_cmd(module: str, *args: str) -> list[str]:
    """Command line that runs one of the scripts (codemap, unity_wiring, mcp_map, query, server) as a process."""
    if FROZEN:
        return [str(CLI_EXE), "--run", module, *args]
    return [sys.executable, str(HERE / f"{module}.py"), *args]


def cli_text() -> str:
    """How a person types a codemap command on this install (for hints in messages)."""
    if FROZEN:
        return f'"{CLI_EXE}"'
    return f'python "{HERE / "codemap.py"}"'


def hide_console_windows() -> None:
    """App only: the app has no console, so every console child (git, dotnet, claude, codex, codemap-cli) would pop
    up its own black window. Start them all without one."""
    if os.name != "nt" or getattr(subprocess.Popen, "_cm_hidden", False):
        return
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    orig = subprocess.Popen.__init__

    def init(self, *a, **kw):
        kw["creationflags"] = kw.get("creationflags", 0) | flag
        orig(self, *a, **kw)

    subprocess.Popen.__init__ = init
    subprocess.Popen._cm_hidden = True
