"""A compact map of the code around a change, cut to a token budget (read-only; map_context).

Idea from Aider's repo map (rank declarations by a PageRank over the reference graph, print the most relevant
signatures until the budget is used), written from scratch for this map: the walk restarts at the declarations the
change touched (personalized PageRank), so what ranks high is what calls them, what they call, and what sits next to
both. Each declaration is printed as its header line(s) from the file (name, parameters, type), grouped by file, so
the AI sees how the change fits without reading whole files.
"""
from __future__ import annotations

import math

from impact import nodes_by_rid
from map_db import ASSET_KINDS, TYPE_KINDS

HOPS = 2                 # neighbourhood around the changed declarations
MAX_NODES = 4000         # nodes ranked (closest first)
DAMPING = 0.75           # chance to follow an edge instead of jumping back to the change
ITERATIONS = 25
CHARS_PER_TOKEN = 3.5    # rough, for mixed code / Vietnamese text
MAX_HEADER = 160
SEED_SHARE = 0.5         # at most this share of the budget for the changed declarations themselves
LEVEL_ORDER = {"CAO": 0, "VỪA": 1, "THẤP": 2, "CHƯA RÕ": 3, "MỚI": 4}


def neighbourhood(store, seeds: list[int]) -> tuple[set[int], list[tuple[int, int]]]:
    """Nodes within HOPS edges of the seeds (either direction) and the edges between them (members of a type also
    linked to it, so a class pulls in its own parts)."""
    con = store.con()
    keep, frontier = set(seeds), list(seeds)
    for _ in range(HOPS):
        nxt = []
        for i in range(0, len(frontier), 900):
            chunk = frontier[i:i + 900]
            q = ",".join("?" * len(chunk))
            for a, b in con.execute(f"SELECT src, dst FROM edges WHERE src IN ({q}) OR dst IN ({q})", chunk + chunk):
                for x in (a, b):
                    if x not in keep and len(keep) < MAX_NODES:
                        keep.add(x)
                        nxt.append(x)
        frontier = nxt
    ids = list(keep)
    edges = []
    for i in range(0, len(ids), 450):
        chunk = ids[i:i + 450]
        q = ",".join("?" * len(chunk))
        edges += [(a, b) for a, b in con.execute(f"SELECT src, dst FROM edges WHERE src IN ({q})", chunk) if b in keep]
    for r in ids:
        o = store.owner.get(r, r)
        if o != r and o in keep:
            edges.append((r, o))
    return keep, edges


def rank(nodes: set[int], edges: list[tuple[int, int]], seeds: list[int]) -> dict[int, float]:
    """Personalized PageRank on the undirected graph (a caller and a callee are both context)."""
    nb: dict[int, list[int]] = {n: [] for n in nodes}
    for a, b in edges:
        if a != b:
            nb[a].append(b)
            nb[b].append(a)
    start = {s: 1.0 / len(seeds) for s in seeds}
    pr = dict(start)
    for _ in range(ITERATIONS):
        nxt = {n: (1 - DAMPING) * start.get(n, 0.0) for n in nodes}
        for n, v in pr.items():
            out = nb.get(n)
            if out:
                share = DAMPING * v / len(out)
                for m in out:
                    nxt[m] += share
            else:
                nxt[n] += DAMPING * v
        pr = nxt
    return pr


def _header(store, row, cache: dict) -> str:
    """The declaration's header as written (lines sl..se, or its first line), spaces collapsed."""
    f = row["f"]
    if f not in cache:
        p = store.root / f
        try:
            cache[f] = p.read_bytes().decode("utf-8-sig", errors="replace").splitlines() if p.is_file() else []
        except OSError:
            cache[f] = []
    text = cache[f]
    keys = row.keys()
    lo = row["sl"] if "sl" in keys and row["sl"] else row["l"]
    hi = row["se"] if "se" in keys and row["se"] else lo
    s = " ".join(text[i - 1].strip() for i in range(lo, min(hi, lo + 4) + 1) if 0 < i <= len(text))
    for end in (" {", "{", " =>"):
        if end in s:
            s = s[:s.index(end)]
            break
    s = " ".join(s.split())
    return (s[:MAX_HEADER] + "…") if len(s) > MAX_HEADER else s or row["n"]


def pack(store, items: list[dict], tokens: int = 1500, label: str = "") -> str:
    live = [a for a in items if not a.get("deleted") and a["why"][:1] != ["chỉ đổi comment"]]
    seeds = list(dict.fromkeys(a["row"]["rid"] for a in live))
    if not seeds:
        return "Không có khai báo code nào bị đổi để gói ngữ cảnh."
    level = {}
    for a in live:
        level.setdefault(a["row"]["rid"], LEVEL_ORDER.get(a["level"], 5))
    nodes, edges = neighbourhood(store, seeds)
    pr = rank(nodes, edges, seeds)
    # a hub (Singleton.instance, a base class…) is next to everything: rank by relevance per neighbour
    deg: dict[int, int] = {}
    for a, b in edges:
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    pr = {n: v / math.log2(2 + deg.get(n, 0)) for n, v in pr.items()}
    rows = nodes_by_rid(store, nodes)
    seed_set = set(seeds)
    direct_in = {a for a, b in edges if b in seed_set and a not in seed_set}
    direct_out = {b for a, b in edges if a in seed_set and b not in seed_set}
    plain = ("method", "ctor", "property", "field", "event")

    def worth(r):   # a new constant / field says little on its own: its class line and users are enough
        row = rows[r]
        return not (level.get(r) == LEVEL_ORDER["MỚI"] and row["k"] in ("field", "event"))

    changed = sorted((r for r in seeds if r in rows and worth(r)),
                     key=lambda r: (level.get(r, 5), rows[r]["k"] not in TYPE_KINDS, -pr.get(r, 0.0)))
    around = sorted((r for r in rows if r not in seed_set and rows[r]["k"] not in ASSET_KINDS),
                    key=lambda r: -pr.get(r, 0.0))
    budget = int(tokens * CHARS_PER_TOKEN)
    head = (f"Gói ngữ cảnh quanh thay đổi{' (' + label + ')' if label else ''}: {len(seeds)} khai báo bị đổi, "
            f"xếp theo độ liên quan (PageRank từ chỗ đổi), cắt ở ~{tokens} token. ← đổi = khai báo bị đổi (CAO/VỪA "
            "trước); gọi/dùng chỗ đổi = phụ thuộc vào nó; chỗ đổi dùng = nó phụ thuộc vào.")
    used = len(head)
    by_file: dict[str, list[tuple[int, str]]] = {}
    cache: dict[str, list[str]] = {}

    def add(r, tag, limit) -> bool:
        nonlocal used
        row = rows[r]
        kind = "" if row["k"] in plain else f"[{row['k']}] "
        line = f"  {row['l']:>5}│ {kind}{_header(store, row, cache)}{tag}"
        cost = len(line) + 1 + (0 if row["f"] in by_file else len(row["f"]) + 1)
        if used + cost > limit:
            return False
        used += cost
        by_file.setdefault(row["f"], []).append((row["l"], line))
        return True

    shown_changed = 0
    for r in changed:
        if not add(r, "  ← đổi", int(budget * SEED_SHARE)):
            break
        shown_changed += 1
    shown_around = 0
    for r in around:
        tag = "  (gọi/dùng chỗ đổi)" if r in direct_in else "  (chỗ đổi dùng)" if r in direct_out else ""
        if not add(r, tag, budget):
            break
        shown_around += 1
    out = [head]
    for f in sorted(by_file, key=lambda f: min(-pr.get(r, 0) for r in rows if rows[r]["f"] == f)):
        out.append(f)
        out += [x for _l, x in sorted(by_file[f])]
    assets = sorted({rows[r]["f"].rsplit("/", 1)[-1] for r in rows if rows[r]["k"] in ASSET_KINDS
                     and (r in direct_in or r in direct_out)})
    if assets:
        out.append("Prefab/scene/asset nối trực tiếp: " + ", ".join(assets[:15]) + (" …" if len(assets) > 15 else ""))
    left_changed = len(changed) - shown_changed   # new fields / events are left out on purpose, not counted
    left_around = len(around) - shown_around
    if left_changed > 0 or left_around > 0:
        out.append(f"(không in: {left_changed} khai báo bị đổi, {left_around} khai báo liên quan — tăng tokens nếu cần, "
                   "hoặc map_changes để xem hết chỗ đổi; đọc thân hàm bằng Read theo file:dòng)")
    return "\n".join(out)
