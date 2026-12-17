"""CodeMap desktop app: the CodeMap web page in its own window (Microsoft Edge WebView2, through pywebview).

The window shows the same server and page as the skill's `codemap.py serve` (iw-code-map/scripts/server.py), started
inside this process on 127.0.0.1. The page's start screen picks a Unity project (native folder dialog through
Api.pick_folder), builds its map and opens it. Maps live where the skill keeps them (codemap.home()), so a map built
here is the one Claude Code / Codex read through the skill, and the other way round.

Dev run (no packaging):  python app/app.py     (needs: pip install pywebview)
Packaged:                CodeMap.exe            (build.ps1; Python, .NET and pywebview are inside)
"""
from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
from pathlib import Path

if not getattr(sys, "frozen", False):  # dev run: the skill's scripts next to this folder
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "iw-code-map" / "scripts"))

import runtime  # noqa: E402

runtime.hide_console_windows()  # before anything starts git / claude / codemap-cli

import map_db  # noqa: E402
import server  # noqa: E402
import updater  # noqa: E402  (app/updater.py; packaged next to app.py)

APP_PORT = 8780        # first port tried; a fixed one keeps the page's saved settings (they belong to the address)
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


def message_box(text: str, title: str = "CodeMap") -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:  # noqa: BLE001
        print(text, file=sys.stderr)


class Api:
    """Called by the page as window.pywebview.api.<name>(…). Only public methods: pywebview hands every public
    attribute to the page, walking into objects (a public Window attribute made it walk the whole UI tree, using
    gigabytes of memory), so the window is kept as _window."""

    def __init__(self):
        self._window = None

    def pick_folder(self, title: str | None = None):
        import webview
        r = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return r[0] if r else None

    def open_url(self, url: str):
        """VS Code links and web pages open outside the app window."""
        if isinstance(url, str) and re.match(r"^(https?|vscode):", url, re.I):
            os.startfile(url)  # noqa: S606 — only http(s) / vscode links from the page


def reopen_last() -> None:
    """Open the project used last time, when its map is ready to show (no wait for a conversion)."""
    for p in server._read_app_settings().get("recent", [])[:1]:
        try:
            proj = Path(p)
            m = server.codemap.map_dir(proj) / "map.json"
            if server.codemap.is_unity(proj) and m.is_file() and map_db.is_fresh(m, map_db.db_path_for(m)):
                server.open_project(proj)
        except Exception:  # noqa: BLE001 — the start screen is shown instead
            pass


def main() -> int:
    try:
        import webview
    except ImportError:
        message_box("Thiếu thư viện pywebview (pip install pywebview).")
        return 1
    srv = server.start_server(APP_PORT, app_mode=True)
    if srv is None:
        message_box(f"Cổng {APP_PORT}–{APP_PORT + 9} đều bận. Tắt bớt các cửa sổ CodeMap đang mở rồi thử lại.")
        return 3
    reopen_last()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    api = Api()

    def quit_app():           # the update installer takes over: close the window (main() then stops the server)
        if api._window is not None:
            api._window.destroy()

    def busy() -> str:        # work an update would cut short (the page asks before going on)
        rb = server.Handler.rebuilder
        if rb is not None and rb.state in ("building", "waiting"):
            return "Đang dựng bản đồ."
        with server.Handler.live_lock:
            if server.Handler.live_runs:
                return "AI đang trả lời."
        return ""

    upd = updater.Updater(updater.read_repo(), runtime.app_version(), quit_app, busy=busy)

    def install(req):
        code, body = upd.install(force=bool(isinstance(req, dict) and req.get("force")))
        return body, code

    server.Handler.app_api = {
        ("GET", "app-update"): lambda q: (upd.info(force=q.get("force") == "1", peek=q.get("peek") == "1"), 200),
        ("POST", "app-update-install"): install,
    }
    api._window = webview.create_window("CodeMap", url, js_api=api, width=1440, height=900, min_size=(980, 620),
                                       background_color="#070b14", text_select=True)
    storage = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CodeMap" / "webview"
    storage.mkdir(parents=True, exist_ok=True)
    icon = runtime.SKILL_ROOT.parent / "codemap.ico" if runtime.FROZEN else Path(__file__).with_name("codemap.ico")
    try:
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage),
                      icon=str(icon) if icon.is_file() else None)
    except Exception as ex:  # noqa: BLE001 — usually WebView2 missing
        message_box("Không mở được cửa sổ CodeMap. Máy có thể thiếu Microsoft Edge WebView2 Runtime, tải ở:\n"
                    f"{WEBVIEW2_URL}\n\nChi tiết: {type(ex).__name__}: {ex}")
        return 1
    finally:
        server.shutdown()
        srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
