"""Short plain-text summaries of the code map, for the AI chat (context block + MCP tool answers).

Kept compact on purpose: every line costs tokens. Paths are relative to the project root. Answers about one node
end with what the map may be missing for it ("Có thể thiếu") and a warning when files changed after the map was
built, so the AI does not read "nobody uses it" as a fact.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime

from map_db import ASSET_KINDS, DATA_KINDS, TYPE_KINDS

KIND_VI = {
    "calls": "gọi hàm", "creates": "tạo mới (new)", "references": "truyền hàm làm callback",
    "subscribes": "đăng ký event", "unsubscribes": "hủy đăng ký event", "handles": "xử lý event",
    "raises": "phát event", "inherits": "kế thừa", "implements": "implement", "overrides": "override",
    "type-ref": "nhắc tên class (GetComponent, typeof, ép kiểu…)", "field-type": "kiểu của field", "attaches": "gắn script (prefab/scene)",
    "inspector": "event Inspector gọi tới", "anim-event": "Animation Event gọi tới", "nests": "prefab lồng",
    "string-call": "gọi bằng chuỗi (Invoke/StartCoroutine/SendMessage, khớp theo tên — gần đúng)",
    "res-load": "nạp bằng Resources.Load(\"đường dẫn\")",
    "uses": "đọc/ghi field",
}
ACC_VI = {1: "đọc", 2: "ghi", 3: "đọc + ghi"}   # uses edges, indexer 5+


# ---- names as people (and shells) type them ----------------------------------------------------------------------
_ALIASES = {"bool": "boolean", "byte": "byte", "sbyte": "sbyte", "char": "char", "decimal": "decimal",
            "double": "double", "float": "single", "int": "int32", "uint": "uint32", "long": "int64",
            "ulong": "uint64", "short": "int16", "ushort": "uint16", "object": "object", "string": "string"}


def _split_top(s: str) -> list[str]:
    """Split on commas outside <>, (), {}, []."""
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "<({[":
            depth += 1
        elif ch in ">)}]":
            depth -= 1
        elif ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


def _simple_type(t: str) -> str:
    """`ref System.Collections.Generic.List{System.Int32}` / `List<int>` -> 'list'; a type parameter -> '*'."""
    t = re.sub(r"^(?:ref|out|in|params|this)\s+", "", t.strip()).rstrip("@&")
    if re.fullmatch(r"`+\d+", t):
        return "*"
    prev = None
    while prev != t:
        prev, t = t, re.sub(r"[<{][^<>{}]*[>}]", "", t)
    t = t.replace("[]", "").replace("?", "").split(".")[-1].strip().lower()
    return _ALIASES.get(t, t)


def _param_type(p: str) -> str:
    """The type of one parameter as typed: `string name = "a"` / `ref int x` / `List<int>` -> its _simple_type."""
    p = re.sub(r"^(?:ref|out|in|params|this)\s+", "", p.split("=", 1)[0].strip())
    m = re.match(r"^(.*\S)\s+[A-Za-z_@]\w*$", p)     # `Type name`: drop the name (brackets of Type stay balanced)
    if m and m.group(1).count("<") == m.group(1).count(">") and m.group(1).count("(") == m.group(1).count(")"):
        p = m.group(1)
    return _simple_type(p)


def _plain(nid: str) -> str:
    """`M:PopupBase`1.Hide(System.Boolean)` -> `PopupBase.Hide`."""
    return re.sub(r"`+\d+", "", nid.split(":", 1)[-1].split("(")[0])


def resolve(store, what: str) -> tuple[str | None, list[str]]:
    """An id as it is, or the best match for a name typed loosely: `UIHelper.ShowPopup<T>`, `CheckLogin(bool)`,
    `PopupBase<T>.Hide`, `Play(string name, float volume)`, an id without its `` `1 `` / with C# type names.
    The dotted name typed must end the node's name (`NoSuchClass.Hide` finds nothing); with parameters, only a
    member whose parameter types match is taken. -> (id or None, other candidates)."""
    what = (what or "").strip()
    if store.row(what) is not None:
        return what, []
    s = what.strip("'\"")
    if store.row(s) is not None:
        return s, []
    params = None
    m = re.match(r"^([^(]*)\((.*?)\)?\s*;?$", s)
    if m:
        s, params = m.group(1), [_param_type(p) for p in _split_top(m.group(2))]
    s = re.sub(r"^[TMPFEN]:", "", s.strip())
    prev = None
    while prev != s:
        prev, s = s, re.sub(r"<[^<>]*>", "", s)
    s = re.sub(r"`+\d+", "", s).strip(". ")
    if not s:
        return None, []
    found = [h["id"] for h in store.search(s, "", 40)["items"]]
    hits = [h for h in found if ("." + _plain(h)).endswith("." + s)]
    if params is not None:
        def same(nid: str) -> bool:
            pm = re.search(r"\((.*)\)$", nid)
            got = [_simple_type(x) for x in _split_top(pm.group(1))] if pm else []
            return len(got) == len(params) and all(g == "*" or g == w for g, w in zip(got, params))
        exact = [h for h in hits if same(h)]
        if not exact:
            return None, (hits or found)[:4]
        hits = exact + [h for h in hits if h not in exact]
    if not hits:
        return None, found[:4]
    return hits[0], hits[1:4]


def where(d: dict, line: int | None = None) -> str:
    return f"{d['f']}:{line or (d['l'] if 'l' in d.keys() else None) or 1}"   # a dict or a sqlite3.Row


def node_line(d: dict) -> str:
    extra = f" · {d.get('nin', 0)} chỗ dùng" if d.get("nin") else ""
    return f"{d['id']} [{d['k']}] {where(d)}{extra}"


def _kinds(kinds: dict) -> str:
    return ", ".join(f"{KIND_VI.get(k, k)} ×{n}" if n > 1 else KIND_VI.get(k, k)
                     for k, n in sorted(kinds.items(), key=lambda x: -x[1]))


# ---- what a result may be missing (completeness) and a map older than the files (staleness) ----------------------
STALE_TTL = 30          # seconds a file scan is reused (one chat turn makes several calls)
STALE_EXT = (".cs", ".prefab", ".unity", ".asset", ".controller", ".anim")


def newer_files(project, t: float, exts: tuple = STALE_EXT, dirs: bool = False):
    """Yield code / Unity files under Assets/ and Packages/ (embedded packages) changed after time t; with dirs,
    also folders whose list of files changed after t (a file added, deleted or renamed there).
    Skips folders Unity ignores (".name", "name~"), like the indexer does."""
    stack = [os.path.join(project, "Assets"), os.path.join(project, "Packages")]
    while stack:
        try:
            it = os.scandir(stack.pop())
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not e.name.startswith(".") and not e.name.endswith("~"):
                            stack.append(e.path)
                            # os.stat, not e.stat(): on Windows the listing keeps a folder's old time after a
                            # file inside it is deleted
                            if dirs and os.stat(e.path).st_mtime > t:
                                yield e.path
                    elif e.name.endswith(exts) and e.stat().st_mtime > t:
                        yield e.path
                except OSError:
                    pass


def stale_files(store) -> list[str]:
    """Code / Unity files under Assets/ edited after the map was built (paths from the repo root)."""
    now = time.time()
    cached = getattr(store, "_stale", None)
    if cached and now - cached[0] < STALE_TTL:
        return cached[1]
    try:
        built = datetime.fromisoformat(store.meta.get("generated", "")).timestamp()
    except ValueError:
        return []
    project = store.root / (store.meta.get("project") or "")
    out = [os.path.relpath(fp, store.root).replace("\\", "/") for fp in newer_files(project, built)]
    store._stale = (now, sorted(out))
    return store._stale[1]


def stale_note(store, row=None) -> str | None:
    files = stale_files(store)
    if not files:
        return None
    code = sum(1 for f in files if f.endswith(".cs"))
    mine = row is not None and any(x in files for x in [row["f"], *(row["fp"] or "").split("\n")] if x)
    names = ", ".join(f.rsplit("/", 1)[-1] for f in files[:3]) + (" …" if len(files) > 3 else "")
    return (f"⚠ Bản đồ cũ: {len(files)} file ({code} .cs) sửa sau khi dựng ({names})"
            + ("; file của nút này cũng đã sửa → dòng/chỗ dùng có thể lệch" if mine else "")
            + ". Kết quả có thể thiếu hoặc lệch: đề xuất người dùng dựng lại (`codemap.py build` hoặc nút cam "
              "\"Dựng lại\" trên web).")


def _stats(store) -> dict:
    if not hasattr(store, "_stats_cache"):
        try:
            store._stats_cache = json.loads(store.meta.get("stats") or "{}")
        except ValueError:
            store._stats_cache = {}
    return store._stats_cache


def gaps(store, row, users: int | None = None, via_base: bool = True) -> list[str]:
    """Why the uses the map lists for a node may be fewer than the real ones."""
    import impact as imp_mod   # local: keep map_text importable on its own
    fl = imp_mod.flags_of(row)
    k = row["k"]
    out = []
    via = 0
    if "unity-message" in fl:
        out.append("Unity tự gọi theo tên (không có dòng gọi trong code)")
    if "entry" in fl:
        out.append("Unity/Editor tự gọi qua attribute ([RuntimeInitializeOnLoadMethod], [MenuItem]…)")
    if "test" in fl:
        out.append("Test Runner gọi")
    if via_base and k not in TYPE_KINDS and k not in ASSET_KINDS and {"override", "iface"} & fl:
        if imp_mod.base_chain(store, row["rid"]):
            via = imp_mod.impact(store, row)["via_base"]
            if via:
                out.append(f"+{via} chỗ gọi hàm gốc ở class cha/interface có thể chạy tới đây "
                           "(map_impact / map_trace có tính)")
        else:
            out.append("override/implement class hoặc interface ngoài project: Unity/thư viện gọi, bản đồ không thấy")
    errors = (_stats(store).get("compileErrors") or {}).get(row["a"] or "")
    if errors:
        out.append(f"assembly {row['a']} có {errors} lỗi compile lúc dựng → có thể thiếu chỗ dùng")
    if users == 0 and not via and not ({"unity-message", "entry", "test"} & fl):
        dyn = _stats(store).get("stringCallsDynamic") or 0
        native = ""
        if k == "method" and row["id"].endswith("(System.String)") and row["c"]:
            owner = store.row(row["c"])
            if owner is not None and "unity-component" in imp_mod.flags_of(owner):
                native = ", plugin native gọi qua UnitySendMessage(\"<GameObject>\", \"<hàm>\", chuỗi)"
        out.append("không thấy chỗ dùng KHÔNG có nghĩa là không ai dùng: reflection"
                   + (f", {dyn} lệnh Invoke/SendMessage/Resources.Load dùng chuỗi ghép lúc chạy"
                      if dyn and k == "method" else "")
                   + native + ", asset nhị phân không đọc được")
    return out


def footer(store, row, users: int | None = None, via_base: bool = True) -> list[str]:
    out = []
    g = gaps(store, row, users, via_base)
    if g:
        out.append("Có thể thiếu: " + "; ".join(g) + ".")
    st = stale_note(store, row)
    if st:
        out.append(st)
    return out


def search(store, query: str, limit: int = 20) -> str:
    r = store.search(query, "", limit)
    st = stale_note(store)
    tail = f"\n{st}" if st else ""
    if not r["items"]:
        return f"Không thấy nút nào khớp '{query}'." + tail
    head = f"{r['total']} kết quả cho '{query}'" + (f", hiện {len(r['items'])} đầu" if r["total"] > len(r["items"]) else "")
    return head + ":\n" + "\n".join("- " + node_line(d) for d in r["items"]) + tail


def node(store, node_id: str, limit: int = 25) -> str | None:
    d = store.node(node_id)
    if d is None:
        return None
    n = d["node"]
    out = [f"Nút: {node_line(n)}"]
    if d.get("container"):
        out.append(f"Nằm trong: {node_line(d['container'])}")
    if n["k"] in TYPE_KINDS:
        for key, title in (("class_in", "Class/asset dùng nó"), ("class_out", "Nó dùng class/asset")):
            g = d.get(key) or {"total": 0, "items": []}
            out.append(f"{title} ({g['total']}):")
            out += [f"- {node_line(x)} — {_kinds(x['kinds'])}" for x in g["items"][:limit]]
            if g["total"] > limit:
                out.append(f"- … còn {g['total'] - limit} (tăng giới hạn hoặc xem map_usages để thấy thêm)")
        members = d.get("members") or []
        if members:
            names = ", ".join(f"{m['n']} ({m['k']}:{m['l']})" for m in members[:60])
            out.append(f"Thành viên ({d.get('membersTotal', len(members))}): {names}"
                       + (" …" if d.get("membersTotal", 0) > 60 else ""))
    for direction, title in (("in", "Trỏ thẳng vào nút này"), ("out", "Nút này trỏ tới")):
        groups = d.get(direction) or {}
        if n["k"] in TYPE_KINDS:  # members are covered by the class view above; keep the type's own wiring
            groups = {k: v for k, v in groups.items() if k in ("inherits", "implements", "attaches", "type-ref", "nests")}
        if not groups:
            continue
        out.append(f"{title}:")
        for kind, g in groups.items():
            out.append(f"  {KIND_VI.get(kind, kind)} ({g['total']}):")
            out += [f"  - {x['id']} @ {where(x, x.get('line'))}" for x in g["items"][:limit]]
            if g["total"] > limit:
                out.append(f"  - … còn {g['total'] - limit}")
    used = (d.get("class_in") or {}).get("total", 0) if n["k"] in TYPE_KINDS else \
        sum(g["total"] for k, g in (d.get("in") or {}).items() if k not in ("overrides", "implements"))
    out += footer(store, store.row(node_id), used)
    return "\n".join(out)


def usages(store, node_id: str, limit: int = 30) -> str | None:
    row = store.row(node_id)
    if row is None:
        return None
    # A field/property/event is mostly read and written, not called: include those edges for it.
    data = row["k"] in DATA_KINDS
    r = store.usages(node_id, limit)  # reads/writes included for fields, properties, events
    if not r["total"]:
        return "\n".join([f"Chưa thấy chỗ nào dùng {r['node']['id']}" + ("." if data else " (trừ đọc/ghi field của nó).")]
                         + footer(store, row, 0))
    out = [f"{r['total']} chỗ dùng {r['node']['id']}" + (f", hiện {len(r['items'])} đầu" if r["total"] > len(r["items"]) else "") + ":"]
    for it in r["items"]:
        target = "" if it["to"]["id"] == r["node"]["id"] else f" → {it['to']['n']}"
        kind = ACC_VI.get(it.get("acc"), KIND_VI.get(it["kind"], it["kind"])) if it["kind"] == "uses" \
            else KIND_VI.get(it["kind"], it["kind"])
        more = it.get("more") or []
        extra = (f" (cùng hàm, dòng {', '.join(map(str, more[:8]))}" + (" …" if len(more) > 8 else "") + ")") if more else ""
        out.append(f"- {kind}{target}: {it['from']['id']} @ {where(it['from'], it['line'])}{extra}")
    structure = store.con().execute("SELECT COUNT(*) FROM edges WHERE dst=? AND kind IN ('overrides','implements')",
                                    (row["rid"],)).fetchone()[0] if row["k"] not in TYPE_KINDS else 0
    out += footer(store, row, r["total"] - structure)   # an override / implementation is not a use
    return "\n".join(out)


def trace(store, to_id: str, from_id: str = "", depth: int | None = None) -> str | None:
    """map_trace: where `to` can be reached from (entry points, tests), or the shortest path from `from` to it.
    depth = most steps backwards (default 10; from one node: 15, a path between two members is often longer)."""
    import flow
    to = store.row(to_id)
    if to is None:
        return None
    if from_id:
        frm = store.row(from_id)
        if frm is None:
            return f"Không có nút id '{from_id}'. Dùng map_search để lấy id đúng."
        out = [flow.trace_text(store, frm, to, depth or 15)]
    else:
        out = [flow.entries_text(store, to, depth or 10)]
    st = stale_note(store, to)
    return "\n".join(out + ([st] if st else []))


LEVEL_VI = {1: "dùng trực tiếp — xem trước", 2: "dùng qua tầng 1 — có thể bị ảnh hưởng", 3: "xa hơn — nên test"}


def impact(store, node_id: str, depth: int = 3, limit: int = 25) -> str | None:
    """Several levels of 'who depends on it' (impact.walk_up), grouped by level, plus what to test."""
    import impact as imp_mod   # local: impact.py imports map_db only; keep map_text importable without it
    row = store.row(node_id)
    if row is None:
        return None
    w = imp_mod.walk_up(store, row, depth)
    nodes = w["nodes"]
    if not w["levels"]:
        return "\n".join([f"Bản đồ không thấy gì phụ thuộc vào {row['id']}."] + footer(store, row, 0, via_base=False))
    out = [f"Ảnh hưởng của {row['id']} [{row['k']}] {where(row)} — đi lên {len(w['levels'])} tầng (ai phụ thuộc vào nó):"]
    order = {"inspector": 0, "anim-event": 1, "string-call": 2, "attaches": 3, "calls": 4}
    for d, entries in enumerate(w["levels"], 1):
        assets = [e for e in entries if nodes[e["rid"]]["k"] in ASSET_KINDS]
        code = [e for e in entries if nodes[e["rid"]]["k"] not in ASSET_KINDS]
        code.sort(key=lambda e: (order.get(e["kind"], 9), nodes[e["rid"]]["f"], e["line"] or 0))
        out.append(f"Tầng {d} — {LEVEL_VI.get(d, 'xa hơn')} ({len(entries)}):")
        if d == 1 and row["k"] == "field" and "serialized" in (row["fl"] or "").split(","):
            stored = imp_mod.holder_attached(store, row)
            if stored:
                files = imp_mod.holder_assets(store, store.con().execute(
                    "SELECT rid FROM nodes WHERE id=?", (row["c"],)).fetchone()[0])
                out.append(f"- giá trị lưu trong {stored} prefab/scene/asset: "
                           + ", ".join(x.rsplit("/", 1)[-1] for x in files[:12]) + (" …" if len(files) > 12 else ""))
        if assets:
            names = sorted({nodes[e["rid"]]["f"].rsplit("/", 1)[-1] + f" ({KIND_VI.get(e['kind'], e['kind']).split(' (')[0]})"
                            for e in assets})
            out.append(f"- prefab/scene/asset ({len(assets)}): " + ", ".join(names[:12]) + (" …" if len(names) > 12 else ""))
        for e in code[:limit]:
            n = nodes[e["rid"]]
            via = "" if d == 1 else f" → {nodes[e['to']]['n'].split('`')[0]}"
            out.append(f"- {n['id']} @ {where(n, e['line'])} — {KIND_VI.get(e['kind'], e['kind'])}{via}"
                       + (" (qua base/interface)" if e["base"] else ""))
        if len(code) > limit:
            out.append(f"- … còn {len(code) - limit} chỗ ở tầng này")
    # where a person can reach it from (shortest paths: map_trace), and the tests that reach it
    import flow
    res = flow.reach(store, flow._targets(store, row))
    best: dict[int, str] = {}
    for r, c in res["entries"]:
        best.setdefault(r, c)
    near = sorted((r for r, c in best.items() if c in ("inspector", "unity", "start")),
                  key=lambda r: (res["dist"].get(r, 99), res["nodes"][r]["f"]))
    if near:
        out.append(f"Điểm vào để thử ({len(near)}, gần nhất trước; đường đi: map_trace): " + "; ".join(
            f"{flow.short(res['nodes'][r])} ({'Inspector' if best[r] == 'inspector' else 'Unity tự gọi' if best[r] == 'unity' else 'tự chạy'}, {res['steps'].get(r, 0)} bước)"
            for r in near[:12]) + (" …" if len(near) > 12 else ""))
    tests = sorted((r for r, c in best.items() if c == "test" and res["steps"].get(r, 0) <= flow.TEST_NEAR),
                   key=lambda r: res["dist"].get(r, 0))
    far = sum(1 for c in best.values() if c == "test") - len(tests)
    out.append(f"Test chạm tới ({len(tests)}): " + (", ".join(flow.short(res["nodes"][r]) for r in tests[:10])
                                                     + (" …" if len(tests) > 10 else "") if tests else "không có test nào")
               + (f" (+{far} test xa hơn {flow.TEST_NEAR} bước, thường qua gọi hàm ảo)" if far else ""))
    if w["cut"]:
        out.append(f"(Đã cắt {w['cut']} nút không đi tiếp vì quá nhiều; hỏi riêng từng nút nếu cần.)")
    out.append("Dây 'gọi bằng chuỗi' khớp theo tên nên gần đúng.")
    out += footer(store, row, None, via_base=False)
    return "\n".join(out)
