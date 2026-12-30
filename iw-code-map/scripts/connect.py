"""Connect CodeMap to Claude Code / Codex: register the MCP server (mcp_server.py) in their user settings, or take it
out again. Only their own commands write those settings (`claude mcp add`, `codex mcp add`); this file only reads them
to know whether CodeMap is there. Nothing is changed until the user presses the button / runs `codemap.py connect`."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import chat
import runtime

NAME = "codemap"
LABELS = {"claude": "Claude Code", "codex": "Codex"}
SECONDS = 60


def command() -> list[str]:
    """What the AI starts: this install's MCP server."""
    if runtime.FROZEN:
        return [str(runtime.CLI_EXE), "mcp"]
    return [sys.executable, str(runtime.HERE / "codemap.py"), "mcp"]


def _exe(engine: str) -> str | None:
    return chat.codex_path() if engine == "codex" else chat.claude_path()


def _entry(engine: str) -> list[str] | None:
    """The registered `codemap` server as a command line; None = not registered."""
    try:
        if engine == "codex":
            try:
                import tomllib   # Python 3.11+
            except ImportError:
                return _codex_get()
            servers = tomllib.loads((chat.codex_home() / "config.toml").read_text(encoding="utf-8")).get("mcp_servers")
        else:
            d = os.environ.get("CLAUDE_CONFIG_DIR")
            servers = json.loads((Path(d or Path.home()) / ".claude.json").read_text(encoding="utf-8")).get("mcpServers")
        e = (servers or {}).get(NAME)
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(e, dict):
        return None
    return [str(e.get("command") or e.get("url") or "?"), *map(str, e.get("args") or [])]


def _codex_get() -> list[str] | None:
    """The same through Codex itself (slower), for a Python without a TOML reader."""
    ok, out = _run("codex", "get", NAME, "--json", tail=20_000) if _exe("codex") else (False, "")
    try:
        t = json.loads(out).get("transport") or {} if ok else {}
    except (ValueError, AttributeError):
        return None
    return [str(t.get("command") or t.get("url") or "?"), *map(str, t.get("args") or [])] if t else None


def _ours(cmd: list[str]) -> bool:
    """A CodeMap MCP server, maybe of another install (moved, or the skill instead of the app)."""
    return cmd[-1:] == ["mcp"] and any(Path(c).name.lower() in ("codemap-cli.exe", "codemap-cli", "codemap.py") for c in cmd)


def _same(a: list[str], b: list[str]) -> bool:
    return [os.path.normcase(os.path.normpath(x)) for x in a] == [os.path.normcase(os.path.normpath(x)) for x in b]


def state(engine: str) -> str:
    """none = the AI is not on this machine · off · on · moved = another CodeMap install · taken = the name is used by
    something that is not CodeMap (never touched)."""
    if not _exe(engine):
        return "none"
    cmd = _entry(engine)
    if cmd is None:
        return "off"
    return "on" if _same(cmd, command()) else "moved" if _ours(cmd) else "taken"


def status() -> list[dict]:
    return [{"id": e, "label": LABELS[e], "state": state(e)} for e in chat.ENGINES]


def _run(engine: str, *args: str, tail: int = 400) -> tuple[bool, str]:
    try:
        r = subprocess.run([_exe(engine), "mcp", *args], capture_output=True, encoding="utf-8", errors="replace",
                           timeout=SECONDS, stdin=subprocess.DEVNULL, cwd=str(Path.home()),
                           env={k: v for k, v in os.environ.items() if k not in chat.DROP_ENV},
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as ex:
        return False, f"{type(ex).__name__}: {ex}"
    text = ((r.stderr or "").strip() or (r.stdout or "").strip())[-tail:]
    return r.returncode == 0, text


def _remove(engine: str) -> tuple[bool, str]:
    return _run(engine, "remove", *(["--scope", "user"] if engine == "claude" else []), NAME)


def switch(engine: str, on: bool) -> tuple[bool, str]:
    """Connect or disconnect one AI → (done, message for the user)."""
    if engine not in LABELS:
        return False, "Chỉ nối được với Claude Code hoặc Codex."
    name, st = LABELS[engine], state(engine)
    if st == "none":
        return False, f"Máy này chưa có {name}."
    if st == "taken":
        return False, (f"{name} đã có một MCP khác tên '{NAME}' (không phải CodeMap) nên không đụng vào. "
                       f"Gỡ nó bằng `{engine} mcp remove {NAME}` rồi thử lại.")
    if on and not runtime.app_in_place():
        return False, "Kéo CodeMap vào thư mục Applications, mở lại từ đó rồi bấm Kết nối."
    if on and st == "on":
        return True, f"{name} đã nối sẵn."
    if not on and st == "off":
        return True, f"{name} chưa nối, không có gì để gỡ."
    out = ""
    if st != "off":
        ok, out = _remove(engine)
        if not ok:
            return False, f"Chưa gỡ được khỏi {name}: {out}"
    if on:
        ok, out = _run(engine, "add", *(["--scope", "user"] if engine == "claude" else []), NAME, "--", *command())
    want = "on" if on else "off"
    if state(engine) != want:
        return False, f"Chưa {'nối' if on else 'gỡ'} được {name}: {out or 'không rõ lý do'}"
    if on:
        return True, f"Đã nối {name}. Mở phiên {name} mới là dùng được."
    return True, f"Đã gỡ khỏi {name}."


def main(what: str, off: bool) -> int:
    """codemap.py connect [claude|codex|all] [--off]"""
    bad = 0
    if what:
        for e in (chat.ENGINES if what == "all" else [what]):
            st = state(e)
            if what == "all" and (st == "none" or (off and st != "on")):
                continue          # "all --off" (also run by the app's uninstaller) takes out only this install
            ok, text = switch(e, not off)
            print(("✓ " if ok else "✗ ") + text)
            bad += not ok
    words = {"none": "không có trên máy", "off": "chưa nối", "on": "đã nối", "taken": "tên codemap đang do MCP khác dùng",
             "moved": "đang nối tới một bản CodeMap khác (chạy lại lệnh connect để nối bản này)"}
    for s in status():
        print(f"{s['label']}: {words[s['state']]}")
    if not what:
        print(f"\nNối: {runtime.cli_text()} connect claude   (hoặc codex, all; thêm --off để gỡ)")
    print("AI khác hỗ trợ MCP: khai báo server stdio với lệnh\n  " + (subprocess.list2cmdline if os.name == "nt" else shlex.join)(command()))
    return 1 if bad else 0
