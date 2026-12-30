#!/usr/bin/env python3
"""Local web viewer for code maps. Serves assets/web/ and a small JSON API on 127.0.0.1 only. Shows one Unity
project at a time; the page's start screen opens another one, builds a map, or deletes one. The desktop app runs
this same server inside its window (app.py).

Usage:
  python server.py [--project DIR | --map map.json] [--port 8765]     (neither: start screen)

API (GET, JSON):
  /api/app                                    open project, has it a map, where maps live, projects for the start
                                              screen (opened before + every map in the map folder)
  /api/meta                                   project, stats, folders, edge / node kind counts
  /api/overview                               whole project at class level (compact arrays, WebGL view)
  /api/search?q=&folder=                      nodes by name / id (exact names first)
  /api/usages?id=&limit=&uses=1               where a node is used, with a few code lines each
  /api/node?id=                               one node: members, incoming / outgoing grouped by kind
  /api/graph?id=&depth=1|2&dir=both|in|out&kinds=a,b&folder=
                                              neighbourhood around a node (capped);
                                              &level=class merges members into their class
  /api/source?id=                             source lines around a node's declaration
  /api/impact?id=&depth=1..4                  what depends on a node, level by level (impact.walk_up) + its users
                                              counts (impact.impact)
  /api/trace?id=                              entry points reaching a node, with the shortest path from each (flow)
  /api/file?f=&line=                          source lines of a project file (links in chat answers)
  /api/chat-info                              which AI engines (Claude Code / Codex) the chat tab can use
  /api/status                                 map freshness: files edited after the build, build state + progress
API (POST, JSON in, NDJSON stream out):
  /api/chat   {message, sessionId?, nodeId?, ctxKnown?, skills?, model?, engine? "claude"|"codex"}
                                              one chat turn through `claude -p` or `codex exec` (chat.py); a
                                              sessionId the engine no longer has starts a new conversation ("restarted")
  /api/rebuild {}                             run `codemap.py build` in the background, then serve the new map
  /api/open {project}                         open a Unity project (folder of it or of its repo)
  /api/forget {map}                           delete one map folder (not the open project's)
  /api/home {folder} | {reset: true}          move every map to another folder (`codemap.py home`)
  /api/assist {q, items: [[id, name, ways to ask]], engine?}   Mực: which app feature a question means (AI)
Other API calls answer 409 {noMap: true} while no map is open. Standard library only. Never writes to the project.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import itertools
import json
import mimetypes
import os
import queue
import re
import shutil
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.dont_write_bytecode = True  # no __pycache__ inside the skill folder
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app_link  # noqa: E402
import chat  # noqa: E402
import codemap  # noqa: E402
import connect  # noqa: E402
import map_db  # noqa: E402
import map_text  # noqa: E402
import runtime  # noqa: E402

# Windows reads these from the registry, where .js can be text/plain (module scripts then refuse to run)
for _t, _e in (("text/javascript", ".js"), ("text/javascript", ".mjs"), ("text/css", ".css"), ("image/svg+xml", ".svg")):
    mimetypes.add_type(_t, _e)

WEB_DIR = (runtime.ASSETS / "web").resolve()
TYPE_KINDS, ASSET_KINDS, DATA_KINDS = map_db.TYPE_KINDS, map_db.ASSET_KINDS, map_db.DATA_KINDS
LIMIT_L1 = 30        # neighbours per (direction, kind) around the centre
LIMIT_L2 = 6         # neighbours per (direction, kind) one step further
MAX_GRAPH_NODES = 160
MAX_LIST = 300       # rows per kind in the detail panel
SOURCE_BEFORE, SOURCE_AFTER = 12, 40
HEARTBEAT_SECONDS = 5  # chat stream: a ping line when the AI is quiet, so Stop / a closed page is noticed

_local = threading.local()


class RWLock:
    """Many readers (requests reading map.db) or one writer (swapping in a rebuilt map.db)."""

    def __init__(self):
        self._cond = threading.Condition()
        self._readers = 0
        self._writer = False

    def acquire_read(self):
        with self._cond:
            while self._writer:
                self._cond.wait()
            self._readers += 1

    def release_read(self):
        with self._cond:
            self._readers -= 1
            if not self._readers:
                self._cond.notify_all()

    def acquire_write(self):
        with self._cond:
            while self._writer:
                self._cond.wait()
            self._writer = True             # new readers wait from here on
            while self._readers:
                self._cond.wait()

    def release_write(self):
        with self._cond:
            self._writer = False
            self._cond.notify_all()


MAP_LOCK = RWLock()


def release_thread_connection():
    """Close this thread's SQLite connection (ThreadingHTTPServer makes one thread per request)."""
    c, owner = getattr(_local, "con", None), getattr(_local, "owner", None)
    if c is None:
        return
    _local.con = _local.gen = _local.owner = None
    if owner is not None:
        with owner._cons_lock:
            if c in owner._cons:
                owner._cons.remove(c)
    try:
        c.close()
    except sqlite3.Error:
        pass


class Store:
    def __init__(self, db: Path):
        self.db = db
        self.gen, self._cons, self._cons_lock = next(Store._gen), [], threading.Lock()
        con = self.con()
        self.meta = {k: v for k, v in con.execute("SELECT key, value FROM meta")}
        self.root = Path(self.meta["root"])
        self.edge_kinds = [k for (k,) in con.execute("SELECT DISTINCT kind FROM edges")]
        # Owner of every node (member -> containing type; type / asset -> itself), for the class view.
        rid_of, kind, cont = {}, {}, {}
        for rid, nid, k, c in con.execute("SELECT rid, id, k, c FROM nodes"):
            rid_of[nid], kind[rid], cont[rid] = rid, k, c
        self.owner: dict[int, int] = {}
        self.members: dict[int, list[int]] = {}
        for rid, k in kind.items():
            t = rid if k in TYPE_KINDS or k in ASSET_KINDS else rid_of.get(cont[rid] or "")
            self.owner[rid] = rid if t is None else t
            if t is not None and t != rid:
                self.members.setdefault(t, []).append(rid)

    _gen = itertools.count(1)

    def con(self) -> sqlite3.Connection:
        # One connection per thread and per Store, closed when the request ends (release_thread_connection);
        # close() shuts any left so Windows lets map.db be replaced.
        if getattr(_local, "gen", None) != self.gen:
            release_thread_connection()
            c = sqlite3.connect(map_db.ro_uri(self.db), uri=True, check_same_thread=False)
            c.row_factory = sqlite3.Row
            _local.con, _local.gen, _local.owner = c, self.gen, self
            with self._cons_lock:
                self._cons.append(c)
        return _local.con

    def close(self):
        with self._cons_lock:
            for c in self._cons:
                try:
                    c.close()
                except sqlite3.Error:
                    pass
            self._cons.clear()

    # ---- helpers -------------------------------------------------------------------------------
    @staticmethod
    def node_dict(r: sqlite3.Row) -> dict:
        d = {"id": r["id"], "k": r["k"], "n": r["n"], "f": r["f"], "l": r["l"],
             "nin": r["nin"], "nout": r["nout"]}
        if r["c"]:
            d["c"] = r["c"]
        if r["fl"]:
            d["fl"] = r["fl"].split(",")
        if r["fp"]:
            d["fp"] = r["fp"].split("\n")
        return d

    def row(self, node_id: str):
        return self.con().execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()

    # ---- endpoints -----------------------------------------------------------------------------
    def meta_info(self) -> dict:
        return {
            "root": self.meta["root"], "project": self.meta["project"], "generated": self.meta["generated"],
            "stats": json.loads(self.meta["stats"]), "folders": json.loads(self.meta["folders"]),
            "edgeKinds": json.loads(self.meta["edgeKinds"]), "nodeKinds": json.loads(self.meta["nodeKinds"]),
        }

    def overview(self) -> dict:
        """Whole project at class level (top-level types + assets), compact arrays for the WebGL view."""
        if self._overview is None:
            con = self.con()
            groups = json.loads(self.meta.get("groups", "[]"))
            gi = {g["key"]: i for i, g in enumerate(groups)}
            nodes = []
            for r in con.execute("SELECT n.rid, n.id, n.k, n.n, n.f, n.fl, o.grp, o.deg, o.members "
                                 "FROM onodes o JOIN nodes n ON n.rid=o.rid"):
                nodes.append([r[0], r[1], r[2], r[3].split("`")[0], r[4], r[5] or "", gi.get(r[6], -1), r[7], r[8]])
            edges = [list(e) for e in con.execute("SELECT a, b, w, wu, kinds FROM oedges")]
            body = json.dumps({"groups": groups, "nodes": nodes, "edges": edges,
                               "cols": {"nodes": ["rid", "id", "k", "n", "f", "fl", "grp", "deg", "members"],
                                        "edges": ["a", "b", "w", "wu", "kinds"]}},
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self._overview = body
        return self._overview

    _overview: bytes | None = None
    _KIND_ORDER = ["calls", "inspector", "attaches", "subscribes", "raises", "handles", "references", "creates",
                   "type-ref", "field-type", "inherits", "implements", "overrides", "anim-event", "string-call", "res-load", "nests",
                   "unsubscribes", "uses"]

    def usages(self, node_id: str, limit: int = 15, with_uses: bool | None = None) -> dict | None:
        """Where a node is used (a class: any of its members, from outside the class), each with a few code lines.
        with_uses=None: field reads/writes count for a field/property/event (that is how they are used)."""
        r = self.row(node_id)
        if r is None:
            return None
        if with_uses is None:
            with_uses = r["k"] in DATA_KINDS
        con = self.con()
        targets = [r["rid"]]
        if r["k"] in TYPE_KINDS:
            targets += self.members.get(r["rid"], [])
        rows = []
        cols = {c[1] for c in con.execute("PRAGMA table_info(edges)")}
        extra = "e.ls AS els, e.acc AS eacc" if {"ls", "acc"} <= cols else "NULL AS els, NULL AS eacc"  # older map.db
        for i in range(0, len(targets), 900):
            chunk = targets[i:i + 900]
            rows += con.execute(
                f"SELECT e.kind, e.line, {extra}, e.dst, s.* FROM edges e JOIN nodes s ON s.rid=e.src "
                f"WHERE e.dst IN ({','.join('?' * len(chunk))})" + ("" if with_uses else " AND e.kind != 'uses'"),
                chunk).fetchall()
        own = set(targets)
        rows = [x for x in rows if self.owner.get(x["rid"], x["rid"]) not in own or r["k"] not in TYPE_KINDS]
        order = {k: i for i, k in enumerate(self._KIND_ORDER)}
        rows.sort(key=lambda x: (order.get(x["kind"], 99), x["f"], x["line"] or x["l"]))
        total = len(rows)
        files: dict[str, list[str] | None] = {}
        items = []
        for x in rows[:limit]:
            target = con.execute("SELECT * FROM nodes WHERE rid=?", (x["dst"],)).fetchone()
            item = {"kind": x["kind"], "from": self.node_dict(x), "to": self.node_dict(target), "line": x["line"] or x["l"]}
            more = [int(v) for v in (x["els"] or "").split(",") if v and int(v) != item["line"]]
            if more:
                item["more"] = more          # other lines of the same use in the same member
            if x["eacc"]:
                item["acc"] = x["eacc"]      # uses: 1 read, 2 write, 3 both
            if x["k"] not in ASSET_KINDS:
                if x["f"] not in files:
                    p = (self.root / x["f"]).resolve()
                    files[x["f"]] = (p.read_bytes().decode("utf-8-sig", errors="replace").splitlines()
                                     if p.is_file() and str(p).startswith(str(self.root.resolve())) else None)
                text = files[x["f"]]
                if text:
                    ln = item["line"]
                    start = max(1, ln - 3)
                    item["start"] = start
                    item["lines"] = text[start - 1:min(len(text), ln + 3)]
            items.append(item)
        return {"node": self.node_dict(r), "total": total, "items": items}

    def impact_info(self, node_id: str, depth: int = 3, limit: int = 40) -> dict | None:
        """map_impact for the page: levels of dependents (code and assets), counts, cut."""
        import impact as imp_mod
        r = self.row(node_id)
        if r is None:
            return None
        w = imp_mod.walk_up(self, r, depth)
        nodes = w["nodes"]
        levels = []
        for entries in w["levels"]:
            items = [{"node": self.node_dict(nodes[e["rid"]]), "kind": e["kind"], "line": e["line"],
                      "base": bool(e["base"]), "to": nodes[e["to"]]["id"] if e["to"] in nodes else None}
                     for e in entries]
            items.sort(key=lambda x: (x["node"]["k"] not in ASSET_KINDS, x["node"]["f"], x["line"] or 0))
            levels.append({"total": len(items), "items": items[:limit]})
        imp = imp_mod.impact(self, r)
        counts = {"users": imp["users"], "classes": imp["classes"], "via_base": imp["via_base"],
                  "unity": sum(imp["unity"].values()), "attached": imp["attached"]}
        return {"node": self.node_dict(r), "levels": levels, "cut": w["cut"], "counts": counts}

    def trace_info(self, node_id: str, per_cat: int = 8) -> dict | None:
        """map_trace for the page: entry points by kind, each with its shortest path to the node."""
        import flow
        r = self.row(node_id)
        if r is None:
            return None
        res = flow.reach(self, flow._targets(self, r))
        best: dict[int, str] = {}
        for rid, c in res["entries"]:
            best.setdefault(rid, c)
        cats = []
        for c in flow.CATS:
            rs = sorted((x for x, cc in best.items() if cc == c),
                        key=lambda x: (res["dist"].get(x, 99), res["steps"].get(x, 0), res["nodes"][x]["f"]))
            if not rs:
                continue
            paths = []
            for x in rs[:per_cat]:
                steps = []
                for rid, kind, line, base in flow.path_of(res, x):
                    steps.append({"node": self.node_dict(res["nodes"][rid]), "kind": kind, "line": line,
                                  "base": bool(base), "how": flow.STEP_VI.get(kind or "", "")})
                paths.append({"steps": steps, "n": res["steps"].get(x, 0)})
            cats.append({"cat": c, "label": flow.CAT_VI[c], "total": len(rs), "paths": paths})
        return {"node": self.node_dict(r), "cats": cats, "cut": res["cut"]}

    def search(self, q: str, folder: str, limit: int = 40) -> dict:
        q = q.strip()
        if not q:
            return {"items": []}
        esc = lambda s: s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")  # noqa: E731
        like = "%" + esc(q) + "%"
        where, args = "(n LIKE ? ESCAPE '\\' OR id LIKE ? ESCAPE '\\')", [like, like]
        fsql, fargs = "", []
        if folder:
            fsql, fargs = " AND f LIKE ? ESCAPE '\\'", [esc(folder) + "/%"]
        con = self.con()
        # Exact names first (index on n), so a common word ("Player", "Play") still finds the class / method of that
        # name even when thousands of partial matches exist; then partial matches, capped.
        leaf = q.rsplit(".", 1)[-1]
        rows = {r["rid"]: r for r in con.execute(f"SELECT * FROM nodes WHERE n = ? COLLATE NOCASE{fsql} LIMIT 5000",
                                                  [leaf, *fargs])}
        for r in con.execute(f"SELECT * FROM nodes WHERE {where}{fsql} LIMIT 3000", [*args, *fargs]):
            rows.setdefault(r["rid"], r)
        total = con.execute(f"SELECT COUNT(*) FROM nodes WHERE {where}{fsql}", [*args, *fargs]).fetchone()[0]
        ql = q.lower()

        def rank(r):
            n = r["n"].split("`")[0]
            tail = r["id"].split(":", 1)[-1].split("(")[0].split("`")[0]
            tl, nl = tail.lower(), n.lower()
            if tl == ql or tl.endswith("." + ql):
                score = 0                                   # the id ends with what was typed
            elif nl == ql:
                score = 1                                   # same name
            else:
                score = 2 if nl.startswith(ql) else 3 if ql in nl else 4
            case = 0 if (tail == q or tail.endswith("." + q) or n == q) else 1
            kind = 0 if r["k"] in TYPE_KINDS else 1 if r["k"] in ("method", "ctor") else 2 if r["k"] in ASSET_KINDS else 3
            # outer names before nested ones, classes before members, same letter case, then most used
            return (score, tail.count("."), kind, case, -(r["nin"] or 0), len(r["n"]), r["id"])

        ranked = sorted(rows.values(), key=rank)
        return {"items": [self.node_dict(r) for r in ranked[:limit]], "total": max(total, len(rows))}

    def node(self, node_id: str) -> dict | None:
        r = self.row(node_id)
        if r is None:
            return None
        con = self.con()
        out = {"node": self.node_dict(r)}
        if r["c"]:
            p = self.row(r["c"])
            if p is not None:
                out["container"] = self.node_dict(p)
        if r["k"] in TYPE_KINDS:
            # Class view: which other classes / assets use this class (through any member), and the reverse.
            kinds = [k for k in self.edge_kinds if k != "uses"]
            for direction in ("in", "out"):
                per: dict[int, dict] = {}
                for (o, k), (cnt, _line) in self.class_edges(r["rid"], direction, kinds, "").items():
                    e = per.setdefault(o, {"total": 0, "kinds": {}})
                    e["total"] += cnt
                    e["kinds"][k] = e["kinds"].get(k, 0) + cnt
                items = []
                for o, e in sorted(per.items(), key=lambda x: (-x[1]["total"], x[0]))[:MAX_LIST]:
                    row = con.execute("SELECT * FROM nodes WHERE rid=?", (o,)).fetchone()
                    items.append(dict(self.node_dict(row), uses=e["total"], kinds=e["kinds"]))
                out["class_" + direction] = {"total": len(per), "items": items}
            out["members"] = [self.node_dict(m) for m in con.execute(
                "SELECT * FROM nodes WHERE c=? ORDER BY f, l LIMIT ?", (r["id"], MAX_LIST))]
            out["membersTotal"] = con.execute("SELECT COUNT(*) FROM nodes WHERE c=?", (r["id"],)).fetchone()[0]
        for direction, mine, other in (("in", "dst", "src"), ("out", "src", "dst")):
            groups = {}
            counts = dict(con.execute(f"SELECT kind, COUNT(*) FROM edges WHERE {mine}=? GROUP BY kind", (r["rid"],)).fetchall())
            for kind, total in counts.items():
                items = []
                for x in con.execute(
                        f"SELECT n.*, e.line AS eline FROM edges e JOIN nodes n ON n.rid=e.{other} "
                        f"WHERE e.{mine}=? AND e.kind=? ORDER BY n.f, n.l LIMIT ?", (r["rid"], kind, MAX_LIST)):
                    d = self.node_dict(x)
                    d["line"] = x["eline"]
                    items.append(d)
                groups[kind] = {"total": total, "items": items}
            out[direction] = groups
        return out

    def graph(self, node_id: str, depth: int, direction: str, kinds: list[str], folder: str,
              level: str = "detail") -> dict | None:
        center = self.row(node_id)
        if center is None:
            return None
        if level == "auto":  # a class is more useful merged with its members; a method on its own
            level = "class" if center["k"] in TYPE_KINDS else "detail"
        if level == "class":
            return self.class_graph(center, depth, direction, kinds, folder)
        con = self.con()
        if not kinds:
            return self._graph_out({center["rid"]: (0, 0)}, {}, [])
        kind_sql = ",".join("?" * len(kinds))
        folder_sql, folder_args = self._folder(folder)
        info = {center["rid"]: (0, 0)}          # rid -> (level, side: -1 in / +1 out / 0 centre)
        edges: dict[tuple[int, int, str], int] = {}
        truncated = []
        frontier = [(center["rid"], 0)]
        dirs = [d for d in ("in", "out") if direction in (d, "both")]
        for level in (1, 2)[:max(1, min(depth, 2))]:
            nxt = []
            limit = LIMIT_L1 if level == 1 else LIMIT_L2
            for rid, side in frontier:
                for d in dirs:
                    s = -1 if d == "in" else 1
                    if side not in (0, s):
                        continue  # callers of callers, callees of callees: keep each side going outward
                    mine, other = ("dst", "src") if d == "in" else ("src", "dst")
                    rows = con.execute(
                        f"SELECT e.{other} AS o, e.kind, e.line, n.f FROM edges e JOIN nodes n ON n.rid=e.{other} "
                        f"WHERE e.{mine}=? AND e.kind IN ({kind_sql}){folder_sql} ORDER BY e.kind, n.f, n.l",
                        [rid, *kinds, *folder_args]).fetchall()
                    by_kind: dict[str, list] = {}
                    for x in rows:
                        by_kind.setdefault(x["kind"], []).append(x)
                    for kind, xs in by_kind.items():
                        if len(xs) > limit and level == 1:
                            truncated.append({"dir": d, "kind": kind, "shown": limit, "total": len(xs)})
                        for x in xs[:limit]:
                            o = x["o"]
                            if o not in info:
                                if len(info) >= MAX_GRAPH_NODES:
                                    continue
                                info[o] = (level, s)
                                nxt.append((o, s))
                            key = (o, rid, kind) if d == "in" else (rid, o, kind)
                            edges.setdefault(key, x["line"])
            frontier = nxt
        return self._graph_out(info, {k: (1, ln) for k, ln in edges.items()}, truncated)

    def class_edges(self, type_rid: int, d: str, kinds: list[str], folder: str) -> dict[tuple[int, str], list]:
        """Edges between a class (itself + its members) and other classes / assets.
        Returns (other owner rid, kind) -> [number of member-level edges, first line]."""
        own = [type_rid, *self.members.get(type_rid, [])]
        mine, other = ("dst", "src") if d == "in" else ("src", "dst")
        folder_sql, folder_args = self._folder(folder)
        agg: dict[tuple[int, str], list] = {}
        if not kinds:
            return agg
        for i in range(0, len(own), 900):
            chunk = own[i:i + 900]
            sql = (f"SELECT e.{other}, e.kind, e.line FROM edges e JOIN nodes n ON n.rid=e.{other} "
                   f"WHERE e.{mine} IN ({','.join('?' * len(chunk))}) AND e.kind IN ({','.join('?' * len(kinds))}){folder_sql}")
            for o, k, line in self.con().execute(sql, [*chunk, *kinds, *folder_args]):
                t = self.owner.get(o, o)
                if t == type_rid:
                    continue  # inside the class itself
                a = agg.setdefault((t, k), [0, line])
                a[0] += 1
        return agg

    def class_graph(self, center, depth: int, direction: str, kinds: list[str], folder: str) -> dict:
        t0 = self.owner.get(center["rid"], center["rid"])
        info = {t0: (0, 0)}
        edges: dict[tuple[int, int, str], tuple[int, int]] = {}
        truncated = []
        frontier = [(t0, 0)]
        dirs = [d for d in ("in", "out") if direction in (d, "both")]
        for level in (1, 2)[:max(1, min(depth, 2))]:
            nxt = []
            limit = LIMIT_L1 if level == 1 else LIMIT_L2
            for rid, side in frontier:
                for d in dirs:
                    s = -1 if d == "in" else 1
                    if side not in (0, s):
                        continue
                    by_kind: dict[str, list] = {}
                    for (o, k), (cnt, line) in self.class_edges(rid, d, kinds, folder).items():
                        by_kind.setdefault(k, []).append((cnt, o, line))
                    for k, xs in by_kind.items():
                        xs.sort(key=lambda x: (-x[0], x[1]))
                        if len(xs) > limit and level == 1:
                            truncated.append({"dir": d, "kind": k, "shown": limit, "total": len(xs)})
                        for cnt, o, line in xs[:limit]:
                            if o not in info:
                                if len(info) >= MAX_GRAPH_NODES:
                                    continue
                                info[o] = (level, s)
                                nxt.append((o, s))
                            edges.setdefault((o, rid, k) if d == "in" else (rid, o, k), (cnt, line))
            frontier = nxt
        return self._graph_out(info, edges, truncated)

    def _graph_out(self, info: dict, edges: dict, truncated: list) -> dict:
        rows = {}
        ids = list(info)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in self.con().execute(f"SELECT * FROM nodes WHERE rid IN ({','.join('?' * len(chunk))})", chunk):
                rows[r["rid"]] = r
        centre = next(rid for rid, (lv, _) in info.items() if lv == 0)
        return {
            "center": rows[centre]["id"],
            "nodes": [dict(self.node_dict(rows[rid]), level=lv, side=sd) for rid, (lv, sd) in info.items() if rid in rows],
            "edges": [{"s": rows[a]["id"], "d": rows[b]["id"], "k": k, "n": cnt, "line": ln}
                      for (a, b, k), (cnt, ln) in edges.items() if a in rows and b in rows],
            "truncated": truncated,
            "capped": len(info) >= MAX_GRAPH_NODES,
        }

    @staticmethod
    def _folder(folder: str):
        if not folder:
            return "", []
        return " AND n.f LIKE ? ESCAPE '\\'", [folder.replace("%", "\\%").replace("_", "\\_") + "/%"]

    def source(self, node_id: str, line: int | None) -> dict | None:
        r = self.row(node_id)
        if r is None:
            return None
        if r["k"] in ASSET_KINDS:
            return {"file": r["f"], "asset": True}
        path = (self.root / r["f"]).resolve()
        try:
            path.relative_to(self.root.resolve())
        except ValueError:
            return None
        if not path.is_file():
            return {"file": r["f"], "missing": True}
        return self._lines(path, r["f"], line or r["l"])

    @staticmethod
    def _lines(path: Path, rel: str, focus: int) -> dict:
        text = path.read_bytes().decode("utf-8-sig", errors="replace").splitlines()
        focus = max(1, min(focus, len(text) or 1))
        start = max(1, focus - SOURCE_BEFORE)
        end = min(len(text), focus + SOURCE_AFTER)
        return {"file": rel, "focus": focus, "start": start, "lines": text[start - 1:end], "total": len(text)}

    def file_source(self, f: str, line: int | None) -> dict | None:
        """A project file by path (relative to the root, or absolute inside it), for links in chat answers."""
        f = f.strip().replace("\\", "/")
        root = self.root.resolve()
        p = Path(f)
        path = (p if p.is_absolute() else root / p).resolve()
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            return None
        if not path.is_file():
            # the answer may give a path from Assets/ — look it up in the map
            r = self.con().execute("SELECT f FROM nodes WHERE f LIKE ? ESCAPE '\\' LIMIT 1",
                                   ("%/" + f.lstrip("/").replace("%", "\\%").replace("_", "\\_"),)).fetchone()
            if r is None:
                return {"file": f, "missing": True}
            rel, path = r["f"], (root / r["f"]).resolve()
            if not path.is_file():
                return {"file": rel, "missing": True}
        if path.suffix.lower() in (".prefab", ".unity", ".asset", ".controller", ".anim", ".meta"):
            return {"file": rel, "asset": True}
        return self._lines(path, rel, line or 1)


class Rebuilder:
    """Map freshness for the page (files edited after the build) and building from the page ("Dựng bản đồ" for a
    project without a map, "Dựng lại" later): runs `codemap.py build` in the background, one at a time, shows its
    progress, then swaps in the new map.db. A background watcher also picks up a map rebuilt from the command line,
    and retries a swap that a running chat blocked. One Rebuilder per opened project; stop() when switching."""
    CACHE_SECONDS = 30
    WATCH_SECONDS = 5

    def __init__(self, project: Path, map_path: Path, db_path: Path):
        self.project, self.map_path, self.db_path = project, map_path.resolve(), db_path
        self.lock = threading.Lock()
        self.state, self.msg, self.started, self.log = "idle", "", 0.0, ""
        self.step, self.line = 0, ""        # build progress: 1 = C# code, 2 = Unity wiring; last output line
        self._changed: tuple[float, float, int, list[str]] | None = None  # (checked at, loaded mtime, n, sample)
        self._tmp_ready = False
        self.loaded_mtime = self.map_path.stat().st_mtime if self.map_path.is_file() else 0.0  # map.json served
        self._building_mtime = 0.0
        self._failed_mtime = 0.0            # a map.json that could not be converted: not retried until it changes
        self.proc: subprocess.Popen | None = None
        self.stopped = False

    def can_rebuild(self) -> bool:
        """Only when `codemap.py build` writes the very map this server shows."""
        return (codemap.map_dir(self.project) / "map.json").resolve() == self.map_path

    def changed(self, store: Store) -> tuple[int, list[str]]:
        """Code/asset files edited after the served map's build started (cached CACHE_SECONDS)."""
        if not self.loaded_mtime:
            return 0, []
        try:   # build start ('generated'): a file saved while the build ran is not in the map
            t = datetime.fromisoformat(store.meta.get("generated", "")).timestamp()
        except ValueError:
            t = self.loaded_mtime
        c = self._changed
        if c is None or c[1] != t or time.time() - c[0] > self.CACHE_SECONDS:
            n, sample = codemap.changed_since(self.project, t, limit=8)
            self._changed = c = (time.time(), t, n, sample)
        return c[2], c[3]

    def status(self, store: Store | None) -> dict:
        busy = self.state in ("building", "waiting")
        n, sample = (0, []) if busy or store is None else self.changed(store)
        return {"generated": store.meta["generated"] if store else None, "changed": n, "sample": sample,
                "canRebuild": self.can_rebuild(), "state": self.state, "msg": self.msg,
                "step": self.step, "line": self.line, "log": self.log[-3000:] if self.state == "error" else "",
                "seconds": int(time.time() - self.started) if self.started else 0}

    def start(self) -> tuple[bool, str]:
        if not self.can_rebuild():
            return False, f"Server này mở một bản đồ không nằm ở chỗ mặc định: dựng lại bằng lệnh {runtime.cli_text()} build."
        with self.lock:
            if self.stopped:
                return False, "Project đã đóng."
            if self.state in ("building", "waiting"):
                return False, "Đang dựng rồi."
            self.state, self.msg, self.started, self.log = "building", "", time.time(), ""
            self.step, self.line = 0, "Bắt đầu…"
            self._tmp_ready = False
        threading.Thread(target=self._run, daemon=True).start()
        return True, ""

    BUILD_SECONDS = 1800

    def _run(self):
        cmd = runtime.py_cmd("codemap", "build", "--project", str(self.project))
        lines: list[str] = []
        try:
            self.proc = proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                encoding="utf-8", errors="replace", bufsize=1,
                env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **runtime.own_group())
        except OSError as ex:
            self.state, self.msg = "error", str(ex)
            return
        if self.stopped:            # closed between start() and here
            self.kill_build()
        # Output is read in its own thread and the result comes from wait(): a helper process left holding the
        # pipe (a build server) must not keep the build "running", and a build that prints nothing still times out.
        watchdog = threading.Timer(self.BUILD_SECONDS, self.kill_build)
        watchdog.daemon = True
        watchdog.start()

        def read():
            for raw in proc.stdout:
                text = raw.rstrip()
                if not text.strip():
                    continue
                lines.append(text)
                del lines[:-200]
                if text.startswith("[1/2]"):
                    self.step = 1
                elif text.startswith("[2/2]"):
                    self.step = 2
                self.line = text.strip()[:200]

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            rc = proc.wait()
            reader.join(timeout=5)
        finally:
            watchdog.cancel()
            self.proc = None
        self.log = "\n".join(lines)[-6000:]
        if self.stopped:
            return
        if rc != 0:
            tail = [x for x in lines if x.strip()][-3:]
            timed_out = time.time() - self.started >= self.BUILD_SECONDS - 1
            self.state, self.msg = "error", ("quá 30 phút, đã dừng" if timed_out else " | ".join(tail) or f"mã lỗi {rc}")
            return
        try:
            same = self.map_path.stat().st_mtime == self.loaded_mtime
        except OSError:
            same = False
        if same:   # nothing changed since the last build: the build stopped at once, the served map is still exact
            self._changed = None
            self.state, self.msg = "idle", "Không có gì đổi từ lần dựng trước, bản đồ đang đúng."
            return
        self.state = "waiting"
        self._swap()

    def kill_build(self):
        runtime.kill_tree(self.proc)   # build runs the indexer and the wiring step as children

    def stop(self):
        """Project closed (another one opened, or the app quits): stop watching and any build in progress."""
        self.stopped = True
        self.kill_build()

    def watch(self):
        """Background loop: retry a blocked swap; load a map.json rebuilt from the command line."""
        while not self.stopped:
            time.sleep(self.WATCH_SECONDS)
            try:
                if self.stopped:
                    return
                if self.state == "waiting":
                    self._swap()
                elif (self.state in ("idle", "error") and self.map_path.is_file()
                      and self.map_path.stat().st_mtime > self.loaded_mtime + 1
                      and self.map_path.stat().st_mtime != self._failed_mtime):
                    with self.lock:
                        if self.state not in ("idle", "error"):
                            continue
                        self.state, self.msg, self.started, self._tmp_ready = "waiting", "", time.time(), False
                    self._swap()
            except OSError:
                pass  # map.json being replaced right now: next round

    def _swap(self):
        """Convert the new map.json to map.db and serve it. Windows refuses to replace an open file, so the swap
        waits for running requests (MAP_LOCK) and closes this server's connections; a running chat's MCP process
        can still hold the file -> state stays "waiting" and watch() retries."""
        with self.lock:
            if self.state != "waiting" or self.stopped:
                return
            tmp = map_db.tmp_path_for(self.db_path)
            try:
                if not self._tmp_ready:  # convert once (~2-10 s); retries only move the file
                    self._building_mtime = self.map_path.stat().st_mtime
                    self.line = "Chuẩn bị bản đồ để xem…"
                    map_db.build(self.map_path, self.db_path, replace=False)
                    self._tmp_ready = True
            except PermissionError:
                return  # map.json still being written, or a file is busy: watch() tries again
            except Exception as ex:  # noqa: BLE001 — keep serving the old map, show why
                self.state, self.msg = "error", f"{type(ex).__name__}: {ex}"
                self._failed_mtime = self._building_mtime
                return
            MAP_LOCK.acquire_write()
            try:
                if self.stopped or Handler.rebuilder is not self:
                    return
                if Handler.store is not None:
                    Handler.store.close()
                os.replace(tmp, self.db_path)
            except PermissionError:
                self.msg = "Bản đồ mới đã dựng xong, đang chờ câu hỏi AI chạy xong để nạp."
                return
            except Exception as ex:  # noqa: BLE001
                self.state, self.msg = "error", f"{type(ex).__name__}: {ex}"
                return
            else:
                try:
                    Handler.store = Store(self.db_path)
                    hold_map_lock(self.map_path)
                except Exception as ex:  # noqa: BLE001 — the old Store's connections are closed: show no map
                    Handler.store = None
                    self.state, self.msg = "error", f"{type(ex).__name__}: {ex}"
                    self._failed_mtime = self._building_mtime
                    return
            finally:
                MAP_LOCK.release_write()
            self._tmp_ready = False
            self.loaded_mtime = self._building_mtime
            self._changed = None
            self.state, self.msg = "idle", f"Đã nạp bản đồ mới sau {int(time.time() - self.started)} giây."


# ---------- which project is open ----------------------------------------------------------------------------------
# The server shows one project at a time; the page (start screen) can open another one, which closes this one.
SWITCH_LOCK = threading.Lock()
_map_lock: dict = {"path": None, "file": None}
APP_SETTINGS = Path.home() / ".iw-code-map-app.json"   # recent projects of the start screen (not where maps live)


def hold_map_lock(map_path: Path | None):
    """Keep server.lock open next to the shown map: Windows then refuses to rename/move the map folder, so
    `codemap.py home` cannot move the map away under a running server (map.db is only open during requests).
    macOS / Linux move open files without complaint: there the file is also locked, and `home` looks at the lock."""
    want = map_path.resolve().parent / "server.lock" if map_path else None
    if want == _map_lock["path"]:
        return
    if _map_lock["file"]:
        _map_lock["file"].close()
        if os.name == "nt":   # elsewhere this would also take away the file another server has locked
            try:
                _map_lock["path"].unlink()
            except OSError:
                pass
    _map_lock["path"], _map_lock["file"] = None, None
    if want and want.parent.is_dir():
        try:
            f = open(want, "w", encoding="utf-8")
            if os.name != "nt":
                import fcntl
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            f.write(f"pid {os.getpid()}\n")
            f.flush()
            _map_lock["path"], _map_lock["file"] = want, f
        except OSError:
            pass


def close_project():
    """No project open (before opening another, moving the maps, or quitting)."""
    with SWITCH_LOCK:
        _close_locked()


def _close_locked():
    rb = Handler.rebuilder
    if rb is not None:
        rb.stop()
        with rb.lock:   # a map.json -> map.db conversion of that project finishes first (it then sees stopped)
            pass
    MAP_LOCK.acquire_write()
    try:
        if Handler.store is not None:
            Handler.store.close()
        Handler.store, Handler.rebuilder, Handler.project = None, None, None
        hold_map_lock(None)
    finally:
        MAP_LOCK.release_write()


def open_project(project: Path, map_path: Path | None = None, db_path: Path | None = None):
    """Show this project: its map if it has one (converting map.json to map.db when needed, a few seconds), else
    nothing yet (the page offers to build it). map_path: a map somewhere else (`server.py --map`). The new map is
    made ready before the old project closes, so a failure leaves the old one open. Opening the project already
    shown changes nothing (a running "Dựng lại" goes on)."""
    with SWITCH_LOCK:
        _open_locked(project, map_path, db_path)
    remember_project(project)


def _open_locked(project: Path, map_path: Path | None = None, db_path: Path | None = None):
    map_path = (map_path or codemap.map_dir(project) / "map.json").resolve()
    rb_now = Handler.rebuilder
    if (rb_now is not None and not rb_now.stopped and rb_now.map_path == map_path
            and (Handler.store is not None or not map_path.is_file())):
        return
    if rb_now is not None and rb_now.map_path == map_path:
        _close_locked()   # same map, not ready yet (e.g. built from the command line): its files are converted now
    store = None
    db = db_path or map_db.db_path_for(map_path)
    if map_path.is_file():
        db = map_db.ensure(map_path, db_path, False, log=lambda *_: None)
        store = Store(db)
    try:
        _close_locked()
    except BaseException:
        if store is not None:
            store.close()
        raise
    rb = Rebuilder(project, map_path, db)
    MAP_LOCK.acquire_write()
    try:
        Handler.store, Handler.rebuilder, Handler.project = store, rb, project
        if store is not None:
            hold_map_lock(map_path)
    finally:
        MAP_LOCK.release_write()
    threading.Thread(target=rb.watch, daemon=True).start()


def _read_app_settings() -> dict:
    try:
        d = json.loads(APP_SETTINGS.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def remember_project(project: Path, forget: bool = False):
    d = _read_app_settings()
    key = os.path.normcase(str(project))
    recent = [p for p in d.get("recent", []) if isinstance(p, str) and os.path.normcase(p) != key]
    if not forget:
        recent.insert(0, str(project))
    d["recent"] = recent[:30]
    try:
        APP_SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _map_head(map_json: Path) -> tuple[str | None, str | None]:
    """(Unity project path, build time) from the top of a map.json, as written (not lower-cased)."""
    try:
        with open(map_json, "rb") as f:
            head = f.read(4096).decode("utf-8", "replace")
    except OSError:
        return None, None
    r, p = re.search(r'"root"\s*:\s*"([^"]+)"', head), re.search(r'"project"\s*:\s*"([^"]+)"', head)
    g = re.search(r'"generated"\s*:\s*"([^"]+)"', head)
    if not (r and p):
        return None, g.group(1) if g else None
    root, proj = Path(json.loads(f'"{r.group(1)}"')), json.loads(f'"{p.group(1)}"')
    return str(root / proj if proj not in ("", ".") else root), g.group(1) if g else None


def _folder_mb(d: Path) -> int:
    total = 0
    for f in d.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return round(total / 1048576)


def projects_list() -> list[dict]:
    """Start screen: projects opened before (most recent first) and every map in the map folder (also maps built by
    the skill / the command line)."""
    out: dict[str, dict] = {}
    current = os.path.normcase(str(Handler.project)) if Handler.project else None
    for p in _read_app_settings().get("recent", []):
        if isinstance(p, str):
            out.setdefault(os.path.normcase(p), {"project": p, "map": None, "generated": None, "mb": 0})
    for d in codemap._maps_in(codemap.home()):
        proj, gen = _map_head(d / "map.json")
        if not proj:
            continue
        e = out.setdefault(os.path.normcase(proj), {"project": proj, "map": None, "generated": None, "mb": 0})
        e.update(map=d.name, generated=gen, mb=_folder_mb(d))
    items = []
    for key, e in out.items():
        p = Path(e["project"])
        e["name"] = p.name
        e["exists"] = codemap.is_unity(p)
        e["current"] = key == current
        if e["map"] is None and e["exists"] and (codemap.map_dir(p) / "map.json").is_file():
            e["map"] = codemap.map_dir(p).name   # opened before, map built later from the command line
        items.append(e)
    return items


def forget_map(folder: str) -> str | None:
    """Delete one map folder (start screen "Xóa bản đồ"). None = done, else why not."""
    home = codemap.home().resolve()
    d = (home / folder).resolve()
    if d.parent != home or not ((d / "map.json").is_file() or (d / "map.db").is_file()):
        return "Không thấy bản đồ này."
    with SWITCH_LOCK:
        shown = [Handler.rebuilder.map_path.parent] if Handler.rebuilder is not None else []
        if Handler.project is not None:
            shown.append(codemap.map_dir(Handler.project).resolve())
        if d in shown:
            return "Project này đang mở. Mở project khác trước rồi xóa."
        proj, _ = _map_head(d / "map.json")
        # rename first: Windows refuses while any program holds a file in it (another CodeMap window, an AI answer
        # still running), and then nothing is deleted; rmtree alone would delete part of it before failing
        gone = d.with_name(d.name + ".cm-deleting")
        try:
            os.rename(d, gone)
        except OSError:
            return ("Chưa xóa: có chương trình khác đang mở bản đồ này (một cửa sổ CodeMap khác, hoặc AI đang trả "
                    "lời). Tắt nó rồi thử lại.")
        shutil.rmtree(gone, ignore_errors=True)
    if proj:
        remember_project(Path(proj), forget=True)
    return None


_gzip_cache: dict[bytes, bytes] = {}
_gzip_lock = threading.Lock()


def _gzip_cached(body: bytes) -> bytes:
    """gzip large bodies (overview JSON, vendor JS), cached by content hash (a few ms for 1 MB)."""
    key = hashlib.blake2b(body, digest_size=16).digest()
    with _gzip_lock:
        hit = _gzip_cache.get(key)
    if hit is None:
        hit = gzip.compress(body, compresslevel=6)
        with _gzip_lock:
            if len(_gzip_cache) > 32:
                _gzip_cache.clear()
            _gzip_cache[key] = hit
    return hit


class Handler(BaseHTTPRequestHandler):
    store: Store | None = None          # the open project's map (None: no project, or no map built yet)
    rebuilder: Rebuilder | None = None
    project: Path | None = None         # the open Unity project
    app_mode = False                    # started by the desktop app (it has a folder picker)
    # extra API the desktop app plugs in (its update check): ("GET" | "POST", name) -> fn(dict) -> (dict, status)
    app_api: dict = {}
    on_show = None                      # the app: get the user's eye after an AI showed something (no focus taken)
    ai_opened = (0.0, {})               # when an AI outside last switched the project, and what the page is told
    allowed_hosts: set[str] = set()

    live_sessions: set[str] = set()     # chat sessions with a `claude -p` / `codex exec` running now
    live_runs: set = set()              # running chat processes, killed when the app quits
    live_lock = threading.Lock()

    def log_message(self, fmt, *args):  # quiet
        pass

    def finish(self):
        try:
            super().finish()
        finally:
            release_thread_connection()

    def send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        if len(body) > 64_000 and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = _gzip_cached(body)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, code: int = 200):
        self.send(code, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                  "application/json; charset=utf-8")

    def do_GET(self):
        # Only answer requests addressed to localhost (blocks DNS-rebinding pages from reading the code).
        if self.headers.get("Host", "") not in self.allowed_hosts:
            return self.send(403, b"forbidden", "text/plain")
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path.startswith("/api/"):
                return self.api(u.path[5:], q)
            return self.static(u.path)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as ex:  # keep the server alive, show the error in the page
            self.json({"error": f"{type(ex).__name__}: {ex}"}, 500)

    def api(self, name: str, q: dict):
        """Calls that do not read map.db answer at once; the rest hold MAP_LOCK (map_api), so a waiting map swap
        never holds up a status poll or a slow update check, and they never hold up a swap."""
        s = self.store
        if name == "app":
            return self.json(app_info())
        if name == "status":
            rb = self.rebuilder
            return self.json(rb.status(s) if rb is not None else {"state": "none"})
        if ("GET", name) in self.app_api:
            body, code = self.app_api[("GET", name)](q)
            return self.json(body, code)
        if name == "app-update":   # outside the desktop app: no updates here (not a 404 error in the console)
            return self.json({"enabled": False, "available": False})
        if name == "connect":
            return self.json({"engines": connect.status()})
        if name == "chat-info":
            eng = chat.engines()
            return self.json({"available": any(e["available"] for e in eng), "engines": eng,
                              "skills": chat.skill_names()})
        MAP_LOCK.acquire_read()  # a map swap waits until this request is done with map.db
        try:
            return self.map_api(name, q)
        finally:
            MAP_LOCK.release_read()

    def map_api(self, name: str, q: dict):
        s = self.store
        if s is None:
            return self.json({"error": "Chưa có bản đồ: mở hoặc dựng một project ở màn đầu.", "noMap": True}, 409)
        if name == "meta":
            return self.json(s.meta_info())
        if name == "overview":
            return self.send(200, s.overview(), "application/json; charset=utf-8")
        if name == "usages":
            r = s.usages(q.get("id", ""), _int(q.get("limit"), 15, 1, 60), True if q.get("uses") == "1" else None)
            return self.json(r) if r is not None else self.json({"error": "không thấy nút"}, 404)
        if name == "search":
            return self.json(s.search(q.get("q", ""), q.get("folder", "")))
        if name == "file":
            line = q.get("line", "")
            r = s.file_source(q.get("f", ""), int(line) if line.isdigit() and int(line) > 0 else None)
            return self.json(r) if r is not None else self.json({"error": "file nằm ngoài project"}, 404)
        if name in ("node", "graph", "source", "impact", "trace"):
            nid = q.get("id", "")
            if name == "node":
                r = s.node(nid)
            elif name == "impact":
                r = s.impact_info(nid, _int(q.get("depth"), 3, 1, 4))
            elif name == "trace":
                r = s.trace_info(nid)
            elif name == "graph":
                kinds = [k for k in q.get("kinds", "").split(",") if k]
                r = s.graph(nid, _int(q.get("depth"), 1, 1, 9), q.get("dir", "both"), kinds, q.get("folder", ""),
                            q.get("level", "detail"))
            else:
                line = q.get("line")
                r = s.source(nid, int(line) if line and line.isdigit() and int(line) > 0 else None)
            return self.json(r) if r is not None else self.json({"error": "không thấy nút"}, 404)
        return self.json({"error": "không có API này"}, 404)

    def do_POST(self):
        try:
            return self._post()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as ex:  # keep the server alive, show the error in the page
            try:
                self.json({"error": f"{type(ex).__name__}: {ex}"}, 500)
            except OSError:
                pass

    def _post(self):
        if self.headers.get("Host", "") not in self.allowed_hosts:
            return self.send(403, b"forbidden", "text/plain")
        path = urlparse(self.path).path
        if path == "/api/ui":   # an AI outside (app_link.py): needs the key only this user's programs can read
            if not app_link.key_ok(self.headers.get(app_link.KEY_HEADER, "")):
                return self.json({"error": "forbidden"}, 403)
        # Only this page may start a chat: same-origin fetch always sends Origin; JSON content type forces
        # a CORS preflight (never answered) for any other site.
        elif self.headers.get("Origin", "") not in {f"http://{h}" for h in self.allowed_hosts}:
            return self.send(403, b"forbidden origin", "text/plain")
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(415, b"json only", "text/plain")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 64_000:
                return self.json({"error": "dữ liệu gửi lên quá dài"}, 413)
            req = json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, OSError):
            return self.json({"error": "dữ liệu gửi lên không đọc được"}, 400)
        if not isinstance(req, dict):
            return self.json({"error": "dữ liệu gửi lên phải là một object JSON"}, 400)
        if path == "/api/ui":
            return self.json(ui_command(str(req.get("action") or ""), req.get("args") if isinstance(req.get("args"), dict) else {}))
        if path == "/api/ui-next":   # the page waits here for commands from an AI outside
            page, focus = str(req.get("page") or "")[:80], req.get("focus")
            if (time.time() - Handler.ai_opened[0] < 60 and isinstance(req.get("shown"), str)
                    and os.path.normcase(req["shown"]) != os.path.normcase(shown_project())):
                return self.json({"cmds": [{"id": "", "action": "reload", "args": Handler.ai_opened[1]}]})
            got = req.get("got") if isinstance(req.get("got"), list) else []
            return self.json({"cmds": app_link.HUB.next(page, focus if isinstance(focus, (int, float)) else 0, got=got)})
        if path == "/api/ui-done":
            app_link.HUB.answer(str(req.get("id") or ""), {k: v for k, v in req.items() if k != "id"})
            return self.json({"ok": True})
        if path == "/api/ui-bye":
            app_link.HUB.bye(str(req.get("page") or "")[:80])
            return self.json({"ok": True})
        if path == "/api/connect":
            ok, text = connect.switch(str(req.get("engine") or ""), req.get("on") is True)
            return self.json({"ok": ok, "text": text, "engines": connect.status()})
        if path == "/api/rebuild":
            rb = self.rebuilder
            if rb is None:
                return self.json({"error": "Chưa mở project nào."}, 409)
            ok, why = rb.start()
            return self.json({"ok": True} if ok else {"error": why}, 200 if ok else 409)
        if path == "/api/open":
            return self.open_api(str(req.get("project") or "").strip())
        if path == "/api/forget":
            why = forget_map(str(req.get("map") or ""))
            return self.json({"ok": True} if why is None else {"error": why}, 200 if why is None else 409)
        if path == "/api/home":
            return self.home_api(str(req.get("folder") or "").strip(), bool(req.get("reset")))
        if path == "/api/assist":  # Mực (the page's helper) asks the machine's AI which app feature a question means
            body, code = chat.assist(req)
            return self.json(body, code)
        if ("POST", path[5:]) in self.app_api:
            body, code = self.app_api[("POST", path[5:])](req)
            return self.json(body, code)
        if path != "/api/chat":
            return self.json({"error": "không có API này"}, 404)
        message = str(req.get("message") or "").strip()[:8000]
        if not message:
            return self.json({"error": "câu hỏi rỗng"}, 400)
        MAP_LOCK.acquire_read()  # only while reading the map for the context; not during the answer
        try:
            s = self.store
            if s is None:
                return self.json({"error": "Chưa có bản đồ: mở hoặc dựng một project trước."}, 409)
            engine = req.get("engine") if req.get("engine") in chat.ENGINES else "claude"
            skills = req.get("skills") is not False
            # Codex reads its rules from AGENTS.md in the working folder: one folder per skills mode
            workdir = s.db.parent / (("chat-codex-skills" if skills else "chat-codex") if engine == "codex" else "chat")
            session_id = str(req.get("sessionId") or "") or None
            restarted = False
            if session_id and (not chat.UUID_RE.match(session_id) or not chat.session_exists(workdir, session_id, engine)):
                # the old conversation is gone (cleaned up by Claude Code / Codex, or the map moved): start a new one
                session_id, restarted = None, True
            prompt = message
            node_id = str(req.get("nodeId") or "")
            # The page sends the node it shows every time; ctxKnown = this conversation already has its summary.
            if node_id and (restarted or not session_id or not req.get("ctxKnown")):
                ctx = map_text.node(s, node_id, limit=15)
                if ctx:
                    if len(ctx) > 6000:
                        ctx = ctx[:6000] + "\n…(cắt bớt; dùng map_node để xem đủ)"
                    prompt = f"[Ngữ cảnh: nút người dùng đang xem trong bản đồ code]\n{ctx}\n[Hết ngữ cảnh]\n\n{message}"
            db, root, project, generated = s.db, s.root, s.meta["project"], s.meta["generated"]
        finally:
            MAP_LOCK.release_read()
            release_thread_connection()
        if session_id:
            with self.live_lock:
                if session_id in self.live_sessions:  # two `claude --resume` on one session would clash
                    return self.json({"error": "Câu trước trong cuộc này vẫn đang chạy. Chờ xong hoặc bấm Dừng."}, 409)
                self.live_sessions.add(session_id)
        try:
            run = chat.ChatRun(db=db, root=root, workdir=workdir, prompt=prompt, session_id=session_id,
                               project=project, generated=generated,
                               skills=skills, model=str(req.get("model") or "")[:60] or None,
                               engine=engine)
        except (FileNotFoundError, ValueError, OSError) as ex:
            self._end_session(session_id)
            return self.json({"error": str(ex)}, 500)
        with self.live_lock:
            self.live_runs.add(run)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()  # HTTP/1.0: the stream ends when the connection closes
        events: queue.Queue = queue.Queue()

        def pump():
            try:
                for ev in run.events():
                    events.put(ev)
            finally:
                events.put(None)

        threading.Thread(target=pump, daemon=True).start()
        try:
            if restarted:
                self.wfile.write(json.dumps({"t": "restarted"}).encode("utf-8") + b"\n")
            while True:
                try:
                    ev = events.get(timeout=HEARTBEAT_SECONDS)
                except queue.Empty:
                    ev = {"t": "ping"}  # while Claude thinks: a closed page (Stop) shows up as a write error
                if ev is None:
                    break
                self.wfile.write(json.dumps(ev, ensure_ascii=False).encode("utf-8") + b"\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # the page pressed Stop or closed
        finally:
            run.kill()
            with self.live_lock:
                self.live_runs.discard(run)
            self._end_session(session_id)

    def open_api(self, folder: str):
        """Start screen: open a Unity project (its folder or the repo holding it)."""
        if not folder:
            return self.json({"error": "Chưa chọn thư mục."}, 400)
        start = Path(os.path.expandvars(os.path.expanduser(folder)))
        if not start.is_dir():
            return self.json({"error": f"Không thấy thư mục {folder}."}, 404)
        p = codemap.find_project(str(start))
        if p is None:
            return self.json({"error": "Thư mục này không phải project Unity (cần có Assets/ và "
                                       "ProjectSettings/ProjectSettings.asset), cũng không chứa project nào."}, 404)
        warn = []
        if not any(p.glob("*.csproj")):
            warn.append("Chưa có file .csproj: mở project trong Unity một lần (Preferences > External Tools > "
                        "Regenerate project files) rồi mới dựng được bản đồ.")
        elif not (p / "Library" / "ScriptAssemblies").is_dir():
            warn.append("Chưa có Library/ScriptAssemblies: nên mở project trong Unity một lần, không thì vài lời gọi "
                        "không nối được.")
        if not runtime.has_git():
            warn.append("Máy chưa có git: vẫn dựng được nhưng chậm hơn, và không xem được thay đổi chưa commit.")
        try:
            open_project(p)
        except Exception as ex:  # noqa: BLE001 — e.g. map.db busy in another program
            return self.json({"error": f"Không mở được bản đồ: {type(ex).__name__}: {ex}"}, 500)
        return self.json({"ok": True, "project": str(p), "hasMap": Handler.store is not None, "warn": warn})

    def home_api(self, folder: str, reset: bool):
        """Move every map to another folder (codemap.py home), then reopen the project that was open."""
        if not folder and not reset:
            return self.json({"error": "Chưa chọn thư mục."}, 400)
        if self.rebuilder is not None and self.rebuilder.state in ("building", "waiting"):
            return self.json({"error": "Đang dựng bản đồ. Chờ xong rồi đổi chỗ lưu."}, 409)
        with self.live_lock:
            if self.live_runs:
                return self.json({"error": "AI đang trả lời. Chờ xong (hoặc bấm Dừng) rồi đổi chỗ lưu."}, 409)
        # the switch lock is held for the whole move: no open / delete / build can touch the maps meanwhile
        with SWITCH_LOCK:
            was = Handler.project
            _close_locked()
            try:
                r = subprocess.run(runtime.py_cmd("codemap", "home", *(["--reset"] if reset else [folder])),
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=1800,
                                   env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                rc, out = r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
            except (OSError, subprocess.TimeoutExpired) as ex:
                rc, out = -1, f"{type(ex).__name__}: {ex}"
            finally:
                if was is not None:
                    try:
                        _open_locked(was)
                    except Exception:  # noqa: BLE001 — the start screen shows it as not open
                        pass
        if rc != 0:
            return self.json({"error": out or f"mã lỗi {rc}"}, 409)
        return self.json({"ok": True, "text": out, "home": str(codemap.home())})

    def _end_session(self, session_id: str | None):
        if session_id:
            with self.live_lock:
                self.live_sessions.discard(session_id)

    def static(self, path: str):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        f = (WEB_DIR / rel).resolve()
        try:
            f.relative_to(WEB_DIR)
        except ValueError:
            return self.send(404, b"not found", "text/plain")
        if not f.is_file():
            return self.send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self.send(200, f.read_bytes(), ctype)


def _int(v, default: int, lo: int, hi: int) -> int:
    """A whole number from the query string, kept in [lo, hi]; default when missing or not a number."""
    v = (v or "").strip()
    return max(lo, min(int(v), hi)) if v.isascii() and v.isdigit() else default


def shown_project() -> str:
    """The Unity folder of the map being shown ("" = no map), as the page builds it from /api/meta."""
    s = Handler.store
    return f"{s.meta['root']}/{s.meta['project']}" if s is not None else ""


def ui_command(action: str, args: dict) -> dict:
    """One command from an AI outside (key checked). Only looking: show something, say what is shown, open a project."""
    p = Handler.project
    if action == "info":
        return {"ok": True, "app": Handler.app_mode, "project": str(p) if p else None, "version": runtime.app_version(),
                "hasMap": Handler.store is not None, "page": app_link.HUB.has_page()}
    if action == "state":
        return app_link.HUB.ask("state", args, wait_page=4)
    if action == "show":
        r = app_link.HUB.ask("show", args, wait_page=8)
    elif action == "open":
        r = _ui_open(Path(str(args.get("project") or "")), args)
    else:
        return {"ok": False, "text": f"không có lệnh {action}"}
    if r.get("ok") and Handler.on_show:
        try:
            Handler.on_show()
        except Exception:  # noqa: BLE001 — only a hint for the eye
            pass
    return r


def _ui_open(folder: Path, args: dict) -> dict:
    if not codemap.is_unity(folder):
        return {"ok": False, "text": f"{folder} không phải project Unity."}
    if app_link.HUB.has_page():
        r = app_link.HUB.ask("may_open", {})       # the user can switch this off in the page
        if not r.get("ok"):
            return r
    now = Handler.project
    if now is not None and os.path.normcase(str(now)) == os.path.normcase(str(folder)):
        return {"ok": True, "text": f"CodeMap đang mở sẵn {folder}."}
    if Handler.rebuilder is not None and Handler.rebuilder.state in ("building", "waiting"):
        return {"ok": False, "text": f"CodeMap đang dựng bản đồ của {now}. Chờ xong rồi chuyển project."}
    with Handler.live_lock:
        if Handler.live_runs:
            return {"ok": False, "text": "AI trong tab Hỏi AI đang trả lời. Chờ xong rồi chuyển project."}
    try:
        open_project(folder)
    except Exception as ex:  # noqa: BLE001 — e.g. map.db busy in another program
        return {"ok": False, "text": f"Không mở được bản đồ: {type(ex).__name__}: {ex}"}
    told = {"project": str(folder), "name": folder.name, "who": str(args.get("who") or "")[:40]}
    Handler.ai_opened = (time.time(), told)
    app_link.HUB.tell_all("reload", told)
    return {"ok": True, "text": f"Đã mở {folder} trong CodeMap." + (
        "" if Handler.store is not None else " Project này chưa có bản đồ: gọi map_build, xong cửa sổ tự hiện bản đồ.")}


def app_info() -> dict:
    p = Handler.project
    return {"app": Handler.app_mode, "project": str(p) if p else None, "name": p.name if p else None,
            "hasMap": Handler.store is not None, "home": str(codemap.home()), "homeSource": codemap.home_source(),
            "homeFixed": bool(os.environ.get("IW_CODEMAP_HOME")), "projects": projects_list(),
            "cli": runtime.cli_text(), "version": runtime.app_version(), "platform": sys.platform}


def shutdown():
    """The app is quitting: stop chats and builds, let go of the map."""
    app_link.unpublish()
    with Handler.live_lock:
        runs = list(Handler.live_runs)
    for run in runs:
        run.kill()
    close_project()


class OwnPortServer(ThreadingHTTPServer):
    """A port nobody else listens on. With http.server's default SO_REUSEADDR, Windows lets a second `serve` bind a
    port that is already listening, so two maps share 8765 and the browser may show the other one. Without it,
    Windows refuses a listening port but still allows a restart right away (tested 09/12/2026)."""
    allow_reuse_address = os.name != "nt"
    # the page asks for ~15 files and APIs at once on load (HTTP/1.0: one connection each); the default queue of 5
    # made Windows refuse some of them now and then, and the page stayed on "Đang tải…" forever
    request_queue_size = 128
    daemon_threads = True

    def server_bind(self):
        # http.server also looks up this computer's network name here, which can take many seconds on macOS
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def start_server(port: int, app_mode: bool = False) -> OwnPortServer | None:
    """Listen on 127.0.0.1, the first free port from `port` (10 tries). Serve with serve_forever()."""
    Handler.app_mode = app_mode
    for p in range(port, port + 10):
        try:
            server = OwnPortServer(("127.0.0.1", p), Handler)
        except OSError:
            continue
        p = server.server_address[1]
        Handler.allowed_hosts = {f"127.0.0.1:{p}", f"localhost:{p}"}
        app_link.publish(p)
        return server
    return None


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", help="map.json from unity_wiring.py (shown first)")
    ap.add_argument("--project", help="Unity project to open first (its map, or the page offers to build it)")
    ap.add_argument("--db", help="SQLite file (default: next to map.json)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--rebuild-db", action="store_true")
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    a = ap.parse_args()

    if a.map:
        map_path = Path(a.map)
        if not map_path.is_file():
            print(f"Không thấy {map_path}. Dựng bản đồ trước: {runtime.cli_text()} build --project <thư mục project>")
            return 2
        db = map_db.ensure(map_path, Path(a.db) if a.db else None, a.rebuild_db)
        proj, _ = _map_head(map_path)
        open_project(Path(proj) if proj else map_path.resolve().parent, map_path, db)
    elif a.project:
        p = codemap.find_project(a.project)
        if p is None:
            print(f"Không thấy project Unity ở {a.project}.")
            return 2
        open_project(p)

    server = start_server(a.port)
    if server is None:
        print(f"Cổng {a.port}–{a.port + 9} đều bận. Thử --port khác.")
        return 3
    url = f"http://localhost:{server.server_address[1]}"
    print(f"CodeMap: {url}   (Ctrl+C để tắt)", flush=True)
    if a.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
