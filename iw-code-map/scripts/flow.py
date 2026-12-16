"""How code is reached at run time, along the code map (read-only).

  reach(store, rids)          walk callers backwards from the given declarations to where a run starts: methods
                              Unity calls by itself (Awake, Start, Update…), Inspector events / Animation Events in
                              prefabs and scenes, start-up attributes ([RuntimeInitializeOnLoadMethod], [MenuItem]…),
                              tests; each found with the shortest path to the declaration it reaches
  path_of(res, rid)           that path, from the entry point to the declaration
  trace(store, frm, to)       the shortest path from one declaration to another
  entries_text / trace_text   the same, as compact text for the chat (map_trace) and the command line
  changes_text(store, items)  for map_changes: entry points and tests reaching the changed declarations

A step backwards follows what runs the callee: calls, `new`, a method passed as a callback (approximate), calls by
constant string (Invoke / SendMessage…, approximate), Inspector events, Animation Events, reading / writing a property
or field, an event raised (handlers of an event run when it is raised) and calls to the base / interface member an
override implements. Not followed: reflection, strings built at run time, callbacks wired by libraries outside the
project (they show as "gọi từ ngoài project").
"""
from __future__ import annotations

from impact import Receivers, _asm_kind, base_chain, flags_of, holder_assets, nodes_by_rid, receivers
from map_db import ASSET_KINDS, DATA_KINDS, TYPE_KINDS

FLOW = ("calls", "creates", "references", "string-call", "inspector", "anim-event")
APPROX = {"references", "string-call", "uses-setter"}   # callback / string: matched by name; uses-setter: below
# Properties: maps from indexer 5 on give the lines of each accessor (nodes.ax) and say whether a use reads or writes
# (edges.acc), so a path through the setter takes only the writers, one through the getter only the readers.
# Older maps: a property whose setter raises an event is reached through a `uses` edge that does not say read or
# write; that step is a guess ("uses-setter": cost 3, tests behind it are not listed as related).
MAX_DEPTH = 10            # steps backwards from the changed declaration
MAX_FRONTIER = 2000       # nodes expanded per step (the rest is counted as cut)
MAX_SEEDS = 1500          # declarations walked from at once (map_changes on a large diff)
TEST_NEAR = 6             # tests further than this mostly reach the change through virtual calls: listed apart
ROOT_SHOWN = 3            # "nobody calls it" paths shown (often many, mostly dead code or library callbacks)

CATS = ("inspector", "unity", "start", "test", "outside", "root")
CAT_VI = {
    "inspector": "Nút / event Inspector, Animation Event (prefab/scene)",
    "unity": "Unity tự gọi (Awake/Start/Update/OnEnable…)",
    "start": "Tự chạy khi mở game / menu Editor ([RuntimeInitializeOnLoadMethod], [MenuItem]…)",
    "test": "Test",
    "outside": "Gọi từ ngoài project (interface/class cha của Unity hoặc thư viện, vd IPointerClickHandler)",
    "root": "Không thấy ai gọi (code chết, reflection, chuỗi ghép?)",
}


def flags_tests(store) -> bool:
    """The map marks tests itself (flag `test`, indexer 3+): then no guessing from the assembly name."""
    try:
        return int(store.meta.get("indexer", "1")) >= 3
    except ValueError:
        return False


def is_test(row, flagged: bool = True) -> bool:
    """A test method: flag `test`; maps older than indexer 3 (flagged=False): a public method of a test assembly."""
    fl = flags_of(row)
    if "test" in fl:
        return True
    return not flagged and row["k"] == "method" and "public" in fl and _asm_kind(row["a"], row["f"]) == "test" \
        and "unity-message" not in fl and "static" not in fl


def category(row, flagged: bool = True) -> str | None:
    """Where a run starts, or None for an ordinary member reached from somewhere else."""
    if row["k"] in ASSET_KINDS:
        return "inspector"
    fl = flags_of(row)
    if is_test(row, flagged):
        return "test"
    if "entry" in fl:
        return "start"
    if "unity-message" in fl:
        return "unity"
    return None


def accessor_bits(store, row, kind: str | None, line: int | None) -> int:
    """For a property reached backwards through its own use of something (kind, first line of that edge): 1 when that
    use sits in the getter, 2 in the setter (add / remove for an event), 3 both or unknown (no accessor lines)."""
    ax = row["ax"] if "ax" in row.keys() else None
    if not ax or not kind or not line:
        return 3
    g0, g1, s0, s1 = (int(x) for x in ax.split(","))
    kind = "uses" if kind.startswith("uses") else kind       # uses-w / uses-r / uses-setter: labels of a uses edge
    lines = {line}
    for ln, ls in store.con().execute("SELECT line, ls FROM edges WHERE src=? AND kind=?", (row["rid"], kind)):
        if ln == line and ls:
            lines.update(int(x) for x in ls.split(","))
    bits = 0
    for ln in lines:
        b = (1 if g0 and g0 <= ln <= g1 else 0) | (2 if s0 and s0 <= ln <= s1 else 0)
        bits |= b or 3          # `{ get { … } set { … } }` on one line: both; outside both (initializer…): both
    return bits or 3


def _preds(store, frontier: list[int], nodes: dict, need: dict | None = None,
           rec: Receivers | None = None, acc: dict | None = None) -> tuple[list[tuple], set[int]]:
    """One step backwards: ([(src, dst, kind, line, base, cons)] for every way something runs a node of the frontier,
    the frontier nodes that have any caller before filtering). cons = the receiver constraint src carries
    (impact.Receivers; None = none). A node of the frontier that carries one (code of a base class reached from an
    override through `this`) only takes callers that can run it on an object of the override's type. acc = for a
    property, the accessors the path goes through (accessor_bits): only uses that read (1) / write (2) it."""
    con, out, had = store.con(), [], set()
    need = need if need is not None else {}
    acc = acc if acc is not None else {}
    rec = rec or receivers(store)
    has_acc = _has_acc(store)
    for i in range(0, len(frontier), 900):
        chunk = frontier[i:i + 900]
        q = ",".join("?" * len(chunk))
        for src, dst, kind, line, sf, ea in con.execute(
                f"SELECT e.src, e.dst, e.kind, e.line, s.f, {'e.acc' if has_acc else 'NULL'} FROM edges e "
                f"JOIN nodes s ON s.rid=e.src "
                f"WHERE e.dst IN ({q}) AND e.kind IN ({','.join('?' * len(FLOW))}, 'uses')", [*chunk, *FLOW]):
            if kind == "uses" and nodes[dst]["k"] not in ("property", "field"):
                continue
            if kind == "uses" and ea and not (ea & acc.get(dst, 3)):
                continue                           # reads a property whose setter is on the path (or the reverse)
            had.add(dst)
            c = rec.step(need.get(dst), src, sf, line, kind, dst)
            if c is not False:
                out.append((src, dst, kind, line, False, c))
        # a handler runs when its event is raised
        for src, dst, line, ev in con.execute(
                "SELECT r.src, h.src, r.line, h.dst FROM edges h JOIN edges r ON r.dst=h.dst AND r.kind='raises' "
                f"WHERE h.kind='handles' AND h.src IN ({q})", chunk):
            had.add(dst)
            c = rec.handler_step(need.get(dst), dst, ev) if need.get(dst) else None
            if c is not False:
                out.append((src, dst, "raises", line, False, c))
    # callers of the base / interface member may run this override. Left out: other overrides (their `base.X()` runs
    # the base), calls that never run on an object of this type (Receivers.base_step: `base.X()` / `X()` in a sibling
    # subclass, `Sibling.instance.X()`), and prefabs / animations — unity_wiring already resolved an Inspector /
    # Animation Event to the member the wired component really runs, so one wired to the base member does not run
    # this override.
    for n in frontier:
        row = nodes[n]
        if row["k"] in TYPE_KINDS or row["k"] in ASSET_KINDS or not ({"override", "iface"} & flags_of(row)):
            continue
        bases = base_chain(store, n)
        if not bases:
            continue
        data = row["k"] in ("property", "field")
        q = ",".join("?" * len(bases))
        rows = con.execute(f"SELECT e.src, e.kind, e.line, s.k, s.f, {'e.acc' if has_acc else 'NULL'} FROM edges e "
                           f"JOIN nodes s ON s.rid=e.src WHERE e.dst IN ({q})", bases).fetchall()
        siblings = {r[0] for r in rows if r[1] in ("overrides", "implements")}
        for src, kind, line, sk, sf, ea in rows:
            if kind == "uses" and ea and not (ea & acc.get(n, 3)):
                continue
            if (kind in FLOW or (kind == "uses" and data)) and src not in siblings and src != n \
                    and sk not in ASSET_KINDS:
                had.add(n)
                c = rec.base_step(need.get(n), src, sf, line, n)
                if c is not False:
                    out.append((src, n, kind, line, True, c))
    return out, had


def _has_acc(store) -> bool:
    """edges.acc exists (map.db schema 7+)."""
    if not hasattr(store, "_edge_cols"):
        store._edge_cols = {r[1] for r in store.con().execute("PRAGMA table_info(edges)")}
    return "acc" in store._edge_cols


def exact_props(store) -> bool:
    """Accessor lines and read / write are in the map (indexer 5+)."""
    try:
        return int(store.meta.get("indexer", "1")) >= 5 and _has_acc(store)
    except ValueError:
        return False


def step_cost(kind: str, base: bool) -> int:
    """A plain call costs 1; a match by name (callback, string) 2; a call to the base / interface member or a guessed
    property write 3: the least likely ways."""
    return 3 if base or kind == "uses-setter" else 2 if kind in APPROX else 1


def reach(store, rids: list[int], depth: int = MAX_DEPTH, stop: set[int] | None = None) -> dict:
    """Walk callers backwards from rids, cheapest path first (step_cost; a path costs at most 2 × depth). Returns
    {parent: rid -> (next rid towards the start, kind, line, base) | None for a start, dist (cost), steps, nodes,
    entries: [(rid, category)], cut, found (the rid of `stop` reached first)}. Entry points are not walked past; a
    path has at most `depth` steps. A node first reached under a receiver constraint (impact.Receivers) is walked
    again when a path without one reaches it, even a longer one: its callers are then not filtered."""
    flagged = flags_tests(store)
    nodes = nodes_by_rid(store, rids)
    parent: dict[int, tuple | None] = {r: None for r in nodes}
    dist = {r: 0 for r in nodes}
    steps = {r: 0 for r in nodes}
    entries: list[tuple[int, str]] = []
    cut, found, done = 0, None, set()
    buckets: dict[int, list[int]] = {0: list(nodes)}
    max_cost = 2 * max(1, depth)
    seeds = set(nodes)
    need: dict[int, tuple | None] = {}    # receiver constraint per node (Receivers); absent = none
    acc: dict[int, int] = {}              # property -> accessors on the path (accessor_bits); absent = both
    exact = exact_props(store)
    rec = receivers(store)

    def result():
        return {"parent": parent, "dist": dist, "steps": steps, "nodes": nodes, "entries": list(dict.fromkeys(entries)),
                "cut": cut, "found": found}

    for cost in range(0, max_cost + 1):
        todo = [r for r in dict.fromkeys(buckets.pop(cost, [])) if r not in done and dist.get(r) == cost]
        if not todo:
            if not buckets:
                break
            continue
        done.update(todo)
        expand = []
        for r in todo:
            if stop is not None:
                if r in stop and r not in seeds:
                    found = r
                    return result()
                if nodes[r]["k"] not in ASSET_KINDS:
                    expand.append(r)
                continue
            c = category(nodes[r], flagged)
            if c:
                entries.append((r, c))   # a seed may be an entry point itself (Update, a test…)
                if r not in seeds or c == "inspector":
                    continue
            expand.append(r)
        if len(expand) > MAX_FRONTIER:
            cut += len(expand) - MAX_FRONTIER
            expand = expand[:MAX_FRONTIER]
        if not expand:
            continue
        preds, had = _preds(store, expand, nodes, need, rec, acc)
        if stop is None:
            for n in expand:
                # no caller at all (one whose callers all run on other types is left out silently)
                if n not in had and n not in seeds:
                    # a base / interface outside the project (Unity, a library) calls it; in-project: nobody does
                    outside = {"override", "iface"} & flags_of(nodes[n]) and not base_chain(store, n)
                    entries.append((n, "outside" if outside else "root"))
        new = []
        reached: dict[int, list] = {}     # node first reached in this step -> every (kind, line) reaching it now
        for src, dst, kind, line, base, cons in preds:
            if not exact and kind == "uses" and nodes[dst]["k"] == "property" \
                    and (parent.get(dst) or (None, ""))[1] == "raises":
                kind = "uses-setter"
            elif kind == "uses" and acc.get(dst) in (1, 2):
                kind = "uses-w" if acc[dst] == 2 else "uses-r"   # only writers / readers run that accessor
            nc = cost + step_cost(kind, base)
            if nc > max_cost or steps[dst] + 1 > depth:
                continue
            if src in reached:
                reached[src].append((kind, line))
            # a property reached again (in a later step) through its other accessor: walk its users for that side too
            widen = False
            if exact and nodes.get(src) is not None and nodes[src]["k"] == "property" and src in acc:
                bits = accessor_bits(store, nodes[src], kind, line)
                if bits | acc[src] != acc[src]:
                    acc[src] |= bits
                    widen = True
            if widen and src in done:
                done.discard(src)
                buckets.setdefault(dist[src], []).append(src)
                continue
            if cons is not None and src in dist and src not in need:
                continue                           # already reached (or queued) without a constraint: keep that
            if src in done or nc >= dist.get(src, max_cost + 1):
                if not (cons is None and src in need and src not in seeds):
                    continue
                done.discard(src)                  # reached again without a constraint: walk it again, unfiltered
            dist[src], steps[src] = nc, steps[dst] + 1
            parent[src] = (dst, kind, line, base)
            acc.pop(src, None)
            reached.setdefault(src, []).append((kind, line))
            if cons is None:
                need.pop(src, None)
            else:
                need[src] = cons
            buckets.setdefault(nc, []).append(src)
            new.append(src)
        nodes.update(nodes_by_rid(store, [r for r in dict.fromkeys(new) if r not in nodes]))
        if exact:
            for r, ways in reached.items():
                if nodes[r]["k"] == "property":
                    bits = 0
                    for k, ln in ways:
                        bits |= accessor_bits(store, nodes[r], k, ln)
                    if bits != 3:
                        acc[r] = bits
    return result()


def path_of(res: dict, rid: int) -> list[tuple]:
    """[(rid, kind into the next node, line, base)] from rid to the declaration the walk started from."""
    out, cur, seen = [], rid, set()
    while cur is not None and cur not in seen:
        seen.add(cur)
        p = res["parent"].get(cur)
        out.append((cur,) + (p[1:] if p else (None, None, False)))
        cur = p[0] if p else None
    return out


def short(row) -> str:
    """Class.Member (file name for an asset), as a person reads it."""
    if row["k"] in ASSET_KINDS:
        return row["f"].rsplit("/", 1)[-1]
    name = row["n"].split("`")[0]
    if row["k"] in TYPE_KINDS:
        return name
    cls = (row["c"] or "").split(":", 1)[-1].rsplit(".", 1)[-1].split("`")[0]
    if name in (".ctor", ".cctor"):
        return f"new {cls}"
    return f"{cls}.{name}" if cls else name


STEP_VI = {"string-call": "chuỗi", "references": "callback", "raises": "event", "inspector": "Inspector",
           "anim-event": "Animation Event", "uses": "đọc/ghi", "uses-w": "ghi", "uses-r": "đọc", "creates": "new",
           "uses-setter": "ghi? — chỉ ghi mới chạy setter phát event"}


def guessed(res: dict, rid: int) -> bool:
    """The path from rid holds a guessed property write."""
    return any(k == "uses-setter" for _r, k, _l, _b in path_of(res, rid))


def path_text(res: dict, rid: int) -> str:
    """'A → B →(event) C' with the way each step runs the next when it is not a plain call."""
    p = path_of(res, rid)
    parts = []
    for i, (r, kind, _line, base) in enumerate(p):
        parts.append(short(res["nodes"][r]))
        if i < len(p) - 1:
            tag = STEP_VI.get(kind or "")
            tag = (tag + ", " if tag else "") + "qua base/interface" if base else tag
            parts.append(f"→({tag})" if tag else "→")
    return " ".join(parts)


def _where_attached(store, row, cache: dict) -> str:
    """For a Unity message / test: the prefabs / scenes holding its class (which screen runs it)."""
    t = store.owner.get(row["rid"])
    if t is None or t == row["rid"]:
        return ""
    if t not in cache:
        files = holder_assets(store, t)
        cache[t] = (f" (gắn trong {len(files)}: " + ", ".join(f.rsplit("/", 1)[-1] for f in files[:3])
                    + (" …" if len(files) > 3 else "") + ")") if files else ""
    return cache[t]


def _grouped(store, res: dict, per_cat: int, only: set[str] | None = None) -> tuple[list[str], dict]:
    """Lines per category, shortest paths first. Returns (lines, count per category)."""
    best: dict[int, str] = {}
    for r, c in res["entries"]:
        best.setdefault(r, c)
    by_cat: dict[str, list[int]] = {}
    for r, c in best.items():
        by_cat.setdefault(c, []).append(r)
    out, counts, cache = [], {}, {}
    for c in CATS:
        rs = by_cat.get(c, [])
        if not rs or (only is not None and c not in only):
            continue
        rs.sort(key=lambda r: (res["dist"].get(r, 99), res["steps"].get(r, 0), res["nodes"][r]["f"]))
        counts[c] = len(rs)
        out.append(f"{CAT_VI[c]} ({len(rs)}):")
        shown = min(per_cat, ROOT_SHOWN) if c == "root" else per_cat
        for r in rs[:shown]:
            row = res["nodes"][r]
            extra = _where_attached(store, row, cache) if c == "unity" else ""
            p = res["parent"].get(r)
            line = (p[2] if p and p[2] else None) if row["k"] in ASSET_KINDS else row["l"]
            out.append(f"- {path_text(res, r)}{extra} [{res['steps'].get(r, 0)} bước] @ {row['f']}"
                       + (f":{line}" if line else ""))
        if len(rs) > shown:
            out.append(f"- … còn {len(rs) - shown}")
    return out, counts


def _targets(store, row) -> list[int]:
    """A type stands for its members (what runs); a member for itself."""
    if row["k"] in TYPE_KINDS:
        return [m for m in store.members.get(row["rid"], [])] or [row["rid"]]
    return [row["rid"]]


def entries_text(store, row, depth: int = MAX_DEPTH, per_cat: int = 6) -> str:
    res = reach(store, _targets(store, row), depth)
    head = (f"Điểm vào tới {row['id']} [{row['k']}] {row['f']}:{row['l']} — đường ngắn nhất từ mỗi điểm vào "
            f"(ưu tiên gọi thẳng; bước qua base/interface, callback, chuỗi tính đắt hơn; tối đa {depth} bước):")
    lines, counts = _grouped(store, res, per_cat)
    if not lines:
        return head + "\n(không thấy điểm vào nào)"
    out = [head] + lines
    if res["cut"]:
        out.append(f"(Đã cắt {res['cut']} nút không đi tiếp vì quá nhiều.)")
    if "test" not in counts:
        out.append("Không có test nào chạm tới (theo bản đồ).")
    return "\n".join(out)


def trace(store, frm, to, depth: int = 15) -> dict:
    return reach(store, _targets(store, to), depth, stop=set(_targets(store, frm)))


def trace_text(store, frm, to, depth: int = 15) -> str:
    if set(_targets(store, frm)) & set(_targets(store, to)) or frm["rid"] == to["rid"]:
        return f"{frm['id']} và {to['id']} là cùng một chỗ (hoặc thành viên của nhau): 0 bước."
    res = trace(store, frm, to, depth)
    if res["found"] is not None:
        p = path_of(res, res["found"])
        out = [f"Đường ngắn nhất {frm['id']} → {to['id']} ({len(p) - 1} bước):"]
        for r, kind, line, base in p:
            n = res["nodes"][r]
            how = "" if kind is None else f" — {STEP_VI.get(kind, 'gọi')}{', qua base/interface' if base else ''} ở dòng {line}"
            out.append(f"- {short(n)} @ {n['f']}:{n['l']}{how}")
        if any(k in APPROX for _r, k, _l, _b in p):
            out.append("(Có bước khớp theo tên — callback/chuỗi — nên là gần đúng.)")
        return "\n".join(out)
    back = trace(store, to, frm, depth)
    msg = f"Không thấy đường từ {frm['id']} tới {to['id']} (đi ngược tối đa {depth} bước"
    msg += f", đã cắt {res['cut']} nút)" if res["cut"] else ")"
    if back["found"] is not None:
        msg += f". Có đường theo chiều ngược lại ({len(path_of(back, back['found'])) - 1} bước): " \
               + path_text(back, back["found"])
    return msg + ". Không thấy: reflection, chuỗi ghép lúc chạy, callback do thư viện ngoài project gọi."


# ---- map_changes ---------------------------------------------------------------------------------------------------
def changes_text(store, assessed: list[dict], per_cat: int = 4) -> list[str]:
    """Entry points and tests reaching the changed declarations (not comment-only, not types)."""
    seeds = []
    order = {"CAO": 0, "VỪA": 1, "THẤP": 2, "CHƯA RÕ": 3, "MỚI": 4}
    for a in sorted(assessed, key=lambda a: order.get(a["level"], 5)):   # cut the new ones first
        r = a["row"]
        if a["level"] == "THẤP" and a["why"][:1] == ["chỉ đổi comment"]:
            continue
        if r["k"] in TYPE_KINDS or a.get("deleted"):
            continue
        seeds.append(r["rid"])
    seeds = list(dict.fromkeys(seeds))
    if not seeds:
        return []
    more = len(seeds) - MAX_SEEDS
    res = reach(store, seeds[:MAX_SEEDS], depth=8)
    lines, counts = _grouped(store, res, per_cat, only={"inspector", "unity", "start"})
    out = ["Cần thử — điểm vào chạy tới chỗ sửa (đường ngắn nhất, theo bản đồ):"] + lines if lines else \
        ["Cần thử: không thấy điểm vào (nút Inspector / hàm Unity tự gọi) nào chạy tới chỗ sửa trong 8 bước."]
    all_tests = {r for r, c in res["entries"] if c == "test"}
    tests = sorted((r for r in all_tests if res["steps"].get(r, 0) <= TEST_NEAR and not guessed(res, r)),
                   key=lambda r: (res["nodes"][r]["a"] or "", res["nodes"][r]["c"] or "", res["dist"].get(r, 0)))
    far = len(all_tests) - len(tests)
    if tests:
        by_cls: dict[tuple, list[int]] = {}
        for r in tests:
            n = res["nodes"][r]
            by_cls.setdefault((n["a"] or "?", (n["c"] or "").split(":", 1)[-1]), []).append(r)
        out.append(f"Test liên quan ({len(tests)} test, {len(by_cls)} class) — chạy trong Test Runner:")
        for (asm, cls), rs in list(by_cls.items())[:8]:
            names = ", ".join(res["nodes"][r]["n"] for r in rs[:4]) + (" …" if len(rs) > 4 else "")
            hit = dict.fromkeys(short(res["nodes"][path_of(res, r)[-1][0]]) for r in rs)
            out.append(f"- {asm} › {cls.rsplit('.', 1)[-1]} ({len(rs)}): {names} — chạm: "
                       + ", ".join(list(hit)[:3]) + (" …" if len(hit) > 3 else ""))
        if len(by_cls) > 8:
            out.append(f"- … còn {len(by_cls) - 8} class test")
    else:
        out.append("Test liên quan: không có test nào chạm tới chỗ sửa trong " + str(TEST_NEAR)
                   + " bước (theo bản đồ) — cần thử tay.")
    if far:
        out.append(f"(+{far} test chạm tới qua hơn {TEST_NEAR} bước hoặc qua bước đoán ghi property — ít liên quan.)")
    if res["cut"] or more > 0:
        out.append(f"(Đã cắt: {max(more, 0)} khai báo không dò, {res['cut']} nút không đi tiếp.)")
    return out
