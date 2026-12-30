#!/usr/bin/env python3
"""Add Unity wiring (prefab/scene/asset -> script, Inspector events, Animation events, nested prefabs)
to a code map produced by the Roslyn indexer.

Usage:
  python unity_wiring.py --project <Unity project dir> --code code.json --out map.json

Read-only on the project. Reads text-serialized .prefab/.unity/.asset/.controller/.anim and *.meta.
Edges added (src -> dst, kind):
  asset -> type     attaches      component/ScriptableObject/StateMachineBehaviour using the script
  asset -> member   inspector     persistent call (UnityEvent wired in the Inspector), resolved by type + method name
  asset -> member   anim-event    Animation Event functionName (candidates: Unity components with that method)
  asset -> asset    nests         prefab instance inside a prefab/scene (m_SourcePrefab)
  member -> member  string-call   Invoke/InvokeRepeating/StartCoroutine("M")... (M on the class or a base) and
                                  SendMessage/BroadcastMessage("M") (M on every MonoBehaviour); from the indexer's
                                  stringCalls list, matched by name only
  member -> asset   res-load      Resources.Load("a/b") / LoadAsync -> <any folder>/Resources/a/b.*

A script a nested prefab / prefab variant holds but the outer copy removed (PrefabInstance m_RemovedComponents,
m_RemovedGameObjects) is listed in map.json `unityDetached`: [[asset id, type id]] — the outer asset still nests the
prefab (and so seems to hold the script through `nests`), but Unity does not run it there.

Wiring that points at nothing (clicking it does nothing, Unity shows "Missing") is listed in map.json
`unityBroken`: [{k, f, line, type, member, reason, src?, api?}] with k = inspector | anim-event | missing-script |
string-call | res-load — the review of a change matches it against what the change removed or renamed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

TYPE_KINDS = {"class", "struct", "interface", "enum", "delegate"}
ASSET_EXT = {".prefab": "prefab", ".unity": "scene", ".asset": "asset", ".controller": "controller", ".anim": "anim"}
HEADER_RE = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?")
SCRIPT_RE = re.compile(r"^\s*m_Script: \{fileID: -?\d+, guid: ([0-9a-f]{32})")
SOURCE_PREFAB_RE = re.compile(r"^\s*m_SourcePrefab: \{fileID: -?\d+, guid: ([0-9a-f]{32})")
TARGET_RE = re.compile(r"^\s*- m_Target: \{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}))?")
TYPE_RE = re.compile(r"^\s*m_TargetAssemblyTypeName: (.*)$")
METHOD_RE = re.compile(r"^\s*m_MethodName: (\S*)")
FUNCTION_RE = re.compile(r"^\s*functionName: (\S+)")
GUID_RE = re.compile(r"^guid: ([0-9a-f]{32})")
FILEID_RE = re.compile(r"\{fileID: (-?\d+)")
# an Inspector event set on a nested prefab instance: m_Modifications `propertyPath: m_OnClick.m_PersistentCalls.
# m_Calls.Array.data[0].m_MethodName` + `value:` (method / type name) or `objectReference:` (target object)
MOD_CALL_RE = re.compile(r"^\s*propertyPath: (.+)\.m_PersistentCalls\.m_Calls\.Array\.data\[(\d+)\]\."
                         r"(m_MethodName|m_TargetAssemblyTypeName|m_Target)\s*$")
REMOVED_ITEM_RE = re.compile(r"^\s*- \{fileID: (-?\d+), guid: ([0-9a-f]{32})")
TRANSFORM_CLASSES = {"4", "224"}   # Transform, RectTransform
ID_MASK = 0xFFFFFFFFFFFFFFFF
NESTED_ID_MASK = 0x7FFFFFFFFFFFFFFF
SKIP_DIRS = {"Library", "Temp", "Logs", "obj", "Build", "Builds", "UserSettings"}
MAX_ANIM_CANDIDATES = 5


def git_files(project: Path) -> list[Path] | None:
    """Tracked + untracked (not ignored) files under Assets/ and Packages/, via git (fast on Windows)."""
    try:
        out = subprocess.run(["git", "-C", str(project), "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                              "--", "Assets", "Packages"], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [project / p for p in out.decode("utf-8", "replace").split("\0") if p]


def git_meta_guids(project: Path) -> dict[str, Path] | None:
    """guid -> asset path from every .meta, read with one `git grep` instead of opening 10k+ files."""
    try:
        # -c ...=false: the parser expects "path NUL text" whatever the user's git config says
        out = subprocess.run(["git", "-C", str(project), "-c", "grep.lineNumber=false", "-c", "grep.column=false",
                              "-c", "grep.fullName=true", "grep", "--untracked", "-z", "--full-name",
                              "-e", "^guid: ", "--", "*.meta"], capture_output=True, check=True).stdout
        top = Path(subprocess.run(["git", "-C", str(project), "rev-parse", "--show-toplevel"],
                                  capture_output=True, encoding="utf-8", errors="replace", check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return None
    result: dict[str, Path] = {}
    for rec in out.decode("utf-8", "replace").split("\n"):
        if "\0" not in rec:
            continue
        path, _, text = rec.partition("\0")
        m = GUID_RE.match(text.strip())
        if m and path.endswith(".meta"):
            result[m.group(1)] = (top / path[:-5])
    return result or None  # nothing parsed (odd git output): let the caller walk the folders instead


SELF_STRING_APIS = {"Invoke", "InvokeRepeating", "CancelInvoke", "IsInvoking", "StartCoroutine", "StopCoroutine"}
BROADCAST_APIS = {"SendMessage", "SendMessageUpwards", "BroadcastMessage"}
MAX_BROADCAST = 20


def resolve_string_calls(calls: list, by_id: dict, members_by_type: dict, bases: dict, files: list[Path], rel,
                         new_nodes: dict, stats: dict, broken: list) -> tuple[dict, list[str]]:
    """[owner, api, string, receiver type id, line] -> {(src, dst, kind): line}. Approximate: matched by name only."""
    def methods_named(t: str, name: str) -> list[str]:
        # the class itself first, then its bases (Unity looks up the method on the object's class chain)
        seen, stack = set(), [t]
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            ids = [i for i in members_by_type.get(cur, {}).get(name, []) if by_id.get(i, {}).get("k") == "method"]
            if ids:
                return ids
            stack.extend(bases.get(cur, []))
        return []

    component_methods: dict[str, list[str]] = defaultdict(list)
    for n in by_id.values():
        if n["k"] == "method" and "unity-component" in by_id.get(n.get("c") or "", {}).get("fl", []):
            component_methods[n["n"]].append(n["id"])
    res_index: dict[str, list[Path]] = defaultdict(list)
    if any(c[1].startswith("Resources.") for c in calls):
        for p in files:
            if p.suffix == ".meta":
                continue
            s = p.as_posix()
            i = s.find("/Resources/")
            while i >= 0:
                key = s[i + 11:]
                res_index[key.rsplit(".", 1)[0] if "." in key.rsplit("/", 1)[-1] else key].append(p)
                i = s.find("/Resources/", i + 1)
    res_lower = {k.lower(): v for k, v in res_index.items()}

    out: dict[tuple[str, str, str], int] = {}
    unresolved: list[str] = []

    def miss(reason: str, owner: str, api: str, value: str, line: int = 0, recv: str = ""):
        stats[reason] += 1
        if reason == "stringCallNoTarget":
            broken.append({"k": "res-load" if api.startswith("Resources.") else "string-call",
                           "f": by_id[owner]["f"], "line": line or 0, "type": recv or "", "member": value,
                           "reason": "no-target", "src": owner, "api": api})
        if len(unresolved) < 300:
            unresolved.append(f"[{'không thấy đích' if reason == 'stringCallNoTarget' else 'không rõ kiểu'}] "
                              f"{api}(\"{value}\") trong {owner}")

    for owner, api, value, recv, line in calls:
        if owner not in by_id:
            continue
        if api in SELF_STRING_APIS:
            if not recv:
                miss("stringCallNoReceiver", owner, api, value)
                continue
            targets, kind = methods_named(recv, value), "string-call"
        elif api in BROADCAST_APIS:
            targets, kind = component_methods.get(value, []), "string-call"
            if len(targets) > MAX_BROADCAST:
                stats["stringCallBroadcastCapped"] += 1
                targets = targets[:MAX_BROADCAST]
        else:  # Resources.Load / LoadAsync
            paths = res_index.get(value.strip("/")) or res_lower.get(value.strip("/").lower(), [])
            targets, kind = [], "res-load"
            for p in paths:
                aid = "A:" + rel(p)
                if aid not in by_id:
                    new_nodes.setdefault(aid, {"id": aid, "k": ASSET_EXT.get(p.suffix, "asset"), "n": p.name, "f": rel(p), "l": 1})
                targets.append(aid)
        if not targets:
            miss("stringCallNoTarget", owner, api, value, line, recv or "")
            continue
        stats["stringCallResolved"] += 1
        for t in targets:
            if t != owner:
                key = (owner, t, kind)
                out[key] = min(out.get(key, line), line)
    return out, unresolved


def walk(project: Path):
    for top in ("Assets", "Packages"):
        base = project / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for f in filenames:
                yield Path(dirpath) / f


def read_guid(meta: Path) -> str | None:
    try:
        with meta.open(encoding="utf-8", errors="replace") as fh:
            for _ in range(4):
                m = GUID_RE.match(fh.readline())
                if m:
                    return m.group(1)
    except OSError:
        pass
    return None


def is_text_yaml(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(5) == b"%YAML"
    except OSError:
        return False


def nested_id(instance: int, source: int) -> int:
    """fileID Unity gives, in the outer file, to object `source` of the prefab placed by PrefabInstance `instance`."""
    return ((instance & ID_MASK) ^ (source & ID_MASK)) & NESTED_ID_MASK


def scan_asset(path: Path):
    """Return scripts (component fileID -> guid), calls, functions (name -> first line), nested prefab guids, and the
    object tree: {"go": {script component fileID: GameObject fileID}, "tr": [[transform, GameObject, parent]],
    "pi": [[PrefabInstance fileID, source guid, parent transform, removed components, removed GameObjects]]}."""
    comps: dict[str, str] = {}
    comp_go: dict[str, int] = {}
    trans: list[dict] = []
    insts: list[dict] = []
    cur: dict | None = None      # the full (not stripped) transform or PrefabInstance being read
    removed_list: str | None = None
    mod = None                   # (field, call) of the m_Modifications entry being read
    calls: list[tuple[str, str | None, str, str, int]] = []  # (target fileID, target guid, type name, method, line)
    functions: dict[str, int] = {}
    nested: set[str] = set()
    cls = None
    anchor = None
    pending: dict | None = None

    def flush():
        nonlocal pending
        if pending and pending.get("method"):
            calls.append((pending["fid"], pending["guid"], pending.get("type", ""), pending["method"],
                          pending.get("line", 0)))
        pending = None

    with path.open(encoding="utf-8", errors="replace") as fh:
        for ln, line in enumerate(fh, 1):
            if line.startswith("---"):
                flush()
                m = HEADER_RE.match(line)
                cls, anchor = (m.group(1), m.group(2)) if m and not m.group(3) else (None, None)
                removed_list, cur = None, None
                if cls in TRANSFORM_CLASSES:
                    cur = {"t": "tr", "id": int(anchor), "go": 0, "father": 0}
                    trans.append(cur)
                elif cls == "1001":
                    cur = {"t": "pi", "id": int(anchor), "src": "", "parent": 0, "rc": [], "rg": [], "mods": {}}
                    insts.append(cur)
                continue
            if cur is not None:
                st = line.lstrip()
                if removed_list is not None:
                    m = REMOVED_ITEM_RE.match(line)
                    if m:
                        cur[removed_list].append([int(m.group(1)), m.group(2)])
                        continue
                    if not st.startswith("type:"):      # the list ended (a long item wraps onto "type: 3}")
                        removed_list = None
                if cur["t"] == "tr":
                    if st.startswith("m_GameObject:") and (m := FILEID_RE.search(line)):
                        cur["go"] = int(m.group(1))
                    elif st.startswith("m_Father:") and (m := FILEID_RE.search(line)):
                        cur["father"] = int(m.group(1))
                elif st.startswith("m_TransformParent:") and (m := FILEID_RE.search(line)):
                    cur["parent"] = int(m.group(1))
                elif st.startswith("m_RemovedComponents:") and not st.rstrip().endswith("[]"):
                    removed_list = "rc"
                elif st.startswith("m_RemovedGameObjects:") and not st.rstrip().endswith("[]"):
                    removed_list = "rg"
                elif st.startswith("m_SourcePrefab:") and (m := SOURCE_PREFAB_RE.match(line)):
                    cur["src"] = m.group(1)
                elif st.startswith("- target:"):
                    mod = None
                elif st.startswith("propertyPath:"):
                    m = MOD_CALL_RE.match(line)
                    mod = None
                    if m:
                        mod = (m.group(3), cur["mods"].setdefault((m.group(1), int(m.group(2))), {"line": ln}))
                        if m.group(3) == "m_MethodName":
                            mod[1]["line"] = ln
                elif mod is not None and st.startswith("value:"):
                    if mod[0] != "m_Target":
                        mod[1][mod[0]] = st[6:].strip().strip("'\"")
                elif mod is not None and st.startswith("objectReference:"):
                    if mod[0] == "m_Target" and (m := FILEID_RE.search(line)):
                        g = re.search(r"guid: ([0-9a-f]{32})", line)
                        mod[1]["target"] = (m.group(1), g.group(1) if g else None)
                    mod = None
            if cls == "114" and line.startswith("  m_GameObject:") and (m := FILEID_RE.search(line)):
                comp_go[anchor] = int(m.group(1))
                continue
            if "m_Script:" in line and cls == "114":
                m = SCRIPT_RE.match(line)
                if m and anchor:
                    comps[anchor] = m.group(1)
                continue
            if "m_SourcePrefab:" in line:
                m = SOURCE_PREFAB_RE.match(line)
                if m:
                    nested.add(m.group(1))
                continue
            if "- m_Target:" in line:
                flush()
                m = TARGET_RE.match(line)
                if m:
                    pending = {"fid": m.group(1), "guid": m.group(2)}
                continue
            if pending is not None:
                if "m_TargetAssemblyTypeName:" in line:
                    m = TYPE_RE.match(line)
                    pending["type"] = m.group(1).split(",")[0].strip() if m else ""
                elif "m_MethodName:" in line:
                    m = METHOD_RE.match(line)
                    pending["method"] = m.group(1) if m else ""
                    pending["line"] = ln
                elif "m_Mode:" in line or "m_CallState:" in line:
                    flush()
            if "functionName:" in line:
                m = FUNCTION_RE.match(line)
                if m:
                    functions.setdefault(m.group(1), ln)
    flush()
    for pi in insts:             # Inspector events set on nested instances (method name set here)
        for c in pi["mods"].values():
            if c.get("m_MethodName"):
                fid, guid = c.get("target", ("", None))
                calls.append((fid, guid, (c.get("m_TargetAssemblyTypeName") or "").split(",")[0].strip(),
                              c["m_MethodName"], c["line"]))
    tree = {"go": {a: g for a, g in comp_go.items() if a in comps},
            "tr": [[t["id"], t["go"], t["father"]] for t in trans],
            "pi": [[p["id"], p["src"], p["parent"], [x[0] for x in p["rc"] if x[1] == p["src"]],
                    [x[0] for x in p["rg"] if x[1] == p["src"]]] for p in insts if p["src"]]}
    return comps, calls, functions, nested, tree


class NestedScripts:
    """The scripts a prefab / scene really holds, nested prefabs included, after what each PrefabInstance removed
    (m_RemovedComponents, and every component on or below a GameObject in m_RemovedGameObjects). Object fileIDs of a
    nested prefab are mapped into the outer file the way Unity does (nested_id), so a removal made in a middle prefab
    of an object from a deeper one applies."""

    def __init__(self, trees: dict, asset_of_guid):
        self.trees = trees               # asset key -> (comps {fileID str: script guid}, tree from scan_asset)
        self.asset_of_guid = asset_of_guid
        self._memo: dict[str, tuple] = {}
        self._children: dict[str, dict] = {}

    def objects(self, key: str, stack: frozenset = frozenset()) -> tuple[dict, dict, dict]:
        """({script component: script guid}, {script component: GameObject}, {transform: (GameObject, parent)}),
        fileIDs in the file of asset `key`."""
        if key in self._memo:
            return self._memo[key]
        comps_s, tree = self.trees.get(key, ({}, None))
        tree = tree or {}
        comps = {int(a): g for a, g in comps_s.items()}
        cgo = {int(a): g for a, g in tree.get("go", {}).items()}
        trans = {t: (g, f) for t, g, f in tree.get("tr", [])}
        cut = False                      # a nesting cycle (broken data) skipped: do not remember a partial result
        for inst, src, parent, rc, rg in tree.get("pi", []):
            skey = self.asset_of_guid(src)
            if skey is None:
                continue
            if skey == key or skey in stack:
                cut = True
                continue
            s_comps, s_cgo, s_trans = self.objects(skey, stack | {key})
            gone_go = self._below(set(rg), s_trans, skey)
            gone = set(rc) | {c for c, g in s_cgo.items() if g in gone_go}
            for c, g in s_comps.items():
                if c not in gone:
                    comps[nested_id(inst, c)] = g
                    if c in s_cgo:
                        cgo[nested_id(inst, c)] = nested_id(inst, s_cgo[c])
            for t, (g, f) in s_trans.items():
                if g not in gone_go:
                    trans[nested_id(inst, t)] = (nested_id(inst, g), nested_id(inst, f) if f else parent)
        if cut:
            return comps, cgo, trans
        self._memo[key] = (comps, cgo, trans)
        return self._memo[key]

    def _below(self, gos: set[int], trans: dict, key: str) -> set[int]:
        """The GameObjects gos and every GameObject under them (trans = the transforms of asset `key`)."""
        if not gos:
            return set()
        if key not in self._children:
            children: dict[int, list[int]] = defaultdict(list)
            for t, (_g, f) in trans.items():
                children[f].append(t)
            self._children[key] = children
        children = self._children[key]
        out, todo, seen = set(gos), [t for t, (g, _f) in trans.items() if g in gos], set()
        while todo:
            t = todo.pop()
            if t in seen:
                continue
            seen.add(t)
            for c in children.get(t, []):
                out.add(trans[c][0])
                todo.append(c)
        return out


CACHE_VERSION = 3   # bump when scan_asset() reads something new


def load_cache(path: str | None) -> dict:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data["assets"] if data.get("version") == CACHE_VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def save_cache(path: str, assets: dict):
    tmp = Path(path + f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps({"version": CACHE_VERSION, "assets": assets}, ensure_ascii=False,
                                  separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def detached_scripts(trees: dict, resolver: "NestedScripts", script_type, edges: set) -> list[list[str]]:
    """[asset id, type id] where the asset nests a prefab holding the script (attaches through nests) but every
    copy of it was removed in this asset (NestedScripts) — the db subtracts these from what the asset holds."""
    if not any(pi[3] or pi[4] for _c, t in trees.values() for pi in (t or {}).get("pi", [])):
        return []
    attaches: dict[str, set[str]] = defaultdict(set)
    nests: dict[str, set[str]] = defaultdict(set)
    for s, d, k in edges:
        if k == "attaches":
            attaches[s].add(d)
        elif k == "nests":
            nests[s].add(d)
    naive_memo: dict[str, set[str]] = {}

    def naive(aid: str, stack: frozenset = frozenset()) -> set[str]:   # what the edges alone say
        if aid in naive_memo:
            return naive_memo[aid]
        out, cut = set(attaches.get(aid, ())), False
        for c in nests.get(aid, ()):
            if c not in stack and c != aid:
                out |= naive(c, stack | {aid})
            else:
                cut = True
        if not cut:
            naive_memo[aid] = out
        return out

    out = []
    for key, (_comps, tree) in sorted(trees.items()):
        if not (tree or {}).get("pi"):
            continue
        aid = "A:" + key
        real = {t for g in resolver.objects(key)[0].values() if (t := script_type(g))}
        out.extend([aid, t] for t in sorted(naive(aid) - real))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--code", required=True, help="code.json from the Roslyn indexer")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", help="scan results per asset file, reused while the file's size and time are the same")
    ap.add_argument("--no-cache", action="store_true", help="scan every asset again (the cache is rewritten)")
    ap.add_argument("--generated", help="build start time (local, YYYY-MM-DDTHH:MM:SS.mmm) written as the map's "
                    "'generated': files saved while the build ran then count as edited after it")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    t0 = time.time()
    code = json.loads(Path(args.code).read_text(encoding="utf-8"))
    root = Path(code["root"])
    project = Path(args.project).resolve()

    def rel(p: Path) -> str:
        return os.path.relpath(p, root).replace("\\", "/")

    nodes = code["nodes"]
    by_id = {n["id"]: n for n in nodes}
    types_by_file: dict[str, list[dict]] = defaultdict(list)
    members_by_type: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    unity_methods_by_name: dict[str, list[str]] = defaultdict(list)
    for n in nodes:
        if n["k"] in ("class", "struct", "interface", "enum", "delegate"):
            for f in n.get("fp") or [n["f"]]:  # a partial type is listed under every file declaring it
                types_by_file[f].append(n)
        elif n.get("c"):
            members_by_type[n["c"]][n["n"]].append(n["id"])
            if n["k"] == "method" and n.get("c") in by_id and any(
                    f in by_id[n["c"]].get("fl", []) for f in ("unity-component", "unity-so")):
                unity_methods_by_name[n["n"]].append(n["id"])
    bases: dict[str, list[str]] = defaultdict(list)
    for s, d, k, *_ in code["edges"]:
        if k == "inherits":
            bases[s].append(d)

    # 1. guid -> path (scripts and assets)
    t1 = time.time()
    guid_path = git_meta_guids(project)
    files = git_files(project)
    if guid_path is None or files is None:  # not a git repo: walk the folders
        guid_path, files = {}, []
        for p in walk(project):
            files.append(p)
            if p.suffix == ".meta" and (g := read_guid(p)):
                guid_path[g] = p.with_suffix("")
    assets = [p for p in files if p.suffix in ASSET_EXT]
    t_meta = time.time() - t1

    def script_type(guid: str) -> str | None:
        p = guid_path.get(guid)
        if not p or p.suffix != ".cs":
            return None
        cands = types_by_file.get(rel(p), [])
        for t in cands:  # Unity rule: class name == file name
            if t["n"] == p.stem:
                return t["id"]
        if len(cands) == 1:
            return cands[0]["id"]
        # No class named like the file: Unity (checked with 2022.3) still runs the one top-level MonoBehaviour /
        # ScriptableObject class of the file (ItemParticleSystemV4.cs holding ItemParticleSystemBase + nested types).
        top = [t for t in cands if t["k"] == "class" and by_id.get(t.get("c") or "", {}).get("k") not in TYPE_KINDS
               and {"unity-component", "unity-so"} & set(t.get("fl", [])) and "abstract" not in t.get("fl", [])
               and "`" not in t["id"]]   # Unity cannot add an abstract or generic class
        return top[0]["id"] if len(top) == 1 else None

    def find_member(type_id: str, name: str) -> str | None:
        seen = set()
        stack = [type_id]
        while stack:
            t = stack.pop()
            if t in seen:
                continue
            seen.add(t)
            ids = members_by_type.get(t, {}).get(name)
            if ids:
                return ids[0]
            stack.extend(bases.get(t, []))
        return None

    # 2. scan assets (a file whose size and last write time did not change reuses its last scan)
    t2 = time.time()
    cache = {} if args.no_cache else load_cache(args.cache)
    new_cache: dict[str, list] = {}
    reused = 0
    new_nodes: dict[str, dict] = {}
    edges: set[tuple[str, str, str]] = set()
    stats = defaultdict(int)
    unresolved_calls: list[str] = []
    scripts_not_in_map: set[str] = set()
    broken: list[dict] = []
    trees: dict[str, tuple] = {}
    deferred: list[tuple] = []

    def inspector_call(aid: str, akey: str, script_guid: str | None, tname: str, method: str, mline: int,
                       out_edges: set) -> None:
        """One persistent call (UnityEvent wired in the Inspector): an `inspector` edge to the method on the type
        Unity wrote (or on the target component's script), else a dangling / unknown entry in `broken`."""
        type_id = "T:" + tname.replace("+", ".") if tname else None
        if type_id not in by_id:
            type_id = None
        if type_id is None and script_guid:
            type_id = script_type(script_guid)
        member = find_member(type_id, method) if type_id else None
        if member:
            out_edges.add((aid, member, "inspector"))
            stats["inspectorResolved"] += 1
            return
        # Why it did not resolve: a type name Unity wrote that no longer exists, or a method missing on
        # a known type, is a dangling event (clicking it does nothing); otherwise the target is unknown.
        if tname and "T:" + tname.replace("+", ".") not in by_id:
            reason = "missing-type"
        elif type_id:
            reason = "missing-method"
        else:
            reason = "unknown-target"
        stats["inspector-" + reason] += 1
        broken.append({"k": "inspector", "f": akey, "line": mline, "type": tname or "", "member": method,
                       "reason": reason})
        if len(unresolved_calls) < 500:
            unresolved_calls.append(f"[{reason}] {akey}: {tname or '?'}.{method}")
    for p in assets:
        try:
            st = p.stat()
        except OSError:
            stats["unreadable"] += 1
            continue
        key, sig = rel(p), [st.st_size, st.st_mtime_ns]
        hit = cache.get(key)
        if hit is not None and hit[:2] == sig:
            entry = hit
            reused += 1
        else:
            if not is_text_yaml(p):
                entry = sig + [None]
            else:
                try:
                    comps, calls, functions, nested, tree = scan_asset(p)
                except OSError:
                    stats["unreadable"] += 1
                    continue
                entry = sig + [[comps, [list(c) for c in calls], functions, sorted(nested), tree]]
        new_cache[key] = entry
        if entry[2] is None:
            stats["binaryAssetsSkipped"] += 1
            continue
        comps, calls, functions, nested = entry[2][0], [tuple(c) for c in entry[2][1]], entry[2][2], set(entry[2][3])
        if comps or nested:
            trees[key] = (comps, entry[2][4])
        if not (comps or calls or functions or nested):
            continue
        aid = "A:" + rel(p)
        asset_edges: set[tuple[str, str, str]] = set()
        for guid in set(comps.values()):
            t = script_type(guid)
            if t:
                asset_edges.add((aid, t, "attaches"))
            elif guid in guid_path and guid_path[guid].suffix == ".cs":
                # No class named like the file: script commented out, renamed class, or a folder Unity ignores
                # (".hidden", "name~"). Unity shows these components as "Missing (Mono Script)".
                stats["scriptNotInMap"] += 1
                scripts_not_in_map.add(rel(guid_path[guid]))
                broken.append({"k": "missing-script", "f": rel(p), "line": 0, "type": guid_path[guid].stem,
                               "member": rel(guid_path[guid]), "reason": "no-class"})
        for fid, tguid, tname, method, mline in calls:
            if not method:
                continue
            if tname and "T:" + tname.replace("+", ".") not in by_id and \
                    tname.startswith(("UnityEngine.", "UnityEditor.", "TMPro.", "System.")):
                stats["inspectorExternal"] += 1  # wired straight to an engine/library API
                continue
            if not tname and fid not in comps and not tguid and fid not in ("", "0") and (comps or nested):
                deferred.append((aid, key, fid, method, mline))   # a component of a nested prefab
                continue
            inspector_call(aid, key, comps.get(fid), tname, method, mline, asset_edges)
        for fn, fline in functions.items():
            cands = unity_methods_by_name.get(fn, [])
            if not cands:
                stats["animEventUnresolved"] += 1
                broken.append({"k": "anim-event", "f": rel(p), "line": fline, "type": "", "member": fn,
                               "reason": "missing-method"})
                continue
            if len(cands) > 1:
                stats["animEventAmbiguous"] += 1
            for c in cands[:MAX_ANIM_CANDIDATES]:
                asset_edges.add((aid, c, "anim-event"))
        for g in nested:
            target = guid_path.get(g)
            if target and target.suffix in ASSET_EXT:
                tid = "A:" + rel(target)
                asset_edges.add((aid, tid, "nests"))
                new_nodes.setdefault(tid, {"id": tid, "k": ASSET_EXT[target.suffix], "n": target.name, "f": rel(target), "l": 1})
        if asset_edges:
            new_nodes[aid] = {"id": aid, "k": ASSET_EXT[p.suffix], "n": p.name, "f": rel(p), "l": 1}
            edges |= asset_edges
    t_scan = time.time() - t2
    if args.cache:
        save_cache(args.cache, new_cache)
    key_of_guid = {g: rel(gp) for g, gp in guid_path.items() if gp.suffix in (".prefab", ".unity")}
    resolver = NestedScripts(trees, key_of_guid.get)
    for aid, akey, fid, method, mline in deferred:
        try:
            script_guid = resolver.objects(akey)[0].get(int(fid))
        except ValueError:
            script_guid = None
        late: set[tuple[str, str, str]] = set()
        inspector_call(aid, akey, script_guid, "", method, mline, late)
        if late:
            new_nodes.setdefault(aid, {"id": aid, "k": ASSET_EXT[Path(akey).suffix], "n": Path(akey).name,
                                       "f": akey, "l": 1})
            edges |= late
    detached = detached_scripts(trees, resolver, script_type, edges)

    # 3. calls by string (from the indexer): Invoke/StartCoroutine("M") -> M on the class (or a base),
    #    SendMessage("M") -> M on every MonoBehaviour, Resources.Load("a/b") -> <any>/Resources/a/b.*
    line_edges, sc_unresolved = resolve_string_calls(code.pop("stringCalls", []), by_id, members_by_type, bases,
                                                     files, rel, new_nodes, stats, broken)

    by_kind = defaultdict(int)
    for _, _, k in list(edges) + list(line_edges):
        by_kind[k] += 1
    # sorted: a build reusing cached scans (wiring-cache.json) writes the same file as a full one
    code["nodes"].extend(sorted(new_nodes.values(), key=lambda n: n["id"]))
    code["edges"].extend([[*e, 0] for e in sorted(edges)])
    code["edges"].extend([[*e, ln] for e, ln in sorted(line_edges.items())])
    code["unityDetached"] = detached
    code["unityBroken"] = sorted(broken, key=lambda b: (b["f"], b.get("line") or 0, b["k"], b.get("type") or "",
                                                        b.get("member") or "", b.get("reason") or ""))
    code["stats"]["unity"] = {
        "assetsScanned": len(assets), "assetNodes": len(new_nodes), "edges": dict(by_kind), "detached": len(detached),
        **dict(stats), "secondsMeta": round(t_meta, 1), "secondsScan": round(t_scan, 1), "assetsReused": reused,
        "unresolvedInspectorSamples": unresolved_calls, "scriptsNotInMap": sorted(scripts_not_in_map),
        "unresolvedStringCallSamples": sc_unresolved,
    }
    if args.generated:
        code["generated"] = args.generated
    Path(args.out).write_text(json.dumps(code, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    print("## unity_wiring")
    print(f"- Asset quét: {len(assets):,} (dùng lại kết quả cũ {reused:,}) · asset có nối dây: {len(new_nodes):,} · "
          f".meta: {len(guid_path):,} ({t_meta:.1f}s) · quét {t_scan:.1f}s")
    print("- Cạnh: " + ", ".join(f"{k} {v:,}" for k, v in sorted(by_kind.items())))
    print(f"- Event Inspector: nối được {stats['inspectorResolved']:,} · gọi thẳng API Unity/thư viện {stats['inspectorExternal']:,} · "
          f"TREO (class không còn) {stats['inspector-missing-type']:,} · TREO (hàm không còn) {stats['inspector-missing-method']:,} · "
          f"không rõ đích {stats['inspector-unknown-target']:,}")
    if detached:
        print(f"- Script của prefab lồng / variant bị prefab ngoài xóa (không tính là gắn ở đó): {len(detached):,}")
    print(f"- Animation Event: không thấy hàm {stats['animEventUnresolved']:,}, nhiều ứng viên {stats['animEventAmbiguous']:,}")
    if stats["scriptNotInMap"]:
        print(f"- Script gắn trong asset nhưng không có class cùng tên file (Unity báo Missing script): "
              f"{len(scripts_not_in_map):,} file, {stats['scriptNotInMap']:,} lần gắn (xem stats.unity.scriptsNotInMap)")
        for f in sorted(scripts_not_in_map)[:10]:
            print(f"  · {f}")
    print(f"- Gọi bằng chuỗi: nối được {stats['stringCallResolved']:,} (hàm {by_kind.get('string-call', 0):,} cạnh, "
          f"Resources {by_kind.get('res-load', 0):,} cạnh) · không thấy đích {stats['stringCallNoTarget']:,} · "
          f"không rõ kiểu đối tượng {stats['stringCallNoReceiver']:,} · SendMessage quá {MAX_BROADCAST} đích {stats['stringCallBroadcastCapped']:,}")
    for s in sc_unresolved[:10]:
        print(f"  · {s}")
    if stats["binaryAssetsSkipped"]:
        print(f"- Asset nhị phân (bỏ qua): {stats['binaryAssetsSkipped']:,}")
    dangling = [s for s in unresolved_calls if not s.startswith("[unknown-target]")]
    for s in dangling[:10]:
        print(f"  · {s}")
    if len(dangling) > 10:
        print(f"  · … thêm {len(dangling) - 10} (xem stats.unity.unresolvedInspectorSamples)")
    print(f"- Tổng {time.time() - t0:.1f}s → {args.out} ({Path(args.out).stat().st_size / 1048576:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
