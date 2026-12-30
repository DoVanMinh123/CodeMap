#!/usr/bin/env python3
"""Convert map.json (indexer + unity_wiring) into a SQLite file the web server can query quickly.

Usage:
  python map_db.py --map map.json [--db map.db]

The db is rebuilt only when map.json is newer than it (or with --force). Standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

SCHEMA_VERSION = 8   # 4: header lines sl/se (rename / signature change); 5: table broken; 6: indexes f, (c, n);
#                      7: edges ls / rv / acc, nodes ax / pr (indexer 5); 8: table detached


def ro_uri(db_path) -> str:
    """Read-only SQLite URI; the path percent-encoded (a folder named `Game#2` or `50%` would cut it)."""
    return Path(db_path).resolve().as_uri() + "?mode=ro"


def db_path_for(map_path: Path) -> Path:
    return map_path.with_suffix(".db")


def is_fresh(map_path: Path, db_path: Path) -> bool:
    if not db_path.exists() or db_path.stat().st_mtime < map_path.stat().st_mtime:
        return False
    try:
        # closing: `with connect()` alone leaves the file open until the garbage collector runs, and Windows then
        # refuses to put a new map in its place
        with contextlib.closing(sqlite3.connect(ro_uri(db_path), uri=True)) as con:
            row = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
            return row is not None and int(row[0]) == SCHEMA_VERSION
    except sqlite3.Error:
        return False


def folders_of(files: list[str], project: str) -> list[dict]:
    """Folders under the Unity project (2 and 3 levels below it, e.g. Assets/Features/Shop) with node counts."""
    prefix = (project.rstrip("/") + "/") if project and project != "." else ""
    counts: Counter[str] = Counter()
    for f in files:
        if not f.startswith(prefix):
            continue
        parts = f[len(prefix):].split("/")[:-1]
        for depth in (2, 3):
            if len(parts) >= depth:
                counts[prefix + "/".join(parts[:depth])] += 1
    return [{"path": p, "count": c} for p, c in sorted(counts.items()) if c >= 5]


TYPE_KINDS = {"class", "struct", "interface", "enum", "delegate"}
ASSET_KINDS = {"prefab", "scene", "asset", "controller", "anim"}
DATA_KINDS = {"field", "property", "event"}  # used by being read / written, not called
MAX_GROUPS = 24
SPLIT_SHARE = 0.08  # a top folder holding more than this share of the overview is split one level deeper


def group_keys(files: list[str], project: str) -> tuple[list[str], list[dict]]:
    """Feature group of each file: Assets/<X>, or Assets/<X>/<Y> when <X> is large (Features, Scripts…).
    Small groups beyond MAX_GROUPS go to "Khác". Returns (key per file, groups sorted by size)."""
    prefix = (project.rstrip("/") + "/") if project and project != "." else ""

    def parts_of(f: str) -> list[str]:
        rel = f[len(prefix):] if f.startswith(prefix) else f
        return rel.split("/")[:-1] or ["(gốc)"]

    top = Counter("/".join(parts_of(f)[:2]) for f in files)
    total = max(1, len(files))
    keys = []
    for f in files:
        p = parts_of(f)
        k2 = "/".join(p[:2])
        keys.append("/".join(p[:3]) if top[k2] / total > SPLIT_SHARE and len(p) >= 3 else k2)
    counts = Counter(keys)
    keep = {k for k, _ in counts.most_common(MAX_GROUPS)}
    # Small sub-folders go back to their parent ("Assets/Features/…" = the other features), then "Khác".
    keys = [k if k in keep else (k.rsplit("/", 1)[0] + "/…" if k.count("/") >= 2 else k) for k in keys]
    counts = Counter(keys)
    keep = {k for k, _ in counts.most_common(MAX_GROUPS + 4)}
    keys = [k if k in keep else "Khác" for k in keys]
    counts = Counter(keys)
    groups = [{"key": k, "count": c} for k, c in counts.most_common()]
    return keys, groups


def build_overview(con: sqlite3.Connection, rows: list[tuple], erows: list[tuple], project: str) -> list[dict]:
    """Whole-project view at class level: top-level types and assets (onodes) and the edges between them
    (oedges, members and nested types merged into their outermost type)."""
    by_id = {r[1]: r for r in rows}
    kind = {r[0]: r[2] for r in rows}
    top: dict[int, int] = {}

    def top_of(r: int) -> int:
        if r in top:
            return top[r]
        row, seen = rows[r - 1], set()
        cur = row
        # climb containers while the container is a type: member -> type -> outer type
        while cur[4] and cur[4] in by_id and by_id[cur[4]][2] in TYPE_KINDS and cur[0] not in seen:
            seen.add(cur[0])
            cur = by_id[cur[4]]
        res = cur[0] if (cur[2] in TYPE_KINDS or cur[2] in ASSET_KINDS) else r
        top[r] = res
        return res

    for r in kind:
        top_of(r)
    onodes = sorted({t for t in top.values() if kind[t] in TYPE_KINDS or kind[t] in ASSET_KINDS})
    agg: dict[tuple[int, int], list] = {}
    for a, b, k, *_rest in erows:
        ta, tb = top.get(a), top.get(b)
        if ta is None or tb is None or ta == tb:
            continue
        e = agg.setdefault((ta, tb), [0, 0, Counter()])
        if k == "uses":
            e[1] += 1
        else:
            e[0] += 1
            e[2][k] += 1
    deg = Counter()
    for (a, b), (w, _wu, _k) in agg.items():
        if w:
            deg[b] += w
    keys, groups = group_keys([rows[r - 1][6] for r in onodes], project)
    con.executescript("""
        CREATE TABLE onodes(rid INTEGER PRIMARY KEY, grp TEXT, deg INTEGER, members INTEGER);
        CREATE TABLE oedges(a INTEGER, b INTEGER, w INTEGER, wu INTEGER, kinds TEXT);
    """)
    members = Counter(top.values())
    con.executemany("INSERT INTO onodes VALUES(?,?,?,?)",
                    [(r, g, deg[r], members[r] - 1) for r, g in zip(onodes, keys)])
    con.executemany("INSERT INTO oedges VALUES(?,?,?,?,?)",
                    [(a, b, w, wu, ",".join(k for k, _ in kc.most_common())) for (a, b), (w, wu, kc) in agg.items()])
    con.execute("CREATE INDEX oedges_a ON oedges(a)")
    con.execute("CREATE INDEX oedges_b ON oedges(b)")
    return groups


def tmp_path_for(db_path: Path) -> Path:
    """One temp file per process: the server and a command-line lookup may convert the same map at once."""
    return db_path.with_suffix(f".db.{os.getpid()}.tmp")


def _drop_stale_tmp(db_path: Path):
    """Temp files a crashed or killed process left behind (older than 10 minutes)."""
    for f in db_path.parent.glob(db_path.stem + ".db.*tmp"):
        try:
            if time.time() - f.stat().st_mtime > 600:
                f.unlink()
        except OSError:
            pass


def build(map_path: Path, db_path: Path, replace: bool = True) -> dict:
    """Write the db to <db>.tmp, then (replace=True) move it over db_path."""
    t0 = time.time()
    m = json.loads(map_path.read_text(encoding="utf-8"))
    _drop_stale_tmp(db_path)
    tmp = tmp_path_for(db_path)
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    con.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE nodes(rid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, k TEXT, n TEXT, c TEXT, a TEXT,
                           f TEXT, l INTEGER, le INTEGER, sl INTEGER, se INTEGER, fl TEXT, fp TEXT,
                           nin INTEGER DEFAULT 0, nout INTEGER DEFAULT 0, ax TEXT, pr TEXT);
        -- line = first use; ls = every line ("12,15") when several; rv = receivers ("s|T:Ns.A", indexer 5: "s" this,
        -- "b" base., a type id, "tm0"/"tc0" type parameter, "?" unknown, "g:…" type arguments of a generic call);
        -- acc = uses: 1 read, 2 write, 3 both (NULL = not recorded)
        CREATE TABLE edges(src INTEGER, dst INTEGER, kind TEXT, line INTEGER, ls TEXT, rv TEXT, acc INTEGER);
        CREATE TABLE broken(k TEXT, f TEXT, line INTEGER, type TEXT, member TEXT, reason TEXT, src TEXT, api TEXT);
        -- a script a nested prefab / variant holds that this prefab / scene removed (unity_wiring `unityDetached`):
        -- not held here although attaches + nests say so
        CREATE TABLE detached(asset INTEGER, type INTEGER);
    """)
    rid: dict[str, int] = {}
    rows = []
    for i, n in enumerate(m["nodes"], 1):
        rid[n["id"]] = i
        rows.append((i, n["id"], n["k"], n["n"], n.get("c"), n.get("a"), n["f"], n.get("l", 1),
                     ",".join(n.get("fl", [])), "\n".join(n.get("fp", [])), n.get("le"), n.get("sl"), n.get("se"),
                     ",".join(map(str, n["ax"])) if n.get("ax") else None,
                     json.dumps(n["pr"], ensure_ascii=False) if n.get("pr") else None))
    con.executemany("INSERT INTO nodes(rid,id,k,n,c,a,f,l,fl,fp,le,sl,se,ax,pr) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    rows)
    erows, dropped = [], 0
    nin, nout = Counter(), Counter()
    for s, d, k, *rest in m["edges"]:
        a, b = rid.get(s), rid.get(d)
        if a is None or b is None:
            dropped += 1
            continue
        x = rest[1] if len(rest) > 1 and isinstance(rest[1], dict) else {}
        erows.append((a, b, k, rest[0] if rest else 0, ",".join(map(str, x["ls"])) if x.get("ls") else None,
                      "|".join(x["rv"]) if x.get("rv") else None, x.get("w")))
        if k != "uses":
            nout[a] += 1
            nin[b] += 1
    con.executemany("INSERT INTO edges VALUES(?,?,?,?,?,?,?)", erows)
    # Unity wiring pointing at nothing (unity_wiring.py `unityBroken`): Inspector events, Animation Events, missing
    # scripts, calls by string with no target.
    con.executemany("INSERT INTO broken VALUES(?,?,?,?,?,?,?,?)",
                    [(b["k"], b["f"], b.get("line") or 0, b.get("type") or "", b.get("member") or "",
                      b.get("reason") or "", b.get("src"), b.get("api")) for b in m.get("unityBroken", [])])
    con.executemany("INSERT INTO detached VALUES(?,?)",
                    [(rid[a], rid[t]) for a, t in m.get("unityDetached", []) if a in rid and t in rid])
    con.executemany("UPDATE nodes SET nin=?, nout=? WHERE rid=?",
                    [(nin[r], nout[r], r) for r in set(nin) | set(nout)])
    groups = build_overview(con, rows, erows, m.get("project", ""))
    con.executescript("""
        CREATE INDEX edges_src ON edges(src, kind);
        CREATE INDEX edges_dst ON edges(dst, kind);
        CREATE INDEX nodes_c ON nodes(c);
        CREATE INDEX nodes_n ON nodes(n COLLATE NOCASE);
        CREATE INDEX nodes_f ON nodes(f);
        CREATE INDEX nodes_cn ON nodes(c, n);
        CREATE INDEX detached_asset ON detached(asset);
    """)
    meta = {
        "schema": SCHEMA_VERSION,
        "root": m.get("root", ""),
        "project": m.get("project", ""),
        "generated": m.get("generated", ""),
        "indexer": m.get("version", 1),   # 2+: header lines and override/iface flags
        "stats": json.dumps(m.get("stats", {}), ensure_ascii=False),
        "folders": json.dumps(folders_of([n["f"] for n in m["nodes"]], m.get("project", "")), ensure_ascii=False),
        "edgeKinds": json.dumps(Counter(e[2] for e in erows), ensure_ascii=False),
        "nodeKinds": json.dumps(Counter(r[2] for r in rows), ensure_ascii=False),
        "groups": json.dumps(groups, ensure_ascii=False),
    }
    con.executemany("INSERT INTO meta VALUES(?,?)", [(k, str(v)) for k, v in meta.items()])
    con.commit()
    con.close()
    if replace:
        try:
            os.replace(tmp, db_path)
        except PermissionError:  # db open in another process (Windows): leave no temp file behind
            tmp.unlink(missing_ok=True)
            raise
    return {"nodes": len(rows), "edges": len(erows), "dropped": dropped, "seconds": round(time.time() - t0, 1)}


def ensure(map_path: Path, db_path: Path | None = None, force: bool = False, log=print) -> Path:
    db_path = db_path or db_path_for(map_path)
    if force or not is_fresh(map_path, db_path):
        log(f"Đang chuyển {map_path.name} sang SQLite…")
        r = build(map_path, db_path)
        log(f"  {r['nodes']:,} nút · {r['edges']:,} cạnh · {r['seconds']}s → {db_path}")
        if r["dropped"]:
            log(f"  Bỏ {r['dropped']:,} cạnh có đầu không phải nút")
    return db_path


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", required=True)
    ap.add_argument("--db")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    ensure(Path(a.map), Path(a.db) if a.db else None, a.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
