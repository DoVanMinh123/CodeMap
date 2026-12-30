"""CodeMap's MCP server for Claude Code, Codex or any other MCP client on this machine (`codemap.py mcp`; the app:
`codemap-cli.exe mcp`). connect.py registers it.

  map_*   the map tools of the web chat (mcp_map.py), for the project of the folder the AI works in
          + map_projects, map_status, map_build
  app_*   the open CodeMap window (app_link.py): show something there, read what the user is looking at, open it

The AI keeps this process for its whole session, so a map file is only held during a call: Windows would otherwise
refuse to replace it and "Dựng lại" in the app would wait forever. Never writes to the Unity project.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import app_link
import codemap
import map_db
import map_text
import mcp_map
import mcp_rpc
import runtime
import server

BUILD_WAIT = 45      # seconds map_build waits before answering "still building" (Codex gives up a call at 60 s)
APP_START = 25       # seconds app_open waits for the window
LOOK = {"readOnlyHint": True, "openWorldHint": False}
DO = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
PROJECT = {"type": "string", "description": "Project khác project của thư mục đang làm việc: tên hoặc đường dẫn. "
                                            "Thường bỏ trống."}

INSTRUCTIONS = """CodeMap: bản đồ code của project Unity (class, hàm, field, prefab, scene và dây Inspector / Animation Event nối chúng).
Dùng map_* TRƯỚC grep khi hỏi: ai gọi / dùng cái này, sửa nó ảnh hưởng tới đâu, bấm gì thì chạy tới đây, prefab nào gắn script, review thay đổi git. Bản đồ chỉ ra file:dòng; muốn biết code làm gì thì mở file đọc.
Bắt đầu bằng map_search (hoặc đưa thẳng tên như ScoreManager.AddScore vào id). Review thay đổi: map_changes rồi map_diff.
Bản đồ không thấy: reflection, key Addressables, chuỗi ghép lúc chạy. "Không ai dùng" là theo bản đồ, không phải chắc chắn.
Kết quả có dòng "⚠ Bản đồ cũ" và câu hỏi đụng tới file đó: gọi map_build rồi tra lại.
app_*: người dùng nói "cái này", "nút đang chọn" thì gọi app_state để biết họ đang xem gì trong CodeMap; khi họ muốn xem tận mắt thì gọi app_show. Không tự đưa màn hình của họ đi chỗ khác khi họ không nhờ."""

OWN_TOOLS = [
    {"name": "map_projects", "annotations": LOOK,
     "description": "Các project Unity CodeMap biết trên máy này: đã có bản đồ chưa, dựng lúc nào, cái nào là của thư mục "
                    "đang làm việc, cái nào đang mở trong app.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "map_status", "annotations": LOOK,
     "description": "Bản đồ của project: dựng lúc nào, bao nhiêu file code / asset sửa sau đó, có đang dựng không.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT}}},
    {"name": "map_build", "annotations": DO,
     "description": "Dựng hoặc dựng lại bản đồ từ code hiện tại (chỉ đọc project). Không có gì đổi thì xong ngay, có đổi "
                    "khoảng 10–30 giây, lần đầu 1–2 phút. Lâu quá thì trả về 'đang dựng': gọi map_status để biết khi xong.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT}}},
    {"name": "app_state", "annotations": LOOK,
     "description": "Người dùng đang xem gì trong cửa sổ CodeMap: project, chế độ, nút đang chọn (id, file:dòng), file đang "
                    "mở. Dùng khi họ nói 'cái này', 'class đang chọn'.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "app_show", "annotations": DO,
     "description": "Cho người dùng xem trên cửa sổ CodeMap đang mở. Đưa id (hoặc tên) và view: overview = bay tới nó trên "
                    "bản đồ cả project (mặc định), around = sơ đồ ai dùng nó / nó dùng gì, usages = code các chỗ dùng nó, "
                    "code = mở code của nó. Hoặc đưa file + line để mở đúng dòng. Chỉ gọi khi họ muốn xem trên màn hình.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string"}, "view": {"type": "string", "enum": ["overview", "around", "usages", "code"]},
         "file": {"type": "string", "description": "đường dẫn từ gốc repo"}, "line": {"type": "integer", "minimum": 1},
         "project": PROJECT}}},
    {"name": "app_open", "annotations": DO,
     "description": "Mở cửa sổ CodeMap với project này (hoặc chuyển cửa sổ đang mở sang project này). Chỉ gọi khi người "
                    "dùng muốn, hoặc sau khi app_show báo app chưa mở / đang mở project khác và họ đồng ý.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT}}},
]


class Say(Exception):
    """A plain message for the AI instead of a result."""


# The Claude desktop app starts one server for all its sessions, in a folder of its own: "leave it empty" would then
# answer about whatever project the CodeMap window shows.
PROJECT_LOST = {"type": "string", "description": "LUÔN đưa: đường dẫn thư mục bạn đang làm việc (hoặc tên project). "
                                                 "Server này không biết bạn đang ở thư mục nào."}


def tools(lost: bool = False) -> list[dict]:
    out = []
    for t in mcp_map.TOOLS + mcp_map.GIT_TOOLS:
        schema = {**t["inputSchema"], "properties": {**t["inputSchema"]["properties"], "project": PROJECT}}
        out.append({**t, "inputSchema": schema, "annotations": LOOK})
    out += OWN_TOOLS
    if lost:
        out = [{**t, "inputSchema": {**t["inputSchema"], "properties": {**t["inputSchema"]["properties"], "project": PROJECT_LOST}}}
               if "project" in t["inputSchema"].get("properties", {}) else t for t in out]
    return out


# ---------- which project ------------------------------------------------------------------------------------------
def _key(p) -> str:
    return os.path.normcase(str(p))


def project_around(here: Path) -> Path | None:
    """The Unity project a folder belongs to: the folder or one above it, else one inside its repo / inside it."""
    here = here.resolve()
    for d in (here, *here.parents):
        if codemap.is_unity(d):
            return d
    for d in (here, *here.parents):
        if (d / ".git").exists():
            return codemap.find_project(str(d))
    if here == Path(here.anchor) or here == Path.home().resolve():
        return None   # a whole drive / the user's folder: whatever is found in there would be a guess
    return codemap.find_project(str(here))


def known_projects() -> dict[str, tuple[Path, str | None]]:
    """{key: (Unity folder, map build time or None)}: opened in the app before, or with a map."""
    out: dict[str, tuple[Path, str | None]] = {}
    for p in server._read_app_settings().get("recent", []):
        if isinstance(p, str) and codemap.is_unity(Path(p)):
            info = codemap.map_info(Path(p))
            out[_key(p)] = (Path(p), info["generated"] if info else None)
    for d in codemap._maps_in(codemap.home()):
        proj, gen = server._map_head(d / "map.json")
        if proj and codemap.is_unity(Path(proj)):
            out.setdefault(_key(Path(proj)), (Path(proj), gen))
    return out


class Session:
    def __init__(self, project: str | None):
        self.fixed = project
        self.who = "AI"
        self.lock = threading.Lock()
        self.stores: dict[str, tuple[tuple, server.Store]] = {}
        self.builds: dict[str, dict] = {}

    def client(self, info: dict):
        self.who = str(info.get("title") or info.get("name") or "AI")[:40]

    # ---- project and map
    def here(self) -> Path | None:
        """The project of the folder the AI was started in (both Claude Code and Codex start us there)."""
        if self.fixed:
            return codemap.find_project(self.fixed)
        return project_around(Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()))

    def project(self, arg, notes: list[str]) -> Path:
        arg = str(arg or "").strip()
        if arg:
            if (any(c in arg for c in "/\\:") or arg == ".") and Path(arg).is_dir():
                p = project_around(Path(arg))
                if p:
                    return p
            hits = [p for p, _ in known_projects().values()
                    if arg.lower() in (p.name.lower(), p.parent.name.lower())]
            if len(hits) == 1:
                return hits[0]
            why = "Có nhiều project tên" if hits else "Không thấy project Unity"
            raise Say(f"{why} '{arg}'.\n{self.projects_text()}")
        p = self.here()
        if p:
            return p
        open_now = {_key(w["project"]): Path(w["project"]) for w in app_link.windows() if w.get("project")}
        if len(open_now) == 1:
            p = next(iter(open_now.values()))
            notes.append(f"(thư mục đang làm việc không có project Unity → lấy project đang mở trong CodeMap: {p})")
            return p
        raise Say("Thư mục đang làm việc không có project Unity. Đưa project = tên hoặc đường dẫn.\n" + self.projects_text())

    def store(self, p: Path, notes: list[str]) -> server.Store:
        m = codemap.map_dir(p) / "map.json"
        if not m.is_file():
            raise Say(f"Project {p.name} chưa có bản đồ. Gọi map_build để dựng (lần đầu 1–2 phút).")
        db = map_db.db_path_for(m)
        with self.lock:
            if not map_db.is_fresh(m, db):
                # an open window loads a new map by itself within seconds; replacing the file under it is its job
                shown = db.is_file() and any(w.get("project") and _key(w["project"]) == _key(p) for w in app_link.windows())
                if not shown:
                    try:
                        map_db.ensure(m, None, False, log=lambda *_: None)
                    except PermissionError:
                        if not db.is_file():
                            raise
                        shown = True
                if shown:
                    notes.append("(bản đồ mới vừa dựng đang được nạp, kết quả dưới đây còn theo bản trước; vài giây nữa tra lại)")
            st = db.stat()
            stamp = (st.st_mtime_ns, st.st_size)
            hit = self.stores.get(_key(db))
            if hit and hit[0] == stamp:
                return hit[1]
            s = server.Store(db)
            self.stores[_key(db)] = (stamp, s)
            return s

    # ---- one call
    def call(self, name: str, args: dict) -> tuple[str, bool]:
        notes: list[str] = []
        try:
            own = getattr(self, "do_" + name, None)
            text, bad = own(args, notes) if own else mcp_map.call(self.store(self.project(args.get("project"), notes), notes),
                                                                  name, args)
        except Say as ex:
            text, bad = str(ex), True
        finally:
            server.release_thread_connection()   # let go of map.db until the next call
        return "\n".join([*notes, text]), bad

    def projects_text(self) -> str:
        known, here = known_projects(), self.here()
        if here:
            known.setdefault(_key(here), (here, None))
        shown = {_key(w["project"]) for w in app_link.windows() if w.get("project")}
        if not known:
            return "CodeMap chưa biết project Unity nào trên máy này."
        lines = ["Project CodeMap biết:"]
        for k, (p, gen) in known.items():
            tags = [f"bản đồ dựng {gen[:16].replace('T', ' ')}" if gen else "chưa có bản đồ"]
            if here and k == _key(here):
                tags.append("thư mục đang làm việc")
            if k in shown:
                tags.append("đang mở trong app")
            lines.append(f"- {p.name} — {p} ({', '.join(tags)})")
        return "\n".join(lines)

    def do_map_projects(self, args, notes):
        return self.projects_text(), False

    def do_map_status(self, args, notes):
        p = self.project(args.get("project"), notes)
        lines = [f"Project: {p}"]
        b = self.builds.get(_key(p))
        if b and b["proc"].poll() is None:
            lines.append(f"Đang dựng bản đồ, được {time.time() - b['t0']:.0f} giây. Gọi lại map_status sau.")
        elif b and not b["told"]:
            ok, text = self._built(b)
            lines.append(("Dựng xong. " if ok else "Dựng bị lỗi: ") + text)
        elif codemap.is_building(p):
            lines.append("Đang có một lần dựng khác (từ app, trang web hoặc một phiên AI khác). Gọi lại map_status sau.")
        info = codemap.map_info(p)
        if info is None:
            if len(lines) == 1:
                lines.append("Chưa có bản đồ. Gọi map_build để dựng.")
        else:
            n, names = codemap.changed_since(p, codemap.built_at(p) or info["mtime"])
            lines.append(f"Bản đồ dựng lúc {info['generated'][:19]}. " + (
                f"{n} file code / asset sửa sau đó (vd {', '.join(names)}): gọi map_build nếu câu hỏi đụng tới chúng."
                if n else "Không có file code / asset nào sửa sau đó."))
        w = next((w for w in app_link.windows() if w.get("project") and _key(w["project"]) == _key(p)), None)
        lines.append("Đang mở trong cửa sổ CodeMap." if w else "Không mở trong cửa sổ CodeMap nào.")
        return "\n".join(lines), False

    # ---- build
    def do_map_build(self, args, notes):
        p = self.project(args.get("project"), notes)
        k = _key(p)
        with self.lock:
            b = self.builds.get(k)
            if b is None or b["proc"].poll() is not None:
                if codemap.is_building(p):
                    return ("Đang có một lần dựng khác cho project này (từ app, trang web hoặc một phiên AI khác). "
                            "Chờ nó: gọi map_status sau ít giây."), False
                if b and not b["told"]:
                    b["log"].unlink(missing_ok=True)
                # output to a file, not a pipe: the build finishes even when the AI's session ends meanwhile
                fd, log = tempfile.mkstemp(prefix="codemap-build-", suffix=".log")
                with os.fdopen(fd, "wb") as f:
                    proc = subprocess.Popen(runtime.py_cmd("codemap", "build", "--project", str(p)), stdout=f,
                                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                            env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                            **runtime.own_group())
                b = self.builds[k] = {"proc": proc, "log": Path(log), "t0": time.time(), "told": False, "text": ""}
        try:
            b["proc"].wait(BUILD_WAIT)
        except subprocess.TimeoutExpired:
            return (f"Đang dựng bản đồ {p.name}, chưa xong sau {BUILD_WAIT} giây (lần đầu có thể 1–2 phút). "
                    "Làm việc khác rồi gọi map_status để biết khi xong."), False
        ok, text = self._built(b)
        return text, not ok

    def _built(self, b: dict) -> tuple[bool, str]:
        with self.lock:
            if not b["told"]:
                b["told"] = True
                try:
                    lines = [x.strip() for x in b["log"].read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
                    b["log"].unlink()
                except OSError:
                    lines = []
                ok = b["proc"].returncode == 0
                b["text"] = "\n".join(lines[-1:] if ok else lines[-6:]) or ("Xong." if ok else "không rõ lý do")
        return b["proc"].returncode == 0, b["text"]

    # ---- the open window
    def _window(self, p: Path | None) -> dict | None:
        # one with something on screen first (a server without a page: its browser tab was closed), then this project's
        ws = sorted(app_link.windows(), key=lambda w: (not w.get("page"), not (p and w.get("project") and _key(w["project"]) == _key(p))))
        return ws[0] if ws else None

    def _ask(self, w: dict, action: str, args: dict) -> dict:
        server.release_thread_connection()   # the window may be waiting to replace map.db with a new one
        try:
            return app_link.ask(w, action, {**args, "who": self.who})
        except app_link.NotRunning:
            raise Say("Cửa sổ CodeMap vừa đóng.") from None
        except app_link.NoAnswer:
            raise Say("CodeMap chưa trả lời kịp, có thể vẫn đang làm. Gọi app_state sau vài giây để xem.") from None

    def do_app_state(self, args, notes):
        w = self._window(self.here())
        if w is None:
            raise Say("Chưa có cửa sổ CodeMap nào đang mở.")
        if not w.get("project"):
            return "CodeMap đang mở ở màn chọn project, chưa mở project nào.", False
        lines = [f"CodeMap đang mở project {w['project']}" + ("" if w.get("hasMap") else " (chưa có bản đồ)")]
        r = self._ask(w, "state", {})
        if not r.get("ok"):
            raise Say(lines[0] + "\n" + str(r.get("text")))
        if r.get("start"):
            lines.append("Người dùng đang ở màn chọn project.")
        lines.append("Đang xem: " + ("Quanh một nút" if r.get("mode") == "focus" else "Toàn cảnh cả project")
                     + f", tab {({'info': 'Chi tiết', 'code': 'Code', 'chat': 'Hỏi AI'}).get(r.get('tab'), '?')}")
        if r.get("selected"):
            row = self.store(Path(w["project"]), notes).row(str(r["selected"]))
            lines.append("Nút đang chọn: " + (map_text.node_line(dict(row)) if row is not None else str(r["selected"])))
        else:
            lines.append("Chưa chọn nút nào.")
        if r.get("file"):
            lines.append(f"Hộp code đang mở: {r['file']}")
        return "\n".join(lines), False

    def do_app_show(self, args, notes):
        p = self.project(args.get("project"), notes)
        w = self._window(p)
        if w is None:
            raise Say("Cửa sổ CodeMap chưa mở. Hỏi người dùng có muốn mở không, rồi gọi app_open.")
        if not w.get("project") or _key(w["project"]) != _key(p):
            raise Say(f"CodeMap đang mở {w.get('project') or 'màn chọn project'}, không phải {p}. "
                      "Người dùng đồng ý chuyển thì gọi app_open trước.")
        file, line = str(args.get("file") or "").replace("\\", "/"), args.get("line")
        line = line if isinstance(line, int) and line > 0 else 0
        if file and not args.get("id"):
            r = self._ask(w, "show", {"file": file, "line": line})
        else:
            what = str(args.get("id") or "").strip()
            if not what:
                raise Say("Cần id (hoặc tên) của nút, hoặc file.")
            s = self.store(p, notes)
            nid, others = map_text.resolve(s, what)
            if nid is None:
                raise Say(f"Không có nút khớp '{what}'." + (f" Gần giống: {', '.join(others)}" if others else ""))
            if nid != what:
                notes.append(f"(id '{what}' -> lấy {nid})")
            view = args.get("view") if args.get("view") in ("overview", "around", "usages", "code") else "overview"
            r = self._ask(w, "show", {"id": nid, "view": view, "line": line})
        return str(r.get("text") or ("Đã mở." if r.get("ok") else "Không mở được.")), not r.get("ok")

    def do_app_open(self, args, notes):
        p = self.project(args.get("project"), notes)
        w, started = self._window(p), False
        if w and not w.get("page") and not w.get("app"):
            time.sleep(1.5)              # a tab just closed or reloading: the next one reports within a moment
            w = self._window(p) or w
        if w and not w.get("page") and not w.get("app"):
            if not runtime.APP_DIR:      # `serve` runs but nobody has its page open
                r = self._ask(w, "open", {"project": str(p)})
                return (f"Server CodeMap đang chạy nhưng chưa có trang nào mở. Người dùng mở http://localhost:{w['port']} để xem."
                        if r.get("ok") else str(r.get("text"))), not r.get("ok")
            w = None
        if w is None:
            exe = runtime.APP_EXE
            if exe is None or not exe.is_file():
                raise Say("Bản này không có cửa sổ riêng. Mở trong trình duyệt bằng lệnh (chạy nền, tắt bằng Ctrl+C):\n"
                          f"{runtime.cli_text()} serve --project \"{p}\" --open")
            _launch(exe)
            started = True
            end = time.time() + APP_START
            while not ((w := self._window(p)) and w.get("app")) and time.time() < end:
                time.sleep(0.4)
            if not (w and w.get("app")):
                raise Say("Đã mở CodeMap nhưng cửa sổ chưa lên. Gọi app_state sau vài giây.")
        r = self._ask(w, "open", {"project": str(p)})
        if started and r.get("ok"):
            return f"Đã mở CodeMap với {p}.", False
        return str(r.get("text") or ""), not r.get("ok")


def _launch(exe: Path):
    """Start the app on its own: closing the AI's session must not close the user's window."""
    kw = {"cwd": str(exe.parent), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
          "close_fds": True}
    if os.name != "nt":
        # macOS: through `open`, so the window belongs to the desktop (Dock, folder permissions), not to the AI's terminal
        home = os.environ.get("IW_CODEMAP_HOME")
        cmd = ["/usr/bin/open", *(["--env", f"IW_CODEMAP_HOME={home}"] if home else []), str(runtime.APP_BUNDLE)]
        subprocess.Popen(cmd if runtime.APP_BUNDLE else [str(exe)], **kw, **runtime.own_group())
        return
    flags = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen([str(exe)], creationflags=flags | 0x01000000, **kw)   # CREATE_BREAKAWAY_FROM_JOB
    except OSError:                                                            # the job does not allow it
        subprocess.Popen([str(exe)], creationflags=flags, **kw)


def main(project: str | None) -> int:
    runtime.hide_console_windows()
    # we run in the folder the AI works in: Windows would run a git.exe lying there before the real one
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    for f in Path(tempfile.gettempdir()).glob("codemap-build-*.log"):   # of sessions that ended during a build
        try:
            if time.time() - f.stat().st_mtime > 86400:
                f.unlink()
        except OSError:
            pass
    if project and codemap.find_project(project) is None:
        codemap.need_project(project)   # says why and stops
    s = Session(project)
    return mcp_rpc.serve(tools(lost=s.here() is None), s.call, version=runtime.app_version() or "skill", instructions=INSTRUCTIONS,
                         on_client=s.client, workers=4)
