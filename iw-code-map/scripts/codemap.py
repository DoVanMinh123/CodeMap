#!/usr/bin/env python3
"""iw-code-map: one command for everything (check the machine, build the map, open the web, look things up).

  python codemap.py doctor [--project DIR]           kiểm tra máy + project, chỉ cách sửa
  python codemap.py build  --project DIR [--full]    dựng (lại) bản đồ (~45 s lần đầu cho project ~4 nghìn class;
                                                      lần sau dùng lại phần không đổi; --full = đọc lại toàn bộ)
  python codemap.py status --project DIR             bản đồ ở đâu, dựng lúc nào, cũ chưa
  python codemap.py serve  --project DIR [--port N]  mở web xem bản đồ + tab Hỏi AI (Ctrl+C để tắt)
  python codemap.py search --project DIR <tên>       tìm id
  python codemap.py node   --project DIR <tên|id>    ai dùng nó / nó dùng gì (class thì gộp theo class)
  python codemap.py usages --project DIR <tên|id>    từng chỗ dùng kèm file:dòng
  python codemap.py impact --project DIR <tên|id> [--depth 3]   ai phụ thuộc vào nó, đi lên nhiều tầng
  python codemap.py trace  --project DIR <tên|id> [--from <tên|id>]   bấm gì / Unity gọi gì / test nào chạy tới nó
  python codemap.py changes --project DIR [--base main]   file/hàm bị đổi (chưa commit, hoặc từ điểm tách nhánh) + số chỗ dùng
  python codemap.py context --project DIR [--base main] [--tokens 1500]   code quanh chỗ đổi, gọn theo số token
  python codemap.py query  --project DIR find|in|out <tên> [loại dây]   (dạng cũ, từng cạnh)
  python codemap.py home   [THƯ_MỤC | --reset] [--no-move]   xem / đổi chỗ lưu bản đồ (chuyển bản đồ cũ sang)

DIR = thư mục project Unity (có Assets/ và ProjectSettings/) hoặc thư mục repo chứa nó.
Bản đồ lưu ở ~/.iw-code-map/<tên project>_<mã đường dẫn>/ (~ = thư mục người dùng). Đổi chỗ: lệnh `home <thư mục>`
(lưu trong ~/.iw-code-map.json), hoặc biến môi trường IW_CODEMAP_HOME (thắng lệnh home).
Chỉ đọc project; không ghi gì vào repo.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ inside the skill folder (the Library manages that folder)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"  # same for the server / wiring child processes

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import runtime  # noqa: E402  skill or packaged app: where assets / the indexer are, how child steps run

INDEXER_SRC = runtime.ASSETS / "indexer"  # source only; the build output goes next to the maps (indexer_dir())
OK, BAD, WARN = "✓", "✗", "!"


DEFAULT_HOME = Path.home() / ".iw-code-map"
SETTINGS = Path.home() / ".iw-code-map.json"  # fixed place: it says where the maps are, so it cannot move with them


def saved_home() -> Path | None:
    try:
        v = json.loads(SETTINGS.read_text(encoding="utf-8")).get("home")
    except (OSError, ValueError, AttributeError):
        return None
    return Path(v) if isinstance(v, str) and v.strip() else None


def home() -> Path:
    """Where maps live: IW_CODEMAP_HOME, else the folder saved by `codemap.py home`, else ~/.iw-code-map."""
    return Path(os.environ.get("IW_CODEMAP_HOME") or saved_home() or DEFAULT_HOME)


def home_source() -> str:
    if os.environ.get("IW_CODEMAP_HOME"):
        return "biến môi trường IW_CODEMAP_HOME"
    if saved_home():
        return f"lệnh home, lưu trong {SETTINGS}"
    return "mặc định"


# ---------- project ------------------------------------------------------------------------------
def is_unity(p: Path) -> bool:
    # ProjectSettings.asset, not just the folder: an Editor opened on a wrong folder leaves empty Assets/ + ProjectSettings/
    return (p / "Assets").is_dir() and (p / "ProjectSettings" / "ProjectSettings.asset").is_file()


def find_project(arg: str | None) -> Path | None:
    """The Unity project folder: the given folder, or one of its sub-folders (2 levels), or the cwd."""
    start = Path(arg or os.getcwd()).resolve()
    if is_unity(start):
        return start
    try:
        subs = sorted(start.iterdir()) if start.is_dir() else []
    except OSError:  # no permission to list it
        return None
    for sub in subs:
        if sub.is_dir() and not sub.name.startswith("."):
            if is_unity(sub):
                return sub
            try:
                for sub2 in sorted(sub.iterdir()):
                    if sub2.is_dir() and is_unity(sub2):
                        return sub2
            except OSError:
                continue
    return None


def _path_key(p: Path) -> str:
    """A path as text to compare / hash. macOS hands out the same accented name in two spellings (Finder: "e" + accent,
    Terminal: "é"): one of them, or a project in such a folder would get two maps."""
    s = os.path.normcase(str(p))
    return unicodedata.normalize("NFC", s) if runtime.MAC else s


def map_dir(project: Path) -> Path:
    """<home>/<project folder name>_<8 hex of the full path>: two clones whose Unity folder has the same name get
    separate maps. A map from the old naming (no hash) is moved over when it belongs to this project."""
    name = unicodedata.normalize("NFC", project.name) if runtime.MAC else project.name
    name = re.sub(r"[^\w.\-]+", "_", name)
    full = _path_key(project.resolve())
    d = home() / f"{name}_{hashlib.sha1(full.encode('utf-8')).hexdigest()[:8]}"
    old = home() / name
    if not d.exists() and (old / "map.json").is_file() and _map_project(old / "map.json") == full:
        try:
            os.rename(old, d)
        except OSError:  # another command renamed it first, or a running server holds it open
            return d if d.exists() else old
    return d


def _map_project(map_json: Path) -> str | None:
    """Full Unity project path a map.json was built from ("root" + "project" near the top of the file)."""
    try:
        with open(map_json, "rb") as f:
            head = f.read(4096).decode("utf-8", "replace")
    except OSError:
        return None
    r, p = re.search(r'"root"\s*:\s*"([^"]+)"', head), re.search(r'"project"\s*:\s*"([^"]+)"', head)
    if not (r and p):
        return None
    root = Path(json.loads(f'"{r.group(1)}"'))
    proj = json.loads(f'"{p.group(1)}"')
    return _path_key((root / proj).resolve() if proj not in ("", ".") else root.resolve())


def indexer_dir() -> Path:
    return home() / "_indexer"


def indexer_dll() -> Path:
    return indexer_dir() / "bin" / "CodeMapIndexer" / "release" / "CodeMapIndexer.dll"


def indexer_source_hash() -> str:
    h = hashlib.sha1()
    for f in sorted(list(INDEXER_SRC.glob("*.cs")) + list(INDEXER_SRC.glob("*.csproj"))):
        h.update(f.name.encode("utf-8") + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def need_project(arg: str | None) -> Path:
    p = find_project(arg)
    if p is None:
        sys.exit(f"{BAD} Không thấy project Unity (thư mục có Assets/ và ProjectSettings/) ở {arg or os.getcwd()}. "
                 "Truyền --project <thư mục project>.")
    return p


# ---------- doctor -------------------------------------------------------------------------------
def run(cmd: list[str], timeout: int = 30) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as ex:
        return -1, str(ex)


def doctor(project_arg: str | None) -> int:
    problems = 0

    def line(mark: str, what: str, hint: str = ""):
        nonlocal problems
        if mark == BAD:
            problems += 1
        print(f" {mark} {what}" + (f"\n     → {hint}" if hint else ""))

    print("Máy:")
    v = sys.version_info
    if runtime.FROZEN:
        line(OK, "Python có sẵn trong app")
    else:
        line(OK if v >= (3, 9) else BAD, f"Python {v.major}.{v.minor}.{v.micro}", "" if v >= (3, 9) else "cần Python 3.9 trở lên: https://www.python.org/downloads/")
    dotnet = shutil.which("dotnet")
    get_dotnet = "cài .NET SDK 10: https://dotnet.microsoft.com/download/dotnet/10.0 (hoặc " + (
        "brew install --cask dotnet-sdk)" if runtime.MAC else "winget install Microsoft.DotNet.SDK.10)")
    if runtime.bundled_indexer():
        line(OK, "Bộ dựng bản đồ C# có sẵn trong app (không cần .NET SDK)")
    elif not dotnet:
        line(BAD, "Chưa có .NET SDK (lệnh dotnet)", get_dotnet)
    else:
        _, out = run([dotnet, "--list-sdks"])
        majors = sorted({int(m) for m in re.findall(r"^(\d+)\.", out, re.M)})
        if majors and max(majors) >= 10:
            line(OK, f".NET SDK {max(majors)} (có: {', '.join(map(str, majors))})")
        else:
            line(BAD, f".NET SDK chưa có bản 10 (có: {', '.join(map(str, majors)) or 'không'})",
                 get_dotnet)
    git = runtime.has_git()
    line(OK if git else WARN, "git" if git else "Chưa có git",
         "" if git else "nên cài git (dùng để tìm prefab/scene nhanh): " + (
             "chạy xcode-select --install trong Terminal" if runtime.MAC else "https://git-scm.com"))
    claude, codex = shutil.which("claude"), shutil.which("codex")
    if claude or codex:  # the chat tab needs one of them; having only one is fine
        for exe, name in ((claude, "Claude Code (lệnh claude)"), (codex, "Codex (lệnh codex)")):
            if exe:
                line(OK, f"{name} — cho tab Hỏi AI")
    else:
        line(WARN, "Chưa có Claude Code hay Codex",
             "tab Hỏi AI cần Claude Code hoặc Codex đã đăng nhập; phần bản đồ vẫn dùng được")
    if runtime.bundled_indexer():
        pass
    elif not indexer_stale():
        line(OK, "Bộ dựng bản đồ C# đã build")
    else:
        line(WARN, "Bộ dựng bản đồ C# chưa build", "lệnh build sẽ tự build lần đầu (cần mạng để tải Roslyn từ NuGet, khoảng 1 phút)")

    print("Project:")
    p = find_project(project_arg)
    if p is None:
        line(BAD, f"Không thấy project Unity ở {project_arg or os.getcwd()}",
             "truyền --project <thư mục project Unity (có Assets/ và ProjectSettings/) hoặc repo chứa nó>")
    else:
        line(OK, f"Unity project: {p}")
        csprojs = list(p.glob("*.csproj"))
        line(OK if csprojs else BAD, f"{len(csprojs)} file .csproj do Unity sinh" if csprojs else "Chưa có .csproj",
             "" if csprojs else "mở project trong Unity một lần (Preferences > External Tools > Regenerate project files)")
        sa = p / "Library" / "ScriptAssemblies"
        line(OK if sa.is_dir() else WARN, "Library/ScriptAssemblies có sẵn" if sa.is_dir() else "Chưa có Library/ScriptAssemblies",
             "" if sa.is_dir() else "mở project trong Unity một lần để có đủ thư viện tham chiếu (thiếu thì vài lời gọi không nối được)")
        m = map_dir(p) / "map.json"
        line(OK if m.is_file() else WARN, f"Bản đồ: {m}" if m.is_file() else "Chưa có bản đồ",
             "" if m.is_file() else f"{runtime.cli_text()} build --project \"{p}\"")
    print(f"Lưu bản đồ ở: {home()} ({home_source()}; đổi bằng lệnh home)")
    print("Kết quả:", "SẴN SÀNG" if problems == 0 else f"còn {problems} việc cần sửa (dấu {BAD})")
    return 0 if problems == 0 else 1


# ---------- build --------------------------------------------------------------------------------
def indexer_stale() -> bool:
    """Built from other sources (skill updated) or not built yet. A hash, not mtimes: an update may bring older
    file times."""
    stamp = indexer_dir() / "source.sha1"
    try:
        return not indexer_dll().is_file() or stamp.read_text(encoding="utf-8").strip() != indexer_source_hash()
    except OSError:
        return True


def build(project_arg: str | None, full: bool = False) -> int:
    p = need_project(project_arg)
    bundled = runtime.bundled_indexer()   # the app ships the indexer prebuilt: no .NET SDK needed
    dotnet = shutil.which("dotnet")
    if not bundled and not dotnet:
        sys.exit(f"{BAD} Chưa có .NET SDK 10. Chạy: {runtime.cli_text()} doctor")
    out = map_dir(p)
    # first line: where the map goes, so a user who wants another drive can stop now (Ctrl+C) and run `home`
    print(f"Lưu bản đồ ở: {out} ({home_source()}; muốn chỗ khác thì Ctrl+C rồi chạy lệnh home <thư mục>)", flush=True)
    out.mkdir(parents=True, exist_ok=True)
    with build_lock(out):
        return _build(p, out, bundled, dotnet, full)


@contextlib.contextmanager
def build_lock(out: Path):
    """One build per map at a time (the page's Dựng lại, the app, a terminal, an AI): they share the temp files.
    The OS drops the lock when the process ends, so a killed build never leaves it stuck."""
    f = open(out / "build.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        sys.exit(f"{BAD} Đang có một lần dựng khác cho project này (từ trang web, app hoặc một lệnh khác). "
                 "Chờ nó xong rồi thử lại.")
    try:
        yield
    finally:
        f.close()


def is_building(p: Path) -> bool:
    """A build of this project's map runs now, started anywhere (build_lock is held). Only looks: Windows refuses to
    read a locked file, so this never takes the lock from a build about to start."""
    try:
        fd = os.open(map_dir(p) / "build.lock", os.O_RDONLY)
    except OSError:
        return False
    try:
        if os.name == "nt":
            os.read(fd, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def built_at(p: Path) -> float | None:
    """When the served map's build started reading the sources ('generated'), as a timestamp; None if unknown."""
    info = map_info(p)
    try:
        return datetime.fromisoformat(info["generated"]).timestamp() if info else None
    except ValueError:
        return None


def builder_stamp() -> str:
    """What built a map: the C# reader's sources, the Unity wiring step and the app version (content, not file times)."""
    here = Path(__file__).resolve().parent
    h = hashlib.sha1(indexer_source_hash().encode())
    for f in ("unity_wiring.py", "codemap.py"):
        try:
            h.update((here / f).read_bytes())
        except OSError:
            pass
    h.update((runtime.app_version() or "").encode())
    return h.hexdigest()


def nothing_changed(p: Path, out: Path, bundled) -> bool:
    """True when nothing the map is made of changed after the last build started: no code / asset / .meta / plugin
    file, no folder listing (added, deleted, renamed files), no .csproj, package list or compiled reference, and
    not the builder itself (skill or app updated). Then the map is still exact and the build can stop at once."""
    from map_text import STALE_EXT, newer_files
    t = built_at(p)
    if t is None or not (out / "code.json").is_file():
        return False
    try:
        if (out / "built-with.txt").read_text(encoding="utf-8").strip() != builder_stamp():
            return False   # built by another version of CodeMap (skill or app updated): build again
    except OSError:
        return False
    if getattr(sys, "frozen", False):
        tools = [Path(sys.executable)]
    else:
        here = Path(__file__).resolve().parent
        tools = [here / "unity_wiring.py", here / "codemap.py", Path(bundled) if bundled else indexer_dll()]
    files = [*tools, p / "Assets", p / "Packages", p / "Packages" / "manifest.json", p / "Packages" / "packages-lock.json",
             *p.glob("*.csproj"), *(p / "Library" / "ScriptAssemblies").glob("*.dll")]
    for f in files:
        try:
            if f.stat().st_mtime > t:
                return False
        except FileNotFoundError:
            continue
        except OSError:
            return False
    exts = STALE_EXT + (".meta", ".dll", ".asmdef", ".asmref", ".rsp")
    return next(newer_files(p, t, exts, dirs=True), None) is None


def _build(p: Path, out: Path, bundled, dotnet, full: bool) -> int:
    t0 = time.time()
    if not full and nothing_changed(p, out, bundled):
        print(f"{OK} Không có gì đổi từ lần dựng trước: bản đồ đang đúng, không cần dựng lại ({out / 'map.json'}).")
        return 0
    if not bundled and indexer_stale():
        print("Build bộ dựng bản đồ C# (lần đầu cần mạng, khoảng 1 phút)…", flush=True)
        art = indexer_dir()
        r = subprocess.run([dotnet, "build", str(INDEXER_SRC / "CodeMapIndexer.csproj"), "-c", "Release", "-nologo",
                            "-v", "q", "--artifacts-path", str(art),
                            "--disable-build-servers"])  # no MSBuild / compiler server left running afterwards
        if r.returncode != 0 or not indexer_dll().is_file():
            sys.exit(f"{BAD} Build bộ dựng thất bại (xem lỗi ở trên).")
        (art / "source.sha1").write_text(indexer_source_hash(), encoding="utf-8")
    print(f"[1/2] Đọc code C# của {p.name}…", flush=True)
    # the map's time = before any source is read: a file saved while the build runs then shows as edited after it
    # (with milliseconds: an AI often edits a file and builds within the same second, which must not look stale after)
    started = datetime.now().isoformat(timespec="milliseconds")
    tmp_code, tmp_map = out / "code.json.tmp", out / "map.json.tmp"
    cmd = ([str(bundled)] if bundled else [dotnet, str(indexer_dll())]) + [
        "--project", str(p), "--out", str(tmp_code), "--salt", indexer_source_hash()]
    if not full and (out / "code.json").is_file():
        cmd += ["--previous", str(out / "code.json")]   # assemblies that did not change are copied, not read again
    r = subprocess.run(cmd)
    if r.returncode != 0:
        tmp_code.unlink(missing_ok=True)
        sys.exit(f"{BAD} Đọc code C# thất bại (mã {r.returncode}). Bản đồ cũ (nếu có) giữ nguyên.")
    print("[2/2] Nối dây Unity (prefab, scene, asset, Inspector, Animation)…", flush=True)
    wiring = runtime.py_cmd("unity_wiring", "--project", str(p), "--code", str(tmp_code),
                            "--out", str(tmp_map), "--cache", str(out / "wiring-cache.json"), "--generated", started)
    r = subprocess.run(wiring + (["--no-cache"] if full else []))
    if r.returncode != 0:
        tmp_code.unlink(missing_ok=True)
        tmp_map.unlink(missing_ok=True)
        sys.exit(f"{BAD} Nối dây Unity thất bại. Bản đồ cũ (nếu có) giữ nguyên.")
    os.replace(tmp_code, out / "code.json")
    os.replace(tmp_map, out / "map.json")  # server sees a newer map.json and rebuilds map.db by itself
    (out / "built-with.txt").write_text(builder_stamp(), encoding="utf-8")
    print(f"{OK} Xong sau {time.time() - t0:.0f} giây: {out / 'map.json'}")
    return 0


# ---------- status -------------------------------------------------------------------------------
def map_info(p: Path) -> dict | None:
    m = map_dir(p) / "map.json"
    if not m.is_file():
        return None
    with open(m, "rb") as f:  # "generated" sits near the top: read a little, not 36 MB
        head = f.read(4096).decode("utf-8", "replace")
    g = re.search(r'"generated"\s*:\s*"([^"]+)"', head)
    return {"path": m, "generated": g.group(1) if g else "?", "mtime": m.stat().st_mtime}


def changed_since(p: Path, t: float, limit: int = 5) -> tuple[int, list[str]]:
    from map_text import newer_files   # same scan as the web's "N file sửa sau" badge
    n, names = 0, []
    for fp in newer_files(p, t):
        n += 1
        if len(names) < limit:
            names.append(os.path.relpath(fp, p).replace("\\", "/"))
    return n, names


def status(project_arg: str | None) -> int:
    p = need_project(project_arg)
    info = map_info(p)
    if info is None:
        print(f"Chưa có bản đồ cho {p.name}. Dựng: {runtime.cli_text()} build --project \"{p}\"")
        return 1
    t = built_at(p) or info["mtime"]   # build start: a file saved while it ran counts as edited after it
    n, names = changed_since(p, t)
    age = (time.time() - t) / 3600
    print(f"Bản đồ: {info['path']}")
    print(f"Dựng lúc: {info['generated'][:19]} ({age:.1f} giờ trước)")
    if n:
        print(f"{WARN} {n} file code/asset sửa sau khi dựng (vd: {', '.join(names)}). Dựng lại nếu cần kết quả mới nhất.")
    else:
        print(f"{OK} Không có file code/asset nào sửa sau khi dựng.")
    return 0


# ---------- serve / query ------------------------------------------------------------------------
def serve(project_arg: str | None, port: int, open_browser: bool) -> int:
    p = need_project(project_arg)
    if map_info(p) is None:
        print(f"{WARN} Chưa có bản đồ cho {p.name}: trang web có nút Dựng bản đồ (hoặc chạy lệnh build).")
    cmd = runtime.py_cmd("server", "--project", str(p), "--port", str(port))
    if open_browser:
        cmd.append("--open")
    try:
        return subprocess.call(cmd)
    except KeyboardInterrupt:  # Ctrl+C: the server child stops too; no traceback
        return 0


def open_store(map_path: Path):
    """The map db for command-line lookups. While `serve` runs, Windows refuses to replace its open map.db: use
    the db as it is and say so (the server loads the new map by itself within a few seconds)."""
    sys.path.insert(0, str(HERE))
    import map_db
    from server import Store
    try:
        return Store(map_db.ensure(map_path, None, False))
    except PermissionError:
        db = map_db.db_path_for(map_path)
        if not db.is_file():
            raise
        print(f"{WARN} map.db đang được server mở nên chưa cập nhật theo map.json mới; tra trên bản đang có.", file=sys.stderr)
        return Store(db)


def _resolve(store, what: str) -> str | None:
    """An id as it is, or the best match for a name typed loosely (map_text.resolve; said on screen)."""
    import map_text
    nid, others = map_text.resolve(store, what)
    if nid is None:
        print(f"Không thấy '{what}'" + (f" (gần giống: {', '.join(others)})" if others else "")
              + ". Thử: codemap.py search <tên ngắn>")
        return None
    if nid != what:
        print(f"(lấy {nid}" + (f"; khác: {', '.join(others)}" if others else "") + ")\n")
    return nid


def look(cmd: str, project_arg: str | None, what: str, limit: int, depth: int = 3, frm: str | None = None) -> int:
    """search / node / usages / impact / trace: the same compact text the chat AI gets (class level for classes)."""
    p = need_project(project_arg)
    info = map_info(p)
    if info is None:
        sys.exit(f"{BAD} Chưa có bản đồ. Dựng trước: {runtime.cli_text()} build --project \"{p}\"")
    sys.path.insert(0, str(HERE))
    import map_text
    store = open_store(info["path"])
    if cmd == "search":
        print(map_text.search(store, what, limit))
        return 0
    node_id = _resolve(store, what)
    if node_id is None:
        return 1
    if cmd == "trace":
        from_id = _resolve(store, frm) if frm else ""
        if from_id is None:
            return 1
        text = map_text.trace(store, node_id, from_id, max(1, min(depth, 30)) if depth else None)
    elif cmd == "impact":
        text = map_text.impact(store, node_id, depth, limit)
    else:
        text = map_text.node(store, node_id, limit) if cmd == "node" else map_text.usages(store, node_id, limit)
    print(text)
    return 0


def changes_cmd(project_arg: str | None, base: str | None, tokens: int | None = None) -> int:
    """The same change summary the chat AI gets from map_changes (git diff joined with the map); with tokens, the
    context pack of map_context instead."""
    p = need_project(project_arg)
    info = map_info(p)
    if info is None:
        sys.exit(f"{BAD} Chưa có bản đồ. Dựng trước: {runtime.cli_text()} build --project \"{p}\"")
    sys.path.insert(0, str(HERE))
    import changes
    store = open_store(info["path"])
    try:
        print(changes.context(store, base, tokens) if tokens else changes.changes(store, base))
    except changes.GitError as ex:
        print(f"{BAD} Lỗi git: {ex}")
        return 1
    return 0


def query(project_arg: str | None, rest: list[str]) -> int:
    rest = list(rest)
    if "--project" in rest:  # `query find X --project D`: REMAINDER took it
        i = rest.index("--project")
        if i + 1 < len(rest):
            project_arg = rest[i + 1]
            del rest[i:i + 2]
    p = need_project(project_arg)
    info = map_info(p)
    if info is None:
        sys.exit(f"{BAD} Chưa có bản đồ. Dựng trước: {runtime.cli_text()} build --project \"{p}\"")
    return subprocess.call(runtime.py_cmd("query", "--map", str(info["path"]), *rest))


# ---------- home: where maps are stored ----------------------------------------------------------
def _maps_in(folder: Path) -> list[Path]:
    """Project map folders (have map.json or map.db) directly inside `folder`."""
    if not folder.is_dir():
        return []
    return sorted(d for d in folder.iterdir() if d.is_dir() and ((d / "map.json").is_file() or (d / "map.db").is_file()))


def _in_use(d: Path) -> bool:
    """A server shows this map or a build writes it (macOS / Linux: they hold a lock on these files; Windows needs no
    look, it refuses to rename a folder with an open file)."""
    if os.name == "nt":
        return False
    import fcntl
    for name in ("server.lock", "build.lock"):
        try:
            fd = os.open(d / name, os.O_RDONLY)
        except OSError:
            continue
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        finally:
            os.close(fd)
    return False


def home_cmd(target: str | None, reset: bool, move: bool) -> int:
    old = home()
    if not target and not reset:
        print(f"Lưu bản đồ ở: {old} ({home_source()})")
        maps = _maps_in(old)
        print(f"Có {len(maps)} bản đồ: " + ", ".join(d.name for d in maps) if maps else "Chưa có bản đồ nào ở đây.")
        print("Đổi chỗ: codemap.py home <thư mục>   ·   về mặc định: codemap.py home --reset")
        return 0
    new = DEFAULT_HOME if reset else Path(os.path.expandvars(os.path.expanduser(target))).resolve()
    if os.environ.get("IW_CODEMAP_HOME"):  # it wins over the saved folder: moving maps away from it loses them
        sys.exit(f"{BAD} Máy đang đặt biến môi trường IW_CODEMAP_HOME={os.environ['IW_CODEMAP_HOME']}, biến này thắng "
                 "lệnh home nên chưa đổi gì. Xóa biến đó (rồi mở cửa sổ mới) rồi chạy lại lệnh này.")
    if new.exists() and not new.is_dir():
        sys.exit(f"{BAD} {new} là một file, không phải thư mục.")
    if new.resolve() == old.resolve():
        print(f"{OK} Bản đồ đã lưu ở {new}.")
    else:
        maps = _maps_in(old) if move else []
        inside = [d.name for d in _maps_in(old) if new.resolve() == d.resolve() or d.resolve() in new.resolve().parents]
        if inside:
            sys.exit(f"{BAD} {new} nằm trong thư mục bản đồ {inside[0]}. Chọn một thư mục ở ngoài.")
        clash = [d.name for d in maps if (new / d.name).exists()]
        if clash:
            sys.exit(f"{BAD} {new} đã có thư mục {', '.join(clash)}. Xóa hoặc đổi tên chúng, hoặc thêm --no-move "
                     "(bản đồ cũ để nguyên, lần sau dựng lại ở chỗ mới).")
        # A running server (or a chat) keeps map.db open and Windows then refuses to move it: try renaming in place
        # first, so nothing is half-moved.
        for d in maps:
            probe = d.with_name(d.name + ".cm-move-check")
            try:
                if _in_use(d):
                    raise OSError("in use")
                os.rename(d, probe)
                os.rename(probe, d)
            except OSError:
                sys.exit(f"{BAD} Không chuyển được {d}: có chương trình đang mở bản đồ (thường là web CodeMap đang "
                         "chạy, hoặc AI đang trả lời trên web). Tắt web (Ctrl+C ở cửa sổ chạy serve) rồi chạy lại "
                         "lệnh này. Chưa đổi gì.")
        new.mkdir(parents=True, exist_ok=True)
        for d in maps:
            print(f"Chuyển {d.name} → {new}…", flush=True)
            shutil.move(str(d), str(new / d.name))
        idx = old / "_indexer"
        if move and idx.is_dir():  # the C# indexer build (not a map); rebuilt by itself if it cannot move
            try:
                if (new / "_indexer").exists():
                    shutil.rmtree(idx)
                else:
                    shutil.move(str(idx), str(new / "_indexer"))
            except OSError:
                pass
        try:
            if not any(old.iterdir()):
                old.rmdir()  # empty old folder: tidy up
        except OSError:
            pass
        if maps:
            print(f"{OK} Đã chuyển {len(maps)} bản đồ. Cuộc hỏi AI cũ trên web sẽ bắt đầu lại từ đầu.")
        elif move:
            print("Chỗ cũ không có bản đồ nào để chuyển.")
    if reset:
        SETTINGS.unlink(missing_ok=True)
    else:
        SETTINGS.write_text(json.dumps({"home": str(new)}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{OK} Từ giờ bản đồ lưu ở: {home()}")
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    hp = sub.add_parser("home", help="xem / đổi chỗ lưu bản đồ")
    hp.add_argument("folder", nargs="?", help="thư mục mới để lưu bản đồ (bỏ trống = chỉ xem)")
    hp.add_argument("--reset", action="store_true", help="về chỗ mặc định ~/.iw-code-map")
    hp.add_argument("--no-move", action="store_true", help="không chuyển bản đồ cũ sang chỗ mới")
    mp = sub.add_parser("mcp", help="server MCP cho Claude Code / Codex (AI tự chạy lệnh này, xem lệnh connect)")
    mp.add_argument("--project", help="luôn dùng project này (mặc định: project của thư mục AI đang mở)")
    cp = sub.add_parser("connect", help="nối CodeMap vào Claude Code / Codex qua MCP (bỏ trống = xem đang nối chưa)")
    cp.add_argument("ai", nargs="?", choices=("claude", "codex", "all"))
    cp.add_argument("--off", action="store_true", help="gỡ ra")
    for name in ("doctor", "build", "status", "serve", "search", "node", "usages", "impact", "trace", "changes",
                 "context", "query"):
        sp = sub.add_parser(name)
        sp.add_argument("--project", help="thư mục project Unity hoặc repo chứa nó (mặc định: thư mục hiện tại)")
        if name in ("search", "node", "usages", "impact", "trace"):
            sp.add_argument("what", help="tên hoặc id (vd ScoreManager, ScoreManager.AddScore, T:Ns.Class)")
            sp.add_argument("--limit", type=int, default=25)
        if name == "impact":
            sp.add_argument("--depth", type=int, default=3, choices=(1, 2, 3, 4), help="số tầng đi lên (mặc định 3)")
        if name == "trace":
            sp.add_argument("--from", dest="frm", help="tìm đường từ nút này tới <what> (bỏ trống = từ mọi điểm vào)")
            sp.add_argument("--depth", type=int, default=None,
                            help="số bước đi ngược tối đa (mặc định 10; có --from: 15)")
        if name == "serve":
            sp.add_argument("--port", type=int, default=8765)
            sp.add_argument("--open", action="store_true", help="mở trình duyệt")
        if name == "build":
            sp.add_argument("--full", action="store_true", help="đọc lại toàn bộ, không dùng lại phần không đổi")
        if name in ("changes", "context"):
            sp.add_argument("--base", help="nhánh/commit để so (vd main, HEAD~3); bỏ trống = thay đổi chưa commit")
        if name == "context":
            sp.add_argument("--tokens", type=int, default=1500, help="ngân sách token (300–8000, mặc định 1500)")
        if name == "query":
            sp.add_argument("rest", nargs=argparse.REMAINDER, help="find|in|out <tên> [loại dây]")
    a = ap.parse_args()
    if a.cmd == "home":
        if a.folder and a.reset:
            sys.exit(f"{BAD} Chọn một: thư mục mới hoặc --reset.")
        return home_cmd(a.folder, a.reset, not a.no_move)
    if a.cmd == "mcp":
        import mcp_server
        return mcp_server.main(a.project)
    if a.cmd == "connect":
        import connect
        return connect.main(a.ai or ("all" if a.off else ""), a.off)
    if a.cmd == "doctor":
        return doctor(a.project)
    if a.cmd == "build":
        return build(a.project, a.full)
    if a.cmd == "status":
        return status(a.project)
    if a.cmd == "serve":
        return serve(a.project, a.port, a.open)
    if a.cmd in ("search", "node", "usages", "impact", "trace"):
        return look(a.cmd, a.project, a.what, a.limit, getattr(a, "depth", 3), getattr(a, "frm", None))  # trace: None
    if a.cmd == "changes":
        return changes_cmd(a.project, a.base)
    if a.cmd == "context":
        return changes_cmd(a.project, a.base, a.tokens)
    return query(a.project, a.rest)


if __name__ == "__main__":
    sys.exit(main())
