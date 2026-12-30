"""CodeMap desktop app: the CodeMap web page in its own window, through pywebview (Windows: Microsoft Edge WebView2,
macOS: the system's WebKit).

The window shows the same server and page as the skill's `codemap.py serve` (iw-code-map/scripts/server.py), started
inside this process on 127.0.0.1. The page's start screen picks a Unity project (native folder dialog through
Api.pick_folder), builds its map and opens it. Maps live where the skill keeps them (codemap.home()), so a map built
here is the one Claude Code / Codex read through the skill, and the other way round.

Dev run (no packaging):  python app/app.py     (needs: pip install pywebview)
Packaged:                CodeMap.exe / CodeMap.app   (build.ps1 / build.sh; Python, .NET and pywebview are inside)
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

if not getattr(sys, "frozen", False):  # dev run: the skill's scripts next to this folder
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "iw-code-map" / "scripts"))

import runtime  # noqa: E402

runtime.hide_console_windows()  # before anything starts git / claude / codemap-cli
runtime.mac_environment(ask_shell=True)

import map_db  # noqa: E402
import server  # noqa: E402
import updater  # noqa: E402  (app/updater.py; packaged next to app.py)

APP_PORT = 8780        # first port tried; a fixed one keeps the page's saved settings (they belong to the address)
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


def message_box(text: str, title: str = "CodeMap") -> None:
    if runtime.MAC:
        script = ("on run a", "display dialog (item 1 of a) with title (item 2 of a) buttons {\"OK\"} default button 1 "
                  "with icon stop", "end run")
        try:
            subprocess.run(["/usr/bin/osascript", *(x for line in script for x in ("-e", line)), text, title],
                           capture_output=True)
        except OSError:
            print(text, file=sys.stderr)
        return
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
            if runtime.MAC:
                subprocess.Popen(["/usr/bin/open", url])
            else:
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


def _catch_the_eye_mac() -> None:
    import AppKit
    from PyObjCTools import AppHelper

    def look():                 # AppKit only on the main thread
        app = AppKit.NSApplication.sharedApplication()
        for w in app.windows():
            if w.isMiniaturized():
                w.deminiaturize_(None)
        if not app.isActive():
            app.requestUserAttention_(AppKit.NSInformationalRequest)    # the Dock icon jumps once

    AppHelper.callAfter(look)


def catch_the_eye() -> None:
    """An AI outside showed something in this window: bring it back if minimised and flash its taskbar button, but
    never take the keyboard away from where the user is typing."""
    if runtime.MAC:
        return _catch_the_eye_mac()
    u = ctypes.windll.user32
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    for f in (u.IsWindowVisible, u.IsIconic, u.GetWindowTextLengthW):
        f.argtypes = [ctypes.c_void_p]
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.GetForegroundWindow.restype = ctypes.c_void_p
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(h, _):
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value == os.getpid() and u.IsWindowVisible(h) and u.GetWindowTextLengthW(h):
            found.append(h)
        return True

    class Flash(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("hwnd", ctypes.c_void_p), ("flags", ctypes.c_uint),
                    ("count", ctypes.c_uint), ("timeout", ctypes.c_uint)]

    u.EnumWindows(each, None)
    for h in found[:1]:
        if u.IsIconic(h):
            u.ShowWindow(h, 4)          # SW_SHOWNOACTIVATE: back to its size, not focused
        if u.GetForegroundWindow() != h:
            u.FlashWindowEx(ctypes.byref(Flash(ctypes.sizeof(Flash), h, 2 | 12, 3, 0)))   # taskbar, until looked at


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
    left = threading.Lock()

    def leave():              # once: stop chats and builds, let go of the map
        if left.acquire(blocking=False):
            server.shutdown()

    def quit_app():           # the update installer takes over: close the window (main() then stops the server)
        if api._window is not None:
            api._window.destroy()
        if runtime.MAC:       # the swap script waits for this process: never keep it waiting
            time.sleep(8)
            leave()
            os._exit(0)

    def busy() -> str:        # work an update would cut short (the page asks before going on)
        rb = server.Handler.rebuilder
        if rb is not None and rb.state in ("building", "waiting"):
            return "Đang dựng bản đồ."
        with server.Handler.live_lock:
            if server.Handler.live_runs:
                return "AI đang trả lời."
        return ""

    installer = None
    if runtime.MAC:
        import mac_update
        installer = mac_update.MacInstaller(runtime.APP_BUNDLE, runtime.app_in_place())
    upd = updater.Updater(updater.read_repo(), runtime.app_version(), quit_app, busy=busy, installer=installer)

    def install(req):
        code, body = upd.install(force=bool(isinstance(req, dict) and req.get("force")))
        return body, code

    server.Handler.app_api = {
        ("GET", "app-update"): lambda q: (upd.info(force=q.get("force") == "1", peek=q.get("peek") == "1"), 200),
        ("POST", "app-update-install"): install,
    }
    server.Handler.on_show = staticmethod(catch_the_eye)
    api._window = webview.create_window("CodeMap", url, js_api=api, width=1440, height=900, min_size=(980, 620),
                                       background_color="#070b14", text_select=True)
    if runtime.MAC:           # page settings: ~/Library/WebKit/<bundle id>; icon: from the .app
        api._window.events.closing += leave     # Cmd+Q ends the process without coming back from start()
        kw = {}
    else:
        storage = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CodeMap" / "webview"
        storage.mkdir(parents=True, exist_ok=True)
        icon = runtime.SKILL_ROOT.parent / "codemap.ico" if runtime.FROZEN else Path(__file__).with_name("codemap.ico")
        kw = {"gui": "edgechromium", "storage_path": str(storage), "icon": str(icon) if icon.is_file() else None}
    try:
        webview.start(private_mode=False, **kw)
    except Exception as ex:  # noqa: BLE001 — on Windows usually WebView2 missing
        if runtime.MAC:
            message_box(f"Không mở được cửa sổ CodeMap.\n\nChi tiết: {type(ex).__name__}: {ex}")
            return 1
        message_box("Không mở được cửa sổ CodeMap. Máy có thể thiếu Microsoft Edge WebView2 Runtime, tải ở:\n"
                    f"{WEBVIEW2_URL}\n\nChi tiết: {type(ex).__name__}: {ex}")
        return 1
    finally:
        leave()
        srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
