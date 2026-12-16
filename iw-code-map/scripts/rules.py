"""Checks on the lines a change added or removed, helped by the code map (read-only; used by map_changes).

  unity_rules(store, items)       Unity pitfalls in ADDED lines only (old code is not judged):
                                    - lookups / loads in code that runs every frame (GetComponent, Find…, Camera.main,
                                      Resources.Load, AddComponent): in Update / LateUpdate / FixedUpdate / OnGUI, or
                                      in a method such a method calls (up to PER_FRAME_STEPS calls, through the map)
                                    - allocations / LINQ / string building / Debug.Log in that code (garbage every frame)
                                    - an event subscribed (`+=`, AddListener) that no member of the class unsubscribes
                                      (`-=`, RemoveListener): the subscriber stays alive / is called after Destroy
  dead_by_change(store, hunks, items)
                                  methods / properties nobody uses any more because the change removed their last
                                  call (the map must be built after the change: `changes` warns when it is not)
items: the assessments map_changes made ({row, imp, level, why, path, lines: added lines of the declaration}).
"""
from __future__ import annotations

import re
from collections import Counter

from impact import PER_FRAME, flags_of, impact

PER_FRAME_STEPS = 3
MAX_SHOWN = 12

LOOKUP = re.compile(r"\b(GetComponents?(?:InChildren|InParent)?\s*[<(]|GameObject\.Find\w*\s*\(|"
                    r"Find(?:First|Any)?Objects?(?:Of|By)Type\b|Camera\.main\b|Resources\.Load\w*\s*[<(]|"
                    r"AddComponent\s*[<(]|transform\.Find\s*\()")
ALLOC = re.compile(r"(\bnew\s+(?:List|Dictionary|HashSet|Queue|Stack|StringBuilder)\s*<|\bnew\s+[A-Za-z_][\w.]*\s*\[|"
                   r"\.(?:ToList|ToArray|ToDictionary|Where|Select|OrderBy|OrderByDescending|GroupBy)\s*\(|"
                   r"\bstring\.(?:Format|Concat|Join)\s*\()")   # not Debug.Log / $"…": mostly error paths, too noisy
SUB = re.compile(r"\b([A-Za-z_]\w*)\s*\+=(?!=)|\b([A-Za-z_]\w*)\s*\.\s*AddListener\s*\(")
LAMBDA_SUB = re.compile(r"\+=\s*(?:\([^)]*\)|[A-Za-z_]\w*)\s*=>|AddListener\s*\(\s*(?:\([^)]*\)|[A-Za-z_]\w*)\s*=>")
CALL = re.compile(r"(?<![\w.])(?:([A-Za-z_]\w*)\s*\.\s*)?([A-Za-z_]\w*)\s*(?:<[^<>()]*>)?\s*\(")
GROUP = re.compile(r"(?:\+=|-=|AddListener\s*\(|RemoveListener\s*\()\s*(?:([A-Za-z_]\w*)\s*\.\s*)?([A-Za-z_]\w*)\s*[);]")
KEYWORDS = {"if", "for", "foreach", "while", "switch", "catch", "using", "return", "new", "typeof", "nameof", "sizeof",
            "default", "base", "this", "lock", "fixed", "when", "checked", "unchecked", "await", "throw", "get", "set"}


def _code_part(line: str) -> str:
    """The line without a trailing // comment and string contents (good enough to look for calls)."""
    s = re.sub(r'"(?:\\.|[^"\\])*"', '""', line)
    i = s.find("//")
    return s[:i] if i >= 0 else s


def _read(store, path: str, cache: dict) -> list[str]:
    if path not in cache:
        p = store.root / path
        try:
            cache[path] = p.read_bytes().decode("utf-8-sig", errors="replace").splitlines() if p.is_file() else []
        except OSError:
            cache[path] = []
    return cache[path]


def per_frame_caller(store, rid: int, steps: int = PER_FRAME_STEPS) -> str | None:
    """Name of an Update-like method that runs rid within `steps` plain calls (reading a property runs its getter),
    or None."""
    con, seen, frontier = store.con(), {rid}, [rid]
    for _ in range(steps):
        if not frontier:
            break
        q = ",".join("?" * len(frontier))
        nxt = []
        for src, n, fl, c in con.execute(
                f"SELECT s.rid, s.n, s.fl, s.c FROM edges e JOIN nodes s ON s.rid=e.src JOIN nodes d ON d.rid=e.dst "
                f"WHERE e.dst IN ({q}) AND (e.kind='calls' OR (e.kind='uses' AND d.k='property'))", frontier):
            if src in seen:
                continue
            seen.add(src)
            if n in PER_FRAME and "unity-message" in (fl or "").split(","):
                return (c or "").split(":", 1)[-1].rsplit(".", 1)[-1] + "." + n
            nxt.append(src)
        frontier = nxt[:500]
    return None


def unity_rules(store, items: list[dict]) -> list[str]:
    found: list[str] = []
    texts: dict[str, list[str]] = {}
    events_checked: set[tuple[int, int]] = set()
    con = store.con()
    for a in items:
        r, lines = a["row"], sorted(a.get("lines") or ())
        if not lines or r["k"] not in ("method", "ctor", "property") or a.get("deleted"):
            continue
        text = _read(store, a["path"], texts)
        added = [(ln, _code_part(text[ln - 1])) for ln in lines if 0 < ln <= len(text)
                 and not text[ln - 1].strip().startswith(("//", "/*", "*"))]
        if not added:
            continue
        # 1-2: work every frame
        lookups = [(ln, m.group(1)) for ln, s in added for m in [LOOKUP.search(s)] if m]
        allocs = [(ln, m.group(1)) for ln, s in added for m in [ALLOC.search(s)] if m]
        if lookups or allocs:
            fl = flags_of(r)
            frame = f"{r['n']} (chạy mỗi frame)" if "unity-message" in fl and r["n"] in PER_FRAME else None
            if frame is None:
                caller = per_frame_caller(store, r["rid"])
                frame = f"gọi từ {caller} (mỗi frame)" if caller else None
            if frame:   # one line per method: where, what (×count), the first line
                name = f"{(r['c'] or '').split(':', 1)[-1].rsplit('.', 1)[-1]}.{r['n']}"
                for hits, level, advice in ((lookups, "VỪA", "tìm/nạp lại mỗi lần chạy → lưu sẵn (Awake/Start) rồi dùng lại"),
                                            (allocs, "THẤP", "cấp phát mỗi lần chạy → rác GC, cân nhắc dùng lại bộ đệm")):
                    if hits:
                        what = Counter(re.sub(r"\s+", " ", w).rstrip("(< ") for _ln, w in hits)
                        found.append(f"- [{level}] {a['path']}:{hits[0][0]} {name} ({frame}): "
                                     + ", ".join(f"`{w}`" + (f" ×{n}" if n > 1 else "") for w, n in what.most_common(4))
                                     + f" — {advice} (nếu đúng là chạy mỗi frame)")
        # 3: event subscribed, never unsubscribed by the class
        owner = store.owner.get(r["rid"], r["rid"])
        subs = {x["n"]: x for x in con.execute(
            "SELECT d.rid, d.n, d.id, d.k FROM edges e JOIN nodes d ON d.rid=e.dst WHERE e.src=? AND e.kind='subscribes'",
            (r["rid"],))}
        for ln, s in added:
            for m in SUB.finditer(s):
                name = m.group(1) or m.group(2)
                ev = subs.get(name)
                if ev is None or (owner, ev["rid"]) in events_checked:
                    continue
                events_checked.add((owner, ev["rid"]))
                members = [owner] + store.members.get(owner, [])
                q = ",".join("?" * len(members))
                undone = con.execute(f"SELECT 1 FROM edges WHERE kind='unsubscribes' AND dst=? AND src IN ({q}) LIMIT 1",
                                     [ev["rid"], *members]).fetchone()
                lam = bool(LAMBDA_SUB.search(s))
                if undone and not lam:
                    continue
                cls = con.execute("SELECT fl FROM nodes WHERE rid=?", (owner,)).fetchone()
                unity = cls is not None and "unity-component" in (cls["fl"] or "").split(",")
                why = ("đăng ký bằng lambda nên không hủy được (-= lambda mới không khớp)" if lam
                       else "class không có chỗ nào hủy đăng ký (-= / RemoveListener)")
                found.append(f"- [{'VỪA' if unity else 'THẤP'}] {a['path']}:{ln} đăng ký event `{name}` — {why}"
                             + (" → object bị Destroy vẫn bị gọi / không được giải phóng; thường hủy ở OnDisable/OnDestroy"
                                if unity else " → giữ object sống lâu hơn cần"))
    if not found:
        return []
    out = [f"Luật Unity trên dòng thêm ({len(found)}) — chỉ xét dòng mới, theo bản đồ:"] + found[:MAX_SHOWN]
    if len(found) > MAX_SHOWN:
        out.append(f"- … còn {len(found) - MAX_SHOWN}")
    return out


def dead_by_change(store, hunks: dict, items: list[dict]) -> list[str]:
    """Methods / properties the change left with no user: a removed line called them and the map (built after the
    change) finds nobody using them now. Unity-called, Inspector-wired, override / interface members are left out."""
    texts: dict[str, list[str]] = {}
    new_rids = {a["row"]["rid"] for a in items if a["level"] == "MỚI"}
    called: dict[str, list[tuple[str, str | None]]] = {}   # name -> [(path of the removed call, qualifier)]
    removed_text: dict[str, str] = {}
    for path, hs in hunks.items():
        text = _read(store, path, texts)
        removed_text[path] = "\n".join(x for h in hs for x in h["removed"]) + "\n" + "\n".join(text)
        words = set()
        for h in hs:
            if not h["del"]:
                for ln in range(h["a"], h["b"] + 1):
                    if 0 < ln <= len(text):
                        words.update(re.findall(r"[A-Za-z_]\w*", _code_part(text[ln - 1])))
        for h in hs:
            for line in h["removed"]:
                s = _code_part(line)
                if s.strip().startswith(("//", "/*", "*")):
                    continue
                for rx in (CALL, GROUP):
                    for m in rx.finditer(s):
                        name = m.group(2)
                        if name in KEYWORDS or name in words or s[:m.start()].rstrip().endswith("new"):
                            continue
                        called.setdefault(name, []).append((path, m.group(1)))
    if not called:
        return []
    con, found = store.con(), []
    names = list(called)
    rows = []
    for i in range(0, len(names), 900):
        chunk = names[i:i + 900]
        rows += con.execute(f"SELECT * FROM nodes WHERE k IN ('method','property') AND n IN ({','.join('?' * len(chunk))})",
                            chunk).fetchall()
    by_name: dict[str, list] = {}
    for r in rows:
        by_name.setdefault(r["n"], []).append(r)
    for name, cands in by_name.items():
        sites = called[name]
        for r in cands:
            fl = flags_of(r)
            if r["rid"] in new_rids or {"unity-message", "entry", "test", "override", "iface", "abstract"} & fl:
                continue
            cls = (r["c"] or "").split(":", 1)[-1].rsplit(".", 1)[-1].split("`")[0]
            # whose call was removed: same file, `Class.Name(` written, or the only project member with that name
            # in a file that names its class (else it was likely a Unity / library method of the same name)
            site = next((p for p, q in sites if (p == r["f"] and q in (None, "this", "base", cls)) or q == cls
                         or (len(cands) == 1 and re.search(r"\b" + re.escape(cls) + r"\b", removed_text.get(p, "")))),
                        None)
            if site is None:
                continue
            imp = impact(store, r)
            if imp["users"] or imp["via_base"] or any(imp["unity"].values()):
                continue
            # an overload of the same name still in use: the removed call may have been to that one
            if any(o["rid"] != r["rid"] and o["c"] == r["c"] and impact(store, o)["users"] for o in cands):
                continue
            found.append(f"- {r['id']} @ {r['f']}:{r['l']} — lời gọi bị xóa ở {site}, giờ không thấy ai dùng")
    if not found:
        return []
    out = [f"Có thể thành code chết do thay đổi ({len(found)}) — xóa luôn nếu đúng là thừa (bản đồ không thấy "
           "reflection/chuỗi ghép):"] + found[:MAX_SHOWN]
    if len(found) > MAX_SHOWN:
        out.append(f"- … còn {len(found) - MAX_SHOWN}")
    return out
