#!/usr/bin/env python3
"""Query a code map (map.json): who uses a symbol, and what it uses.

Usage:
  python query.py --map map.json find <text>            nodes whose id/name contains <text>
  python query.py --map map.json in <symbol> [kinds]    incoming edges (callers, subscribers, prefabs, implementers...)
  python query.py --map map.json out <symbol> [kinds]   outgoing edges (what it calls / uses)
<symbol>: exact node id (M:Ns.Type.Method(System.Int32)), or Type.Member / Member / asset path; ambiguous names list choices.
[kinds]: comma list, e.g. calls,references,subscribes,inspector
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

MAX_ROWS = 200


def load(path: str):
    m = json.loads(Path(path).read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in m["nodes"]}
    inc, out = defaultdict(list), defaultdict(list)
    for s, d, k, *rest in m["edges"]:
        line = rest[0] if rest else 0
        out[s].append((d, k, line))
        inc[d].append((s, k, line))
    return m, nodes, inc, out


def short(n: dict) -> str:
    return n["id"].split(":", 1)[-1].split("(")[0]


def resolve(nodes: dict, text: str) -> list[str]:
    if text in nodes:
        return [text]
    t = text.replace("::", ".")
    hits = [i for i, n in nodes.items() if short(n) == t or short(n).endswith("." + t) or n["f"] == t]
    return hits


def where(n: dict, line: int = 0) -> str:
    return f"{n['f']}:{line or n['l']}"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", required=True)
    ap.add_argument("cmd", choices=("find", "in", "out"))
    ap.add_argument("symbol")
    ap.add_argument("kinds", nargs="?")
    a = ap.parse_args()
    m, nodes, inc, out = load(a.map)

    if a.cmd == "find":
        t = a.symbol.lower()
        hits = [n for n in nodes.values() if t in n["id"].lower()]
        for n in hits[:MAX_ROWS]:
            print(f"{n['k']:10} {n['id']}  {where(n)}")
        print(f"({len(hits)} kết quả)")
        return 0

    ids = resolve(nodes, a.symbol)
    if not ids:
        print(f"Không thấy '{a.symbol}'. Thử: find {a.symbol}")
        return 1
    if len(ids) > 1:
        print(f"'{a.symbol}' khớp {len(ids)} nút — dùng id đầy đủ:")
        for i in ids[:30]:
            print(f"  {nodes[i]['k']:10} {i}  {where(nodes[i])}")
        return 1
    sid = ids[0]
    kinds = set(a.kinds.split(",")) if a.kinds else None
    rows = inc[sid] if a.cmd == "in" else out[sid]
    rows = [r for r in rows if not kinds or r[1] in kinds]
    print(f"{nodes[sid]['k']} {sid}  ({where(nodes[sid])})")
    by_kind = defaultdict(list)
    for other, k, line in rows:
        by_kind[k].append((other, line))
    for k in sorted(by_kind):
        items = by_kind[k]
        print(f"\n[{k}] {len(items)}")
        for other, line in sorted(items, key=lambda x: (nodes.get(x[0], {}).get("f", x[0]), x[1]))[:MAX_ROWS]:
            n = nodes.get(other)
            if n is None:
                print(f"  {other}")
            elif a.cmd == "in":
                print(f"  {where(n, line)}  {short(n)}")   # usage site lies in the source node's file
            else:
                print(f"  {short(n)}  ({where(n)})  @dòng {line}" if line else f"  {short(n)}  ({where(n)})")
    if not rows:
        print("(không có)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
