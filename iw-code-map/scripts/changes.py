"""What changed in git, joined with the code map — for reviewing changes in the chat (read-only).

  changes(store, base)      files changed (uncommitted, or since the merge-base with `base`) and the code
                            members each hunk touches, with how many places use them and a risk level
                            (impact.py): a summary line, the CAO / VỪA ones first, then per file
  diff(store, path, base)   the unified diff of one changed file
  context(store, base, n)   the code around the change cut to ~n tokens (context.py)

Each changed line goes to the innermost declaration whose lines (first..last, body included) hold it; blank
lines between members are not counted on the class. Maps built before end lines were recorded (schema < 3)
fall back to "the last declaration at or before the line". Lines come from the map: when a file was edited
after the map was built they can be off, and the text says so. Only `git diff/log/ls-files/merge-base/rev-parse`
are run; nothing is written.
"""
from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path

import broken
import flow
import rules
from impact import _has_table
from impact import LEVELS, impact, risk, users_text
from map_db import TYPE_KINDS

SAFE_REF = re.compile(r"^[A-Za-z0-9_./~^@{}][A-Za-z0-9_./~^@{}-]{0,99}$")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SKIP_PARTS = {"Library", "Temp", "Logs", "obj", "UserSettings", ".vs", ".idea", "__pycache__"}
ASSET_EXT = {".prefab", ".unity", ".asset", ".controller", ".anim", ".mat", ".asmdef", ".meta", ".shader",
             ".overrideController", ".playable", ".spriteatlas", ".mixer", ".physicMaterial", ".inputactions",
             ".png", ".jpg", ".jpeg", ".psd", ".tga", ".exr", ".hdr", ".fbx", ".obj", ".wav", ".mp3", ".ogg",
             ".ttf", ".otf", ".mp4", ".bytes"}
COMMENT = ("//", "/*", "*")
MAX_FILES = 40
MAX_MEMBERS = 12
MAX_DIFF_LINES = 400
STATUS_VI = {"M": "sửa", "A": "thêm", "D": "xóa", "T": "đổi kiểu", "R": "đổi tên", "?": "mới, chưa track"}


class GitError(Exception):
    pass


def git(root: Path, *args: str, timeout: int = 30) -> str:
    try:
        # fixed output format whatever the user's git config says (prefixes a/ b/, no column/line numbers in grep)
        r = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", "-c", "diff.noprefix=false",
                            "-c", "diff.mnemonicPrefix=false", *args], capture_output=True,
                           timeout=timeout, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise GitError("Không tìm thấy lệnh git trên máy.")
    except subprocess.TimeoutExpired:
        raise GitError("git chạy quá lâu.")
    if r.returncode != 0:
        raise GitError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else "git lỗi")
    return r.stdout


def resolve(root: Path, base: str | None) -> tuple[str, str, list[str]]:
    """-> (git ref to diff the working tree against, human label, commit lines in range)."""
    base = (base or "").strip()
    if not base:
        return "HEAD", "chưa commit (đĩa so với HEAD)", []
    if not SAFE_REF.match(base) or ".." in base:
        raise GitError(f"base '{base}' không hợp lệ (ví dụ đúng: main, origin/main, HEAD~3, abc1234).")
    try:
        mb = git(root, "merge-base", base, "HEAD").strip()
    except GitError:
        mb = git(root, "rev-parse", "--verify", "--quiet", base + "^{commit}").strip()
    if not mb:
        raise GitError(f"Không thấy nhánh/commit '{base}'.")
    log = git(root, "log", "--no-color", "--format=%h %ad %s", "--date=format:%d/%m", "-n", "25", f"{mb}..HEAD")
    return mb, f"{base} (điểm tách {mb[:9]}) → bản trên đĩa", [x for x in log.splitlines() if x.strip()]


def _skip(path: str) -> bool:
    return any(p in SKIP_PARTS for p in path.split("/")[:-1])


RENAMES = ("-M",)   # git's rename detection (50 % similar): a moved file is one change, not delete + add


def _diff_z(root: Path, ref: str, mode: str) -> list[str]:
    """`git diff <mode> -z` split on NUL: renames detected for every file but .meta (all .meta files look alike,
    so git would pair unrelated ones), .meta files listed as they are."""
    a = git(root, "diff", *RENAMES, mode, "-z", "--no-color", ref, "--", ".", ":(exclude)*.meta")
    b = git(root, "diff", "--no-renames", mode, "-z", "--no-color", ref, "--", "*.meta")
    return [x for x in (a.rstrip("\0") + "\0" + b.rstrip("\0")).split("\0")] + [""]


def changed_files(root: Path, ref: str) -> list[dict]:
    """Changed files: {path, st (M A D T R ?), add, del, bin, old (renamed: the path before)}. -z output: paths
    are never quoted and a rename is "R<score> NUL old NUL new"."""
    files: dict[str, dict] = {}
    parts = _diff_z(root, ref, "--name-status")
    i = 0
    while i < len(parts) and parts[i]:
        st = parts[i]
        if st[:1] in "RC" and i + 2 < len(parts):
            old, path, i = parts[i + 1], parts[i + 2], i + 3
        else:
            old, path, i = None, parts[i + 1] if i + 1 < len(parts) else "", i + 2
        if path and not _skip(path):
            files[path] = {"path": path, "st": st[:1], "add": 0, "del": 0}
            if old and st[:1] == "R":
                files[path]["old"] = old
            elif old:            # copy: treat as a new file
                files[path]["st"] = "A"
    parts = _diff_z(root, ref, "--numstat")
    i = 0
    while i < len(parts) and parts[i]:
        add, dele, path = (parts[i].split("\t") + ["", "", ""])[:3]
        i += 1
        if not path and i + 1 < len(parts):   # rename: "add TAB del TAB" NUL old NUL new
            path, i = parts[i + 1], i + 2
        if path in files:
            files[path]["add"] = int(add) if add.isdigit() else 0
            files[path]["del"] = int(dele) if dele.isdigit() else 0
            files[path]["bin"] = add == "-"
    for path in git(root, "ls-files", "--others", "--exclude-standard").splitlines():
        if path and not _skip(path) and path not in files:
            files[path] = {"path": path, "st": "?", "add": 0, "del": 0}
    return sorted(files.values(), key=lambda f: (_order(f["path"]), f["path"]))


def _order(path: str) -> int:
    ext = Path(path).suffix
    return 0 if ext == ".cs" else 1 if ext in ASSET_EXT else 2


def _plus_path(line: str) -> str | None:
    """Path of a `+++ b/<path>` diff header; None for /dev/null. Git ends the line with a TAB when the path has a
    space, and C-quotes paths with special characters ("b/a\"b.cs")."""
    p = line[4:].rstrip(chr(13)).rstrip(chr(9))  # CR, then the TAB git adds after a path with spaces
    if p.startswith('"') and p.endswith('"'):
        try:
            p = p[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1").decode("utf-8")
        except (UnicodeError, ValueError):
            p = p[1:-1]
    return p[2:] if p.startswith("b/") else None


def _minus_path(line: str) -> str | None:
    """Path of a `--- a/<path>` diff header (same quoting rules as `+++ b/`)."""
    s = line[4:]
    if s.startswith('"a/'):
        return _plus_path('+++ "b/' + s[3:])
    return _plus_path("+++ b/" + s[2:]) if s.startswith("a/") else None


def touched_hunks(root: Path, ref: str) -> dict[str, list[dict]]:
    """path -> hunks of every changed .cs file: {a, b: first/last new line, del: deletion only (a = the line
    before the deletion point), removed: the old lines it took out}. A renamed file is under its new path; a
    deleted file under its old path (its hunk holds every removed line)."""
    out: dict[str, list[dict]] = {}
    cur, old, h = None, None, None
    for line in git(root, "diff", *RENAMES, "-U0", "--no-color", "--no-ext-diff", ref, "--", "*.cs").splitlines():
        if line.startswith("diff --git "):
            cur, old, h = None, None, None
        elif line.startswith("--- ") and h is None:
            old = _minus_path(line)
        elif line.startswith("+++ ") and h is None:
            cur = _plus_path(line) or old    # deleted file: keep what it removed (names of deleted members)
            if cur:
                out.setdefault(cur, [])
        elif cur and (m := HUNK.match(line)):
            start, count = int(m.group(3)), int(m.group(4) or 1)
            h = ({"a": max(start, 1), "b": max(start, 1), "del": True, "removed": []} if count == 0
                 else {"a": start, "b": start + count - 1, "del": False, "removed": []})
            out[cur].append(h)
        elif h is not None and line.startswith("-"):
            h["removed"].append(line[1:])
    return out


def _decls(store, path: str) -> list:
    """Declarations in one file, by first line. A partial type declared in this file and another one appears with
    the lines of its declaration here (maps from indexer 5: nodes.pr)."""
    cols = "rid, id, k, n, c, a, f, fl, l, nin" + "".join(
        f", {c}" if _has_col(store, c) else f", NULL AS {c}" for c in ("le", "sl", "se"))
    con = store.con()
    rows = con.execute(
        f"SELECT {cols} FROM nodes WHERE f=? AND k IN ('class','struct','interface','enum',"
        "'method','ctor','property','field','event','delegate') ORDER BY l", (path,)).fetchall()
    if _has_col(store, "pr"):
        if getattr(store, "_parts", None) is None:      # file -> partial-type parts declared in it (read once)
            store._parts = {}
            for r in con.execute(f"SELECT {cols}, pr FROM nodes WHERE pr IS NOT NULL"):
                for part in json.loads(r["pr"]):
                    # every part but the one the type's own row already stands for
                    if not (r["f"] == part[0] and part[1] == r["l"]):
                        d = {k: r[k] for k in r.keys() if k != "pr"}
                        d.update(f=part[0], l=part[1], le=part[2], sl=part[3], se=part[4])
                        store._parts.setdefault(part[0], []).append(d)
        if path in store._parts:
            rows = sorted(list(rows) + store._parts[path], key=lambda r: r["l"])
    return rows


def _assess(store, r, change: dict) -> dict:
    """Users + risk level of one changed declaration."""
    imp = impact(store, r, deleted=change.get("deleted", False))
    level, why = risk(r, imp, change)
    return {"row": r, "imp": imp, "level": level, "why": why}


def _tag(a: dict) -> str:
    return f"[{a['level']}] " + users_text(a["imp"]) + (" — " + "; ".join(a["why"]) if a["why"] else "")


def _has_col(store, col: str) -> bool:
    if not hasattr(store, "_cols"):
        store._cols = {r[1] for r in store.con().execute("PRAGMA table_info(nodes)")}
    return col in store._cols


SERIALIZE_ATTR = re.compile(r"\b(SerializeField|SerializeReference|NonSerialized|FormerlySerializedAs)\b")
BRACES = {"{", "}", "};", "{}"}


def _is_code(s: str) -> bool:
    s = s.strip()
    return bool(s) and s not in BRACES and not s.startswith(COMMENT)


HEADER_END = re.compile(r"=>|[{=;]")
HEADER_END_CALL = re.compile(r"=>|[{;]")   # methods: `=` may be a default parameter value


def _header_text(s: str, call: bool = False) -> str:
    """A declaration header without its body / initializer and spacing, to compare old and new lines."""
    m = (HEADER_END_CALL if call else HEADER_END).search(s)
    return re.sub(r"\s+", "", s[:m.start()] if m else s)


def _short_name(r) -> str:
    """The name as written in code: a constructor is named after its class."""
    n = r["n"]
    if n in (".ctor", ".cctor") and r["c"]:
        n = r["c"].split(":", 1)[-1].rsplit(".", 1)[-1]
    return n.split("`")[0]


def change_of(r, lines: set[int], del_only: bool, hunks: list[dict], text: list[str] | None, st: str) -> dict:
    """What kind of change one declaration got. lines: its changed (added) lines; hunks: the file's hunks.
      sig      a header line (name, parameters, type, base list) was added/changed — rename or new signature
      attr     a serialize attribute was added/removed above it (SerializeField, FormerlySerializedAs…)
      new      the whole declaration is added (its code lines are all new and no removed line held its name)
      comment  only comments / blank lines / braces changed
      dropped  a type whose only change is deleted lines between members (a member removed?)"""
    lo, hi = r["l"], r["le"] or r["l"]
    sl, se = (r["sl"], r["se"]) if r["sl"] else (lo, lo)
    added = {ln for h in hunks if not h["del"] for ln in range(h["a"], h["b"] + 1)}
    near = [h for h in hunks if h["a"] <= hi and (h["b"] + (1 if h["del"] else 0)) >= lo]   # hunks within lo..hi
    line = (lambda ln: text[ln - 1] if text and 0 < ln <= len(text) else "")
    sig = any(ln in added for ln in range(sl, se + 1))
    if sig and text:
        # One-line members (`int X => a;`, `float y = 1;`): the body shares the header line. Same header text in a
        # removed line → only the body / initializer changed.
        call = r["k"] in ("method", "ctor", "delegate")
        head = _header_text(" ".join(line(ln) for ln in range(sl, se + 1)), call)
        # a header over several lines: the old one = its unchanged lines around the hunk + the removed lines
        old = [" ".join([line(ln) for ln in range(sl, h["a"] + (1 if h["del"] else 0))] + h["removed"]
                        + [line(ln) for ln in range((h["a"] + 1) if h["del"] else (h["b"] + 1), se + 1)])
               for h in near if sl < se]
        sig = not head or not any(_header_text(x, call) == head for x in [t for h in near for t in h["removed"]] + old)
        if sig and r["k"] == "field":
            # `int a, b;` -> `int a;`: the line changed, field a did not — a removed line declares it with the same
            # attributes, modifiers and type (only the other names differ)
            nm = _short_name(r)
            now = [h for ln in range(sl, se + 1) if (h := broken.field_head(line(ln))) and nm in h[1]]
            if now and any((old := broken.field_head(t)) and old[0] == now[0][0] and nm in old[1]
                           and old[1] != now[0][1] for h in near for t in h["removed"]):
                sig = False
    attr_hunks = [h for h in near if h["a"] < sl]
    attr = any(SERIALIZE_ATTR.search(line(ln)) for ln in range(lo, sl) if ln in added) or \
        any(SERIALIZE_ATTR.search(x) for h in attr_hunks for x in h["removed"])
    code = [ln for ln in range(lo, hi + 1) if _is_code(line(ln))] if text else list(range(lo, hi + 1))
    name = re.compile(r"\b" + re.escape(_short_name(r)) + r"\b")
    new = st == "A" or (bool(code) and all(ln in added for ln in code)
                        and not any(name.search(x) for h in near for x in h["removed"]))
    mine = [h for h in near if any(h["a"] <= ln <= h["b"] for ln in lines) or (h["del"] and del_only)]
    comment = bool(text) and not new and all(not _is_code(line(ln)) for ln in lines) and \
        all(not _is_code(x) for h in mine for x in h["removed"])
    dropped = r["k"] in TYPE_KINDS and del_only and not comment
    return {"sig": sig and not new, "attr": attr and not new, "new": new, "comment": comment, "dropped": dropped}


def members_for(decls: list, ranges: list[tuple[int, int, bool]], text: list[str] | None = None) -> list[list]:
    """Declaration rows touched by the line ranges, as [row, first, last, deletion only, changed lines]: for each
    changed line, the innermost declaration whose lines (first..last, body included) contain it. A deletion-only
    hunk sits between two lines and goes to the declaration containing both. Blank lines, lone braces and
    comments between members are not changes to the class (a comment right above a member belongs to it).
    Maps built before end lines were recorded fall back to the old guess."""
    if decls and all(r["le"] for r in decls):
        return _members_exact(decls, ranges, text)
    return _members_guess(decls, ranges)


def _members_exact(decls: list, ranges: list[tuple[int, int, bool]], text: list[str] | None) -> list[tuple]:
    owner: dict[int, int] = {}   # line -> index of the innermost declaration holding it
    lines_needed = set()
    for a, b, del_only in ranges:
        lines_needed.update((a, a + 1) if del_only else range(a, b + 1))
    if not lines_needed:
        return []
    lo_need, hi_need = min(lines_needed), max(lines_needed)
    # Paint outer declarations first, inner ones over them (larger span first; same span: later start wins).
    for i in sorted(range(len(decls)), key=lambda i: (-(decls[i]["le"] - decls[i]["l"]), decls[i]["l"])):
        r = decls[i]
        for ln in range(max(r["l"], lo_need), min(r["le"], hi_need) + 1):
            if ln in lines_needed:
                owner[ln] = i
    hit: dict[str, list] = {}

    def add(i: int, lo: int, hi: int, del_only: bool):
        r = decls[i]
        e = hit.setdefault(r["id"], [r, lo, hi, del_only, set()])
        e[1], e[2], e[3] = min(e[1], lo), max(e[2], hi), e[3] and del_only
        if not del_only:
            e[4].update(range(lo, hi + 1))

    for a, b, del_only in ranges:
        if del_only:
            # innermost declaration holding both a and a+1 (the deletion point between them)
            cands = [i for i, r in enumerate(decls) if r["l"] <= a and r["le"] >= a + 1]
            if cands:
                add(min(cands, key=lambda i: decls[i]["le"] - decls[i]["l"]), a, a, True)
            continue
        for ln in range(a, b + 1):
            i = owner.get(ln)
            if text and 0 < ln <= len(text) and (i is None or decls[i]["k"] in TYPE_KINDS):
                s = text[ln - 1].strip()
                if not s or s in BRACES:
                    continue  # a blank line / a lone brace between members is not a change to the class
                if s.startswith(COMMENT):
                    # a comment right above a declaration (/// summary, // note) belongs to it
                    nxt = ln + 1  # first line after the comment block (1-based)
                    while nxt <= len(text) and text[nxt - 1].strip().startswith(COMMENT):
                        nxt += 1
                    below = [j for j, r in enumerate(decls) if r["l"] == nxt and j != i]
                    if below:
                        i = min(below, key=lambda j: decls[j]["le"] - decls[j]["l"])
            if i is not None:
                add(i, ln, ln, False)
    return sorted(hit.values(), key=lambda e: e[1])


def _members_guess(decls: list, ranges: list[tuple[int, int, bool]]) -> list[tuple]:
    """Old maps (no end lines): last declaration at or before each changed line."""
    hit: dict[str, list] = {}
    lines = [r["l"] for r in decls]
    for a, b, del_only in ranges:
        first = _last_le(lines, a)
        idx = ([first] if first is not None else []) + [i for i, ln in enumerate(lines) if a < ln <= b]
        for i in idx:
            r = decls[i]
            lo, hi = max(a, r["l"]), b
            nxt = next((ln for ln in lines[i + 1:] if ln > r["l"]), None)
            if nxt is not None:
                hi = min(hi, nxt - 1) if nxt - 1 >= lo else lo
            e = hit.setdefault(r["id"], [r, lo, hi, del_only, set()])
            e[1], e[2], e[3] = min(e[1], lo), max(e[2], hi), e[3] and del_only
            if not del_only:
                e[4].update(range(lo, hi + 1))
    return sorted(hit.values(), key=lambda e: e[1])


def _last_le(lines: list[int], x: int) -> int | None:
    lo, hi = 0, len(lines)
    while lo < hi:
        mid = (lo + hi) // 2
        if lines[mid] <= x:
            lo = mid + 1
        else:
            hi = mid
    return lo - 1 if lo else None


def _map_time(store) -> datetime | None:
    try:
        return datetime.fromisoformat(store.meta.get("generated", ""))
    except ValueError:
        return None


AUTO_CHANGED = (re.compile(r"(^|/)ProjectSettings/"), re.compile(r" SDF\.asset$"),
                re.compile(r"crashlytics_build_id\.xml$"), re.compile(r"(^|/)Packages/[^/]+/\.gitignore$"),
                re.compile(r"GvhProjectSettings\.xml$"))


def guid_changed(root: Path, ref: str) -> dict[str, str]:
    """.meta file -> its old guid, for metas whose guid line changed (every reference to that asset breaks)."""
    out, cur = {}, None
    for line in git(root, "diff", "--no-renames", "-U0", "--no-color", ref, "--", "*.meta").splitlines():
        if line.startswith("diff --git "):
            cur = None
        elif line.startswith("+++ "):
            cur = _plus_path(line)
        elif cur and line.startswith("-guid:"):
            out[cur] = line[6:].strip()
    return out


def flags(root: Path, f: dict, paths: dict, guid: dict[str, str]) -> list[str]:
    path, st = f["path"], f["st"]
    out = []
    if any(rx.search(path) for rx in AUTO_CHANGED):
        out.append("hay bị Editor/SDK tự đổi — có thuộc task không?")
    if "/Assets/" in "/" + path and not path.endswith(".meta"):
        if st in ("A", "?") and not (root / (path + ".meta")).exists():
            out.append("THIẾU .meta → mỗi máy sinh GUID khác")
    if path.endswith(".meta"):
        asset = path[:-5]
        if st == "D" and (root / asset).exists():
            out.append("XÓA .meta nhưng asset còn → GUID mới, tham chiếu gãy")
        if path in guid:
            out.append("ĐỔI GUID → mọi tham chiếu tới asset này gãy")
        if st in ("A", "?") and asset not in paths and not (root / asset).exists():
            out.append(".meta mồ côi (không có asset)")
    return out


def _group(path: str, prefix: str) -> str:
    parts = path.split("/")[:-1]
    if not parts:
        return "(gốc repo)"
    keep = 6 if prefix and path.startswith(prefix) else 2
    return "/".join(parts[:keep]) + "/"


MAX_FIRST = 10


def _read_lines(disk: Path) -> list[str] | None:
    try:
        return disk.read_bytes().decode("utf-8-sig", errors="replace").splitlines() if disk.is_file() else None
    except OSError:
        return None


def _rename_note(decls: list, path: str) -> list[str]:
    """A MonoBehaviour / ScriptableObject file renamed: Unity finds the script's class by the file name."""
    stem = Path(path).stem
    # abstract / generic scripts are never attached, so their file name does not matter
    unity = [r for r in decls if r["k"] == "class" and {"unity-component", "unity-so"} & set((r["fl"] or "").split(","))
             and "abstract" not in (r["fl"] or "").split(",") and "`" not in r["n"]]
    if unity and not any(r["n"] == stem for r in unity):
        return [f"  ⚠ đổi tên file: không còn class nào tên {stem} ({', '.join(r['n'] for r in unity[:3])}) → "
                "Unity báo Missing script ở mọi prefab/scene gắn script này"]
    return []


def _code_file(store, f: dict, hunks: list[dict]) -> tuple[list[str], list[dict]]:
    """Text lines for one changed .cs file + the assessment of each declaration it changed."""
    path, st = f["path"], f["st"]
    decls = _decls(store, path)
    if st in ("D", "?"):
        if not decls:
            return (["  (chưa có trong bản đồ: dựng lại bản đồ để thấy ai dùng)" if st == "?"
                     else "  (bản đồ không còn khai báo nào của file này)"], [])
        # a new file: every line of each declaration is added (rules check them); a deleted one: none
        found = [dict(_assess(store, r, {"new": st == "?", "deleted": st == "D"}), path=path,
                      lines=set(range(r["l"], (r["le"] or r["l"]) + 1)) if st == "?" else set(),
                      deleted=st == "D") for r in decls]
        more = f" … còn {len(found) - MAX_MEMBERS}" if len(found) > MAX_MEMBERS else ""
        if st == "D":
            return (["  khai báo bị xóa (theo bản đồ): " + ", ".join(
                f"{a['row']['id']} [{a['level']}] ({users_text(a['imp'])})" for a in found[:MAX_MEMBERS]) + more],
                found)
        lines = [f"  file mới, {len(found)} khai báo: " + ", ".join(
            f"{a['row']['id']} ({users_text(a['imp'])})" for a in found[:MAX_MEMBERS]) + more]
        lonely = [a for a in found if a["why"] and a["why"][-1].startswith("chưa thấy ai")]
        if lonely:
            lines.append(f"  chưa thấy ai gọi/gắn ({len(lonely)}): " + ", ".join(
                a["row"]["id"] for a in lonely[:MAX_MEMBERS]) + (" …" if len(lonely) > MAX_MEMBERS else ""))
        return lines, found
    text = _read_lines(store.root / path)
    touched = members_for(decls, [(h["a"], h["b"], h["del"]) for h in hunks], text)
    lines = ["  (không gắn được dòng đổi vào khai báo nào)"] if not touched and decls and hunks else []
    if st == "R":
        lines += _rename_note(decls, path)
    found = [(r, a, b, del_only, dict(_assess(store, r, change_of(r, hit, del_only, hunks, text, st)), path=path,
                                      lines=hit))
             for r, a, b, del_only, hit in touched]
    for r, a, b, del_only, info in found[:MAX_MEMBERS]:
        rng = f"dòng {a}" if a == b else f"dòng {a}–{b}"
        span = f"{r['l']}–{r['le']}" if r["le"] and r["le"] != r["l"] else f"{r['l']}"
        lines.append(f"  · {r['id']} [{r['k']}] khai báo dòng {span} · đổi {rng}"
                     + (" (chỉ xóa dòng)" if del_only else "") + f" · {_tag(info)}")
    if len(found) > MAX_MEMBERS:
        rest = Counter(x[4]["level"] for x in found[MAX_MEMBERS:])
        lines.append(f"  · … còn {len(found) - MAX_MEMBERS} khai báo bị chạm ("
                     + ", ".join(f"{lv} {rest[lv]}" for lv in LEVELS if rest[lv]) + "; xem map_diff)")
    return lines, [x[4] for x in found]
RISK_NOTE = ("Mức rủi ro (theo bản đồ, không chạy code): CAO/VỪA xem trước; CHƯA RÕ = bản đồ không thấy ai dùng, "
             "KHÔNG có nghĩa là an toàn; MỚI = khai báo do thay đổi thêm vào.")


def summary(assessed: list[tuple[str, dict]]) -> list[str]:
    """Count per level and the CAO / VỪA declarations to look at first."""
    if not assessed:
        return []
    count = Counter(a["level"] for _, a in assessed)
    out = ["Rủi ro: " + " · ".join(f"{lv} {count[lv]}" for lv in LEVELS if count[lv]), RISK_NOTE]
    first = [(p, a) for p, a in assessed if a["level"] in ("CAO", "VỪA")]
    first.sort(key=lambda x: (x[1]["level"] != "CAO", -(x[1]["imp"]["users"] + x[1]["imp"]["via_base"])))
    if first:
        out.append(f"Xem trước ({len(first)}):")
        out += [f"- [{a['level']}] {a['row']['id']} @ {p}:{a['row']['l']} · {users_text(a['imp'])}"
                + (" — " + "; ".join(a["why"]) if a["why"] else "") for p, a in first[:MAX_FIRST]]
        if len(first) > MAX_FIRST:
            out.append(f"- … còn {len(first) - MAX_FIRST} (trong danh sách theo file bên dưới)")
    return out


MAX_WIRING = 15


def wiring(store, root: Path, ref: str, files: list[dict], hunks: dict, guid: dict) -> list[str]:
    """Unity wiring this change breaks (broken.py), plus broken wiring already in the files it touched."""
    if not _has_table(store, "broken"):
        return ["(Bản đồ cũ chưa có danh sách dây Unity treo: chạy `codemap.py build` để kiểm dây bị đứt.)"]
    try:
        found, before = broken.check(store, root, ref, files, hunks, guid)
    except broken.subprocess.SubprocessError:
        return []
    out = []
    if found:
        found.sort(key=lambda x: LEVELS.index(x["level"]))
        out.append(f"Dây Unity bị đứt do thay đổi ({len(found)}) — compiler không bắt được:")
        for x in found[:MAX_WIRING]:
            pl = x["places"]
            where = ", ".join(pl[:3]) + (f" … (+{len(pl) - 3} chỗ)" if len(pl) > 3 else "")
            out.append(f"- [{x['level']}] {x['what']}" + (f" ×{len(pl)}" if len(pl) > 1 else "")
                       + f" @ {where} — {x['why']}")
        if len(found) > MAX_WIRING:
            out.append(f"- … còn {len(found) - MAX_WIRING}")
    if before:
        out.append(f"Dây Unity treo sẵn trong file vừa sửa ({len(before)}, không do thay đổi này): "
                   + "; ".join(f"{x['what']} @ {x['where']}" for x in before[:5]) + (" …" if len(before) > 5 else ""))
    return out


def changes(store, base: str | None = None) -> str:
    root = store.root
    ref, label, commits = resolve(root, base)
    files = changed_files(root, ref)
    if not files:
        return f"Không có thay đổi ({label})." + ("" if base else " Muốn xem thay đổi của nhánh thì gọi lại với base, ví dụ base='main'.")
    project = (store.meta.get("project") or "").strip("/")
    prefix = project + "/" if project and project != "." else ""
    hunks = touched_hunks(root, ref)
    guid = guid_changed(root, ref)
    paths = {f["path"]: f for f in files}
    gen = _map_time(store)
    stale = []
    code = [f for f in files if f["path"].endswith(".cs") and f["path"].startswith(prefix)]
    asset = [f for f in files if Path(f["path"]).suffix in ASSET_EXT and f["path"].startswith(prefix)]
    other = [f for f in files if f not in code and f not in asset]
    out = [f"Thay đổi: {label} · {len(files)} file (code {len(code)}, asset {len(asset)}, khác {len(other)})"
           f" · +{sum(f['add'] for f in files)} −{sum(f['del'] for f in files)}"]
    if commits:
        out.append(f"Commit trong phạm vi ({len(commits)}{'+' if len(commits) >= 25 else ''}):")
        out += [f"- {c}" for c in commits[:12]] + ([f"- … còn {len(commits) - 12}"] if len(commits) > 12 else [])
    body = []
    assessed: list[tuple[str, dict]] = []   # (path, assessment) of every changed declaration

    def head(f: dict) -> str:
        size = "" if f["st"] == "?" else " nhị phân" if f.get("bin") else f" +{f['add']} −{f['del']}"
        fl = flags(root, f, paths, guid)
        name = f"{f['old']} → {f['path']}" if f.get("old") else f["path"]
        return f"- [{STATUS_VI.get(f['st'], f['st'])}] {name}{size}" + "".join(f" ⚠ {x}" for x in fl)

    if code:
        body.append(f"Code ({len(code)}):")
    for i, f in enumerate(code):
        # every code file is assessed (the "Rủi ro" counts cover all); only the first MAX_FILES are listed
        disk = root / f["path"]
        if gen and disk.is_file() and datetime.fromtimestamp(disk.stat().st_mtime) > gen:
            stale.append(f["path"])
        lines, found = _code_file(store, f, hunks.get(f["path"], []))
        assessed += [(f["path"], a) for a in found]
        if i < MAX_FILES:
            body += [head(f)] + lines
    if len(code) > MAX_FILES:
        body.append(f"- … còn {len(code) - MAX_FILES} file code")
    if asset:
        body.append(f"Asset ({len(asset)}):")
        flagged = [f for f in asset if flags(root, f, paths, guid)]
        shown = (flagged + [f for f in asset if f not in flagged])[:MAX_FILES]
        body += [head(f) for f in shown]
        if len(asset) > len(shown):
            body.append(f"- … còn {len(asset) - len(shown)} asset")
    if other:
        groups: dict[str, list] = {}
        for f in other:
            groups.setdefault(_group(f["path"], prefix), []).append(f)
        body.append(f"Khác ({len(other)}, gom theo thư mục):")
        for g, fs in sorted(groups.items(), key=lambda x: -len(x[1]))[:12]:
            sts = ", ".join(f"{STATUS_VI.get(k, k)} {sum(1 for f in fs if f['st'] == k)}"
                            for k in sorted({f['st'] for f in fs}))
            if len(fs) <= 2:
                body += [head(f) for f in fs]
            else:
                body.append(f"- {g} {len(fs)} file ({sts})")
        if len(groups) > 12:
            body.append(f"- … còn {len(groups) - 12} thư mục")
    out.append(f"Bản đồ dựng lúc {store.meta.get('generated', '?')[:19]}.")
    if stale:
        out.append(f"CẢNH BÁO: {len(stale)} file .cs sửa sau khi dựng bản đồ → dòng/khai báo bị chạm có thể lệch, "
                   "file mới có thể chưa có trong bản đồ. Đề xuất người dùng chạy `codemap.py build` rồi hỏi lại.")
    if code and (not _has_col(store, "sl") or store.meta.get("indexer", "1") == "1"):
        out.append("CẢNH BÁO: bản đồ dựng bằng bản cũ của công cụ → mức rủi ro kém chính xác (thiếu dòng tên khai "
                   "báo, override/interface). Đề xuất người dùng chạy `codemap.py build` một lần.")
    out += summary(assessed)
    out += wiring(store, root, ref, files, hunks, guid)
    items = [a for _, a in assessed]
    out += rules.unity_rules(store, items)
    out += rules.dead_by_change(store, hunks, items)
    out += flow.changes_text(store, items)
    out += body
    out.append("Tiếp: map_diff(path) để đọc nội dung đổi; map_impact(id) / map_usages(id) để xem ai dùng khai báo bị "
               "chạm; map_trace(id) để thấy đường chạy từ điểm vào tới nó.")
    return "\n".join(out)


def context(store, base: str | None = None, tokens: int = 1500) -> str:
    """map_context: the declarations around the changed ones, ranked, as header lines within a token budget."""
    import context as ctx_mod
    root = store.root
    ref, label, _ = resolve(root, base)
    project = (store.meta.get("project") or "").strip("/")
    prefix = project + "/" if project and project != "." else ""
    code = [f for f in changed_files(root, ref) if f["path"].endswith(".cs") and f["path"].startswith(prefix)]
    if not code:
        return f"Không có file code nào đổi ({label})."
    hunks = touched_hunks(root, ref)
    items = [a for f in code for a in _code_file(store, f, hunks.get(f["path"], []))[1]]
    return ctx_mod.pack(store, items, max(300, min(int(tokens or 1500), 8000)), label)


def diff(store, path: str, base: str | None = None) -> str:
    root = store.root
    ref, label, _ = resolve(root, base)
    path = path.strip().replace("\\", "/")
    rootp = root.as_posix().rstrip("/") + "/"
    if path.lower().startswith(rootp.lower()):
        path = path[len(rootp):]
    files = {f["path"]: f for f in changed_files(root, ref)}
    if path not in files:
        near = [p for p in files if p.endswith("/" + path.lstrip("/"))]
        if len(near) != 1:
            return (f"'{path}' không nằm trong danh sách file đổi ({label}). Dùng đúng đường dẫn mà map_changes in ra."
                    + (f" Gần giống: {', '.join(near[:5])}" if near else ""))
        path = near[0]
    f = files[path]
    if f["st"] == "?":
        return f"{path} là file mới chưa track: dùng Read để đọc toàn bộ nội dung."
    text = git(root, "diff", *RENAMES, "-U3", "--no-color", "--no-ext-diff", ref, "--",
               *([f["old"], path] if f.get("old") else [path]))
    lines = text.splitlines()
    head = f"Diff {path} ({label}, +{f['add']} −{f['del']}):"
    if len(lines) > MAX_DIFF_LINES:
        return head + "\n" + "\n".join(lines[:MAX_DIFF_LINES]) + \
            f"\n… cắt bớt {len(lines) - MAX_DIFF_LINES} dòng diff; Read file (dòng theo các @@ ở trên) để xem phần còn lại."
    return head + "\n" + (text.rstrip() or "(không có nội dung khác: có thể chỉ đổi quyền file/line ending)")
