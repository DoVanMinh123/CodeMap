"""How an AI outside CodeMap (Claude Code / Codex, through mcp_server.py) reaches the CodeMap window that is open.

Server side: every running CodeMap server (the app, or `codemap.py serve`) writes ~/.iw-code-map-live/<pid>.json with
its port and a random key, and removes it when it quits. POST /api/ui with that key is the only door: a web page
cannot read the file, so it cannot send commands. `HUB` hands a command to the page the user looked at last (the page
keeps one request waiting on /api/ui-next) and waits for the page's answer.
Client side: `windows()` lists the running servers, `ask()` sends one command.
"""
from __future__ import annotations

import http.client
import json
import os
import secrets
import socket
import threading
import time
from pathlib import Path

LIVE_DIR = Path.home() / ".iw-code-map-live"
KEY_HEADER = "X-CodeMap-Key"
KEY = secrets.token_urlsafe(32)
POLL_SECONDS = 25           # a page's waiting request is answered (empty) after this, then it asks again
ANSWER_SECONDS = 12         # how long a command waits for the page to do it


# ---------- server side ------------------------------------------------------------------------------------------
def publish(port: int) -> None:
    try:
        LIVE_DIR.mkdir(exist_ok=True)
        tmp = LIVE_DIR / f"{os.getpid()}.tmp"
        tmp.write_text(json.dumps({"pid": os.getpid(), "port": port, "key": KEY}), encoding="utf-8")
        os.replace(tmp, LIVE_DIR / f"{os.getpid()}.json")
    except OSError:
        pass   # the window works as usual, only an AI outside cannot find it


def unpublish() -> None:
    try:
        (LIVE_DIR / f"{os.getpid()}.json").unlink(missing_ok=True)
    except OSError:
        pass


def key_ok(given: str) -> bool:
    return secrets.compare_digest(given.encode("utf-8"), KEY.encode("utf-8"))


class Hub:
    """Commands on their way to an open page, and the page's answers."""

    def __init__(self):
        self.cond = threading.Condition()
        self.pages: dict[str, dict] = {}     # page id -> {seen, focus, waiting, turn, cmds, sent}
        self.answers: dict[str, dict | None] = {}

    def next(self, page: str, focus: float, seconds: float = POLL_SECONDS, got: list | tuple = ()) -> list[dict]:
        """The page's waiting request: returns its commands as soon as there are any. got = ids of the commands the page
        has received: a page that gets the focus drops its waiting request for a new one, and a command answered to the
        dropped one would be lost (nothing tells the server). What is not in `got` is handed out again."""
        end = time.time() + seconds
        with self.cond:
            p = self.pages.setdefault(page, {"seen": 0.0, "focus": 0.0, "waiting": 0, "turn": 0, "cmds": [], "sent": []})
            again = [c for c in p["sent"] if c["id"] not in got and (c["id"] in self.answers or c["action"] == "reload")]
            p["cmds"], p["sent"] = again + p["cmds"], []
            p["focus"], p["turn"] = focus, p["turn"] + 1
            turn = p["turn"]
            p["waiting"] += 1
            self.cond.notify_all()          # an older request of the same page gives way
            try:
                while not p["cmds"] and p["turn"] == turn and page in self.pages and time.time() < end:
                    self.cond.wait(max(0.05, end - time.time()))
                if p["turn"] != turn:
                    return []
                cmds, p["cmds"] = p["cmds"], []
                p["sent"] = p["sent"] + cmds
                return cmds
            finally:
                p["waiting"] -= 1
                p["seen"] = time.time()

    def bye(self, page: str) -> None:
        with self.cond:
            self.pages.pop(page, None)
            self.cond.notify_all()

    def answer(self, cid: str, result: dict) -> None:
        with self.cond:
            if cid in self.answers:
                self.answers[cid] = result
                self.cond.notify_all()

    def _page(self) -> str | None:
        now = time.time()
        for k in [k for k, p in self.pages.items() if not p["waiting"] and now - p["seen"] > 30]:
            del self.pages[k]
        live = [(p["focus"], k) for k, p in self.pages.items() if p["waiting"] or now - p["seen"] < 5]
        return max(live)[1] if live else None

    def has_page(self) -> bool:
        with self.cond:
            return self._page() is not None

    def ask(self, action: str, args: dict, seconds: float = ANSWER_SECONDS, wait_page: float = 0) -> dict:
        """Let the page the user looked at last do something; its answer, or {ok: False, text: why}."""
        stop = time.time() + wait_page + seconds + 8     # all tries together
        with self.cond:
            while time.time() < stop:
                cid, end = secrets.token_hex(8), time.time() + wait_page
                while (page := self._page()) is None and time.time() < end:
                    self.cond.wait(0.25)
                if page is None:
                    return {"ok": False, "text": "Cửa sổ CodeMap chưa sẵn sàng (trang chưa tải xong hoặc đã đóng)."}
                cmd = {"id": cid, "action": action, "args": args}
                self.pages[page]["cmds"].append(cmd)
                self.answers[cid] = None
                self.cond.notify_all()
                end = time.time() + seconds
                while self.answers[cid] is None and page in self.pages and time.time() < end:
                    self.cond.wait(max(0.05, end - time.time()))
                r, p = self.answers.pop(cid), self.pages.get(page)
                if r is None and p and cmd in p["cmds"]:
                    p["cmds"].remove(cmd)    # never taken: it must not run later, out of the blue
                if r is not None:
                    return r
                if p is not None:
                    break
                wait_page = max(wait_page, 8)   # that page was closed / reloaded meanwhile: the next one does it
        return {"ok": False, "text": "Cửa sổ CodeMap không trả lời kịp. Thử lại sau vài giây."}

    def tell_all(self, action: str, args: dict) -> None:
        """No answer expected (reload after another project was opened)."""
        with self.cond:
            for p in self.pages.values():
                p["cmds"].append({"id": secrets.token_hex(8), "action": action, "args": args})
            self.cond.notify_all()


HUB = Hub()


# ---------- client side (the MCP server's process) -----------------------------------------------------------------
class NotRunning(Exception):
    pass


class NoAnswer(Exception):
    """The window is open but did not answer in time; it may still be doing it."""


def _post(win: dict, body: dict, seconds: float) -> dict:
    con = http.client.HTTPConnection("127.0.0.1", int(win["port"]), timeout=1.0)
    try:
        con.connect()
    except OSError as ex:
        con.close()
        raise NotRunning() from ex
    try:
        con.sock.settimeout(seconds)
        con.request("POST", "/api/ui", json.dumps(body, ensure_ascii=False).encode("utf-8"),
                    {"Content-Type": "application/json", KEY_HEADER: str(win["key"])})
        r = con.getresponse()
        data = json.loads(r.read() or b"{}")
        if r.status == 403 or not isinstance(data, dict):
            raise NotRunning()
        return data
    except socket.timeout as ex:
        raise NoAnswer() from ex
    except (OSError, ValueError, http.client.HTTPException) as ex:
        raise NotRunning() from ex
    finally:
        con.close()


def _alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    k.GetExitCodeProcess.argtypes, k.CloseHandle.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)], [ctypes.c_void_p]
    h = k.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259                    # STILL_ACTIVE


def windows() -> list[dict]:
    """Running CodeMap servers: {pid, port, key, app, project, hasMap, page, version}; the desktop app first."""
    found = []
    try:
        files = sorted(LIVE_DIR.glob("*.json"))
    except OSError:
        return []
    for f in files:
        try:
            win = json.loads(f.read_text(encoding="utf-8"))
            if not _alive(int(win["pid"])):     # killed: asking its port would only cost a second
                f.unlink(missing_ok=True)
                continue
            info = _post(win, {"action": "info"}, 3)
        except (OSError, ValueError, KeyError, TypeError, NoAnswer):
            continue
        except NotRunning:
            try:   # left by a CodeMap that was killed; a young file may belong to one still starting
                if time.time() - f.stat().st_mtime > 60:
                    f.unlink()
            except OSError:
                pass
            continue
        found.append({**win, **info})
    return sorted(found, key=lambda w: not w.get("app"))


def ask(win: dict, action: str, args: dict | None = None, seconds: float = 60) -> dict:
    return _post(win, {"action": action, "args": args or {}}, seconds)
