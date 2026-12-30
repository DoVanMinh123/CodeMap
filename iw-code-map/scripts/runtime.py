"""Where things are when CodeMap runs as the skill (python scripts) or as the packaged app (PyInstaller).

Skill: scripts/ next to assets/; child Python steps run as `python <script>.py …`; the C# indexer is built with
the .NET SDK on first use.
App:   everything sits in the app folder; child steps run as `codemap-cli.exe --run <module> …`; the indexer comes
prebuilt (indexer/CodeMapIndexer.exe, self-contained), so neither Python nor .NET is needed.
macOS: the same inside CodeMap.app; the programs (CodeMap, codemap-cli, CodeMapIndexer) sit in Contents/MacOS.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
HERE = Path(__file__).resolve().parent
# Root of the skill folder layout (assets/web, assets/codemap-chat, assets/indexer)
SKILL_ROOT = Path(getattr(sys, "_MEIPASS", "")) / "iw-code-map" if FROZEN else HERE.parent
ASSETS = SKILL_ROOT / "assets"
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else None
MAC = sys.platform == "darwin"
_EXE = ".exe" if os.name == "nt" else ""
CLI_EXE = APP_DIR / f"codemap-cli{_EXE}" if APP_DIR else None
APP_EXE = APP_DIR / f"CodeMap{_EXE}" if APP_DIR else None
APP_BUNDLE = next((d for d in APP_DIR.parents if d.suffix == ".app"), None) if APP_DIR and MAC else None


def app_version() -> str | None:
    """Version of the packaged app (written by app/build.ps1 / build.sh); None for the skill."""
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
    # macOS: next to the other programs, the only place where a program inside a .app is signed as a program
    p = APP_DIR / "CodeMapIndexer" if MAC else Path(getattr(sys, "_MEIPASS", "")) / "indexer" / f"CodeMapIndexer{_EXE}"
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


# ---------- child processes ----------------------------------------------------------------------------------------
def own_group() -> dict:
    """Popen arguments for a child that kill_tree() must be able to stop with everything it starts, and that does not
    end with the terminal / AI session it was started from (macOS, Linux; Windows needs nothing)."""
    return {} if os.name == "nt" else {"start_new_session": True}


def kill_tree(proc: subprocess.Popen | None) -> None:
    """Stop a process and everything it started: `claude` / `codex` may be a wrapper around node, a chat starts the MCP
    server, a build runs the indexer and the wiring step. Start it with own_group()."""
    if not proc or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        elif os.getpgid(proc.pid) == proc.pid:      # never our own group
            os.killpg(proc.pid, signal.SIGKILL)
        if proc.poll() is None:
            proc.kill()
    except (OSError, subprocess.TimeoutExpired):
        pass


# ---------- macOS: what a program opened from Finder misses ----------------------------------------------------------
# Finder / the Dock start an app with PATH=/usr/bin:/bin:/usr/sbin:/sbin and nothing from ~/.zshrc, so git from
# Homebrew, `claude` and `codex` would look "not installed".
_MAC_BINS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.claude/local", "~/.npm-global/bin",
             "~/.volta/bin", "~/.bun/bin", "/usr/local/share/dotnet")
_FROM_SHELL = re.compile(r"^((?:ANTHROPIC|CLAUDE|OPENAI|CODEX)_\w+|(?:https?|no|all)_proxy)$", re.I)
_shell_asked: threading.Thread | None = None


def _first_in_path(dirs) -> None:
    have = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    new = [d for d in dict.fromkeys(os.path.expanduser(x) for x in dirs) if d and os.path.isdir(d)]
    os.environ["PATH"] = os.pathsep.join(new + [d for d in have if d not in new])


def _ask_shell() -> None:
    """PATH and the AI / proxy settings of the user's login shell (nvm and the like only exist there)."""
    mark = "__codemap_env__"
    try:
        r = subprocess.run([os.environ.get("SHELL") or "/bin/zsh", "-ilc", f"echo {mark}; /usr/bin/env"], timeout=10,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", **own_group())
    except (OSError, subprocess.TimeoutExpired):
        return
    for line in r.stdout.partition(mark)[2].splitlines():
        name, eq, value = line.partition("=")
        if eq and name == "PATH":
            _first_in_path(value.split(os.pathsep))
        elif eq and _FROM_SHELL.match(name):
            os.environ.setdefault(name, value)


def mac_environment(ask_shell: bool = False) -> None:
    """Packaged macOS app only. ask_shell: also read the login shell's settings, in the background (0.2 - 2 s)."""
    global _shell_asked
    if not (MAC and FROZEN):
        return
    _first_in_path([*os.environ.get("PATH", "").split(os.pathsep), *_MAC_BINS])
    if ask_shell and _shell_asked is None:
        _shell_asked = threading.Thread(target=_ask_shell, daemon=True)
        _shell_asked.start()


def which(name: str) -> str | None:
    """shutil.which, but a program not found yet is looked for again once the login shell has answered."""
    p = shutil.which(name)
    if p is None and _shell_asked is not None and _shell_asked.is_alive():
        _shell_asked.join(11)
        p = shutil.which(name)
    return p


def has_git() -> bool:
    """macOS always has /usr/bin/git, but without the Command Line Tools it only offers to install them."""
    g = which("git")
    if MAC and g == "/usr/bin/git":
        try:
            return subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, timeout=10).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    return bool(g)


def app_in_place() -> bool:
    """False when CodeMap.app runs from the .dmg, or from the read-only copy macOS makes of an app opened in Downloads:
    its path is gone after it quits, so nothing may be registered there and it cannot be updated."""
    if APP_BUNDLE is None:
        return True
    try:
        return not os.statvfs(APP_BUNDLE).f_flag & os.ST_RDONLY
    except OSError:
        return True
