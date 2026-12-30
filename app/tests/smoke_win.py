"""Does the Windows installer work: install, update over a running app, uninstall? GitHub Actions runs it after build.ps1.

    python app/tests/smoke_win.py 1.2.3

It installs and removes CodeMap for the current user, so it refuses to run anywhere but on a throw-away build machine.
"""
from __future__ import annotations

import ctypes
import http.client
import json
import os
import subprocess
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
HOME, LOCAL = Path.home(), Path(os.environ.get("LOCALAPPDATA", ""))
INSTALLED = LOCAL / "Programs" / "CodeMap"
LIVE = HOME / ".iw-code-map-live"
failed: list[str] = []


def check(ok, what: str, more: str = "") -> bool:
    print(("✓ " if ok else "✗ ") + what + (f"\n    {more.strip()[-3200:]}" if more and not ok else ""), flush=True)
    if not ok:
        failed.append(what)
    return bool(ok)


def setup(exe: Path) -> tuple[int, str]:
    """As updater.py starts it → (exit code, end of Setup's log)."""
    log = Path(os.environ.get("RUNNER_TEMP", ".")) / "codemap-setup.log"
    cmd = [str(exe), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", f"/LOG={log}"]
    try:
        rc = subprocess.run(cmd, timeout=180).returncode
    except subprocess.TimeoutExpired:
        rc = -1
    return rc, log.read_text(encoding="utf-8", errors="replace")[-3000:] if log.is_file() else ""


def window(not_pid: int = 0, seconds: int = 90) -> dict:
    """The app that Setup opened, once its page has loaded: {pid, port, key, page}."""
    end, win = time.time() + seconds, {}
    while time.time() < end:
        for f in LIVE.glob("*.json"):
            try:
                w = json.loads(f.read_text(encoding="utf-8"))
                if w["pid"] == not_pid:
                    continue
                con = http.client.HTTPConnection("127.0.0.1", w["port"], timeout=5)
                con.request("POST", "/api/ui", '{"action": "info"}', {"Content-Type": "application/json", "X-CodeMap-Key": w["key"]})
                win = {**json.loads(con.getresponse().read()), **w}
                con.close()
                if win.get("page"):
                    return win
            except (OSError, ValueError, KeyError):
                pass
        time.sleep(0.5)
    return win


def follows_links(pid: int) -> bool:
    """False when the process has RedirectionGuard on (it cannot open programs behind folder links, e.g. Codex)."""
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    flags = ctypes.c_uint()
    h = ctypes.c_void_p(k.OpenProcess(0x0400, False, pid))
    return bool(k.GetProcessMitigationPolicy(h, 16, ctypes.byref(flags), 4)) and not flags.value & 1


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        print("Bài này cài và gỡ CodeMap thật: chỉ chạy trên máy build của GitHub Actions.")
        return 2
    exe = APP / "dist" / f"CodeMap-Setup-{sys.argv[1]}.exe"
    cli = INSTALLED / "codemap-cli.exe"
    desktop = LOCAL / "Claude-3p" / "claude_desktop_config.json"
    desktop.parent.mkdir(parents=True, exist_ok=True)
    other = {"mcpServers": {"khac": {"command": "npx", "args": ["x"]}}, "deploymentMode": "3p"}
    desktop.write_text(json.dumps(other), encoding="utf-8")

    rc, log = setup(exe)
    check(rc == 0 and cli.is_file(), "cài lần đầu", f"mã {rc}\n{log}")
    first = window()
    check(first.get("app"), "bộ cài mở app", str(first))
    check(first.get("page"), "cửa sổ tải xong trang", str(first))
    if not first:
        return 1
    check(follows_links(first["pid"]), "app không bị chặn lối tắt thư mục (thấy được Codex)")

    r = subprocess.run([str(cli), "connect", "claude"], capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    entry = json.loads(desktop.read_text(encoding="utf-8"))["mcpServers"].get("codemap")
    check(r.returncode == 0 and entry == {"command": str(cli), "args": ["mcp"]}, "nối vào app Claude", r.stdout + r.stderr)

    # An AI keeps the MCP server running during its whole session, and it holds the program file. Without a window, as
    # Claude Code / Codex start it: Setup ends console programs with Ctrl+C, which reaches everything in their console.
    mcp = subprocess.Popen([str(cli), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    mcp.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n')
    mcp.stdin.flush()
    check(b"serverInfo" in mcp.stdout.readline(), "MCP trả lời")
    rc, log = setup(exe)
    check(rc == 0, "cập nhật khi app và MCP đang chạy", f"mã {rc}\n{log}")
    second = window(not_pid=first["pid"])
    check(second.get("page"), "app mở lại sau khi cập nhật", str(second))
    try:
        mcp.wait(5)
    except subprocess.TimeoutExpired:
        pass
    check(mcp.poll() is not None, "MCP của bản cũ đã tắt")

    subprocess.run(["taskkill", "/F", "/T", "/PID", str(second.get("pid", 0))], capture_output=True)
    rc = subprocess.run([str(INSTALLED / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=240).returncode
    end = time.time() + 30                # the uninstaller finishes from a copy of itself
    while cli.exists() and time.time() < end:
        time.sleep(0.5)
    check(rc == 0 and not cli.exists(), "gỡ cài", f"mã {rc}")
    check(json.loads(desktop.read_text(encoding="utf-8")) == other, "gỡ cài thì bỏ luôn kết nối, giữ MCP khác",
          desktop.read_text(encoding="utf-8"))
    print(f"\n{'ĐẠT' if not failed else 'LỖI: ' + '; '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
