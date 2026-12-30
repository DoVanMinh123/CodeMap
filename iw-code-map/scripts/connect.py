"""Connect CodeMap to Claude Code / Codex: register the MCP server (mcp_server.py) in their user settings, or take it
out again. Nothing is changed until the user presses the button / runs `codemap.py connect`.

Where the entry goes:
  Codex         ~/.codex/config.toml, by `codex mcp add`
  Claude Code   ~/.claude.json, by `claude mcp add` (terminal, VS Code, the usual desktop app)
                + the desktop app that runs on a company gateway ("3P"): its own claude_desktop_config.json. With
                servers managed by the company, that app keeps the ones of ~/.claude.json out of its sessions, while
                servers users add in its own file load. Both entries have one name, so an app that reads both has one."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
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
    return _line(e)


def _line(e: dict) -> list[str]:
    args = e.get("args")
    return [str(e.get("command") or e.get("url") or "?"), *map(str, args if isinstance(args, list) else [])]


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


# ---------- the Claude desktop app on a company gateway ----------------------------------------------------------------
def desktop_files() -> list[Path]:
    """Its claude_desktop_config.json; the app makes this file at its first start, so no file = not used here. From the
    Microsoft Store kind of install, the folder may sit inside the app's package instead."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        dirs = [base / "Claude-3p", *base.glob("Packages/Claude_*/LocalCache/Local/Claude-3p")]
    elif runtime.MAC:
        dirs = [Path.home() / "Library" / "Application Support" / "Claude-3p"]
    else:
        return []
    return [f for d in dirs if (f := d / "claude_desktop_config.json").is_file()]


def _read_desktop(f: Path) -> dict:
    """ValueError when it is not what the app writes: then it is left alone."""
    d = json.loads(f.read_text(encoding="utf-8-sig"))
    if not isinstance(d, dict) or not isinstance(d.get("mcpServers", {}), dict):
        raise ValueError("không đúng dạng")
    return d


def _desktop_entry(f: Path) -> list[str] | None:
    try:
        e = _read_desktop(f).get("mcpServers", {}).get(NAME)
    except (OSError, ValueError):
        return None
    return _line(e) if isinstance(e, dict) else None


def _write_desktop(f: Path, on: bool) -> str:
    """Put our entry in / take it out, everything else as it was → "" or why not. The app itself reads the file again
    before it saves its settings, so the entry stays also when the app is open."""
    f = Path(os.path.realpath(f))
    try:
        d = _read_desktop(f)
        servers = d.setdefault("mcpServers", {})
        if on:
            cmd = command()
            servers[NAME] = {"command": cmd[0], "args": cmd[1:]}
        else:
            servers.pop(NAME, None)
        shutil.copy2(f, f.with_name(f.name + ".codemap-bak"))
        tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            shutil.copymode(f, tmp)
            for left in range(4, -1, -1):
                try:
                    os.replace(tmp, f)
                    break
                except PermissionError:      # the app is reading it right now
                    if not left:
                        raise
                    time.sleep(0.3)
        finally:
            tmp.unlink(missing_ok=True)
    except (OSError, ValueError) as ex:
        return f"không ghi được {f} ({ex})"
    return ""


# ---------- state ------------------------------------------------------------------------------------------------------
def _one(cmd: list[str] | None) -> str:
    return "off" if cmd is None else "on" if _same(cmd, command()) else "moved" if _ours(cmd) else "taken"


def _places(engine: str) -> dict:
    """{place: off | on | moved | taken}; place = "cli" (the AI's own command writes it) or a desktop_files() path."""
    out = {"cli": _one(_entry(engine))} if _exe(engine) else {}
    if engine == "claude":
        out.update({f: _one(_desktop_entry(f)) for f in desktop_files()})
    return out


def state(engine: str) -> str:
    """none = the AI is not on this machine · off · on · half = in one place, missing in the other · moved = another
    CodeMap install · taken = the name is used by something that is not CodeMap (never touched)."""
    got = set(_places(engine).values())
    if not got:
        return "none"
    for s in ("taken", "moved"):
        if s in got:
            return s
    return got.pop() if len(got) == 1 else "half"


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


def switch(engine: str, on: bool, only_this: bool = False) -> tuple[bool, str]:
    """Connect or disconnect one AI → (done, message for the user). only_this: take out entries of this install only."""
    if engine not in LABELS:
        return False, "Chỉ nối được với Claude Code hoặc Codex."
    name, places = LABELS[engine], _places(engine)
    if not places:
        return False, f"Máy này chưa có {name}."
    taken = [p for p, s in places.items() if s == "taken"]
    if taken and not only_this:
        how = f"bằng `{engine} mcp remove {NAME}`" if taken[0] == "cli" else f"trong {taken[0]}"
        return False, f"{name} đã có một MCP khác tên '{NAME}' (không phải CodeMap) nên không đụng vào. Gỡ nó {how} rồi thử lại."
    if on and not runtime.app_in_place():
        return False, "Kéo CodeMap vào thư mục Applications, mở lại từ đó rồi bấm Kết nối."
    if on:
        todo = [p for p, s in places.items() if s != "on"]
    else:
        todo = [p for p, s in places.items() if s == "on" or (s == "moved" and not only_this)]
    if not todo:
        return True, f"{name} đã nối sẵn." if on else f"{name} chưa nối, không có gì để gỡ."
    bad = []
    for p in todo:
        if p != "cli":
            why = _write_desktop(p, on)
        else:
            ok, why = _remove(engine) if places[p] != "off" else (True, "")
            if ok and on:
                ok, why = _run(engine, "add", *(["--scope", "user"] if engine == "claude" else []), NAME, "--", *command())
            now = _one(_entry(engine))      # what counts is what is written there now
            why = "" if now == ("on" if on else "off") else why or "không rõ lý do"
        if why:
            bad.append(why)
    if bad:
        return False, f"Chưa {'nối' if on else 'gỡ'} được {name}: " + "; ".join(bad)
    desktop = any(p != "cli" for p in todo)
    quit_first = "Thoát hẳn app Claude (cả biểu tượng cạnh đồng hồ) rồi mở lại" if os.name == "nt" else "Thoát hẳn app Claude (Cmd+Q) rồi mở lại"
    if on:
        return True, f"Đã nối {name}. " + (f"{quit_first} là dùng được." if desktop else f"Mở phiên {name} mới là dùng được.")
    return True, f"Đã gỡ khỏi {name}." + (f" {quit_first} để bỏ hẳn." if desktop else "")


def main(what: str, off: bool) -> int:
    """codemap.py connect [claude|codex|all] [--off]"""
    bad = 0
    if what:
        for e in (chat.ENGINES if what == "all" else [what]):
            mine = what == "all" and off     # also run by the app's uninstaller: takes out only this install
            if what == "all" and (state(e) == "none" or (off and "on" not in _places(e).values())):
                continue
            ok, text = switch(e, not off, only_this=mine)
            print(("✓ " if ok else "✗ ") + text)
            bad += not ok
    words = {"none": "không có trên máy", "off": "chưa nối", "on": "đã nối", "half": "mới nối một phần (chạy lại lệnh connect để nối cả app Claude)", "taken": "tên codemap đang do MCP khác dùng",
             "moved": "đang nối tới một bản CodeMap khác (chạy lại lệnh connect để nối bản này)"}
    for s in status():
        print(f"{s['label']}: {words[s['state']]}")
    if not what:
        print(f"\nNối: {runtime.cli_text()} connect claude   (hoặc codex, all; thêm --off để gỡ)")
    print("AI khác hỗ trợ MCP: khai báo server stdio với lệnh\n  " + (subprocess.list2cmdline if os.name == "nt" else shlex.join)(command()))
    return 1 if bad else 0
