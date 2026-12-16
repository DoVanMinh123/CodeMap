"""Unity wiring a change breaks (read-only): what the compiler never checks.

  check(store, root, ref, files, hunks, guid) -> (findings, preexisting)

A finding is {level, what, places (asset:line… where it shows), why}; the same break in several places is one
finding. Found by matching what the diff removed or renamed against:
  - wiring the map says points at nothing (table `broken`, from unity_wiring.py): Inspector events, Animation
    Events, calls by string (Invoke / SendMessage / StartCoroutine("…")), Resources.Load("…"), missing scripts —
    matched by member name AND class: a binding naming a type must name the class the member left (or a
    subclass); one naming no type counts only on an asset holding that class, and then as "có thể";
  - a deleted script whose GUID prefabs / scenes still hold (and no .meta keeps it: a move is not a deletion),
    a .meta whose GUID changed;
  - a serialized field removed or renamed without [FormerlySerializedAs] whose value is still stored in the block
    of its script (or a subclass, or the script holding a [Serializable] class) in prefabs / scenes / assets, or in
    the data of a [SerializeReference] object of its class;
  - a class removed or renamed (no [MovedFrom]) while prefabs / scenes / assets still store objects of it through
    [SerializeReference] (`type: {class: X, ns: N, asm: A}`): Unity drops that data;
  - an engine message (Awake, Update…) removed from a script Unity runs.
`preexisting`: broken wiring in files this change touched that the change did not cause (worth knowing, not
blaming). Declarations are recognised by their shape in the removed lines (regex, not a parser): fields with an
access modifier or attribute (`int a, b;` and tuple types too), properties, methods, types; a declaration written
over several lines is read as one, with the unchanged lines just above the hunk (`private GameObject` / `obj;` when
only `obj;` changed). The map must be built after the change: wiring is resolved against the code at build time.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from impact import derived_types, held_types, holders, script_guids
from map_db import TYPE_KINDS

MODIFIER_WORDS = {"public", "private", "protected", "internal", "static", "virtual", "override", "abstract",
                  "sealed", "async", "new", "unsafe", "extern", "partial", "readonly", "volatile", "const", "event"}
MODIFIERS = r"(?:(?:" + "|".join(sorted(MODIFIER_WORDS)) + r")\s+)"
ATTRS = r"(?:\[[^\]]*\]\s*)*"
# a type: a name with generic arguments (tuples inside allowed, one nesting level) or a tuple `(int, string b)`
TYPE = (r"(?:\((?:[^()]|\([^()]*\))*\)|[A-Za-z_][\w.]*(?:\s*<(?:[^<>;=]|<[^<>;=]*>)*>)?)"
        r"(?:\[[,\s]*\])*\??")
FIELD_HEAD = re.compile(rf"^\s*({ATTRS})({MODIFIERS}*)({TYPE})\s+(?=\w+\s*(?:=(?![=>])|,|;))")
DECLARATOR = re.compile(r"^\s*(\w+)\s*(?:=(?![=>]).*)?$", re.S)
PROP_DECL = re.compile(rf"^\s*({ATTRS})({MODIFIERS}*)({TYPE})\s+(\w+)\s*(?:\{{|=>)")
METHOD_DECL = re.compile(rf"^\s*{ATTRS}({MODIFIERS}*)({TYPE})\s+(\w+)\s*(?:<[^()]*>)?\s*\(")
TYPE_DECL = re.compile(r"\b(class|struct|interface|enum)\s+(\w+)")
ATTR_ONLY = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+(?://.*)?$")
SERIALIZE = re.compile(r"\b(SerializeField|SerializeReference)\b")
KEYWORDS = {"return", "new", "await", "throw", "yield", "else", "case", "using", "if", "while", "for", "foreach",
            "switch", "lock", "catch", "goto", "var", "get", "set", "add", "remove", "base", "this", "default",
            "typeof", "nameof", "sizeof", "is", "as", "out", "ref", "in", "params", "operator"}
UNITY_MESSAGES = {"Awake", "Start", "Update", "FixedUpdate", "LateUpdate", "OnEnable", "OnDisable", "OnDestroy",
                  "OnApplicationPause", "OnApplicationFocus", "OnApplicationQuit", "OnGUI", "OnValidate", "Reset",
                  "OnTriggerEnter", "OnTriggerExit", "OnTriggerStay", "OnCollisionEnter", "OnCollisionExit",
                  "OnCollisionStay", "OnTriggerEnter2D", "OnTriggerExit2D", "OnCollisionEnter2D",
                  "OnCollisionExit2D", "OnBecameVisible", "OnBecameInvisible", "OnMouseDown", "OnMouseUp"}
ASSET_GLOBS = ("*.prefab", "*.unity", "*.asset", "*.controller", "*.anim", "*.overrideController", "*.playable")
MAX_ASSETS_READ = 200


def _git(root: Path, *args: str, stdin: str | None = None) -> str:
    r = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", *args], capture_output=True,
                       input=stdin, encoding="utf-8", errors="replace", timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.stdout if r.returncode in (0, 1) else ""


def _short(type_name: str) -> str:
    return re.split(r"[.+:]", type_name or "")[-1].split("`")[0]


def _outside_quotes(s: str, pos: int) -> bool:
    return s[:pos].count('"') % 2 == 0


# ---- what the diff removed ---------------------------------------------------------------------------------------
def _owner_type(types: list, h: dict):
    """Innermost type of the new file holding a hunk (a deletion: holding both lines around it)."""
    lo, hi = (h["a"], h["a"] + 1) if h["del"] else (h["a"], h["b"])
    best = None
    for r in types:
        if r["l"] <= lo and hi <= r["le"] and (best is None or r["le"] - r["l"] < best["le"] - best["l"]):
            best = r
    return best


def _code_only(s: str) -> str:
    """The line without comments and with string / char contents emptied (quotes kept): `x = "a, b"; // c` ->
    `x = ""; `. Handles escapes, verbatim @"…" and /* … */."""
    out, i, n = [], 0, len(s)
    while i < n:
        ch = s[i]
        if s.startswith("//", i):
            break
        if s.startswith("/*", i):
            j = s.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if ch in "\"'":
            verbatim = ch == '"' and i > 0 and s[i - 1] == "@"
            j = i + 1
            while j < n:
                if not verbatim and s[j] == "\\":
                    j += 2
                    continue
                if s[j] == ch:
                    if verbatim and j + 1 < n and s[j + 1] == '"':
                        j += 2
                        continue
                    break
                j += 1
            out.append(ch + ch)
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_commas(s: str, angles: bool) -> tuple[list[str], int]:
    parts, depth, angle, cur = [], 0, 0, ""
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif angles and ch == "<":
            angle += 1
        elif angles and ch == ">" and angle:
            angle -= 1
        elif ch == "," and depth == 0 and angle == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    parts.append(cur)
    return parts, angle


def _declarators(rest: str) -> list[str] | None:
    """Names of `a = 1, b, c = F(x, y);` (what follows the type of a field declaration; comments and strings
    already removed by _code_only); None if it is not one. `<` counts as a bracket (`new Dictionary<int, int>()`)
    unless it never closes (`x = a < b, y`)."""
    rest = rest.rstrip()
    if not rest.endswith(";"):
        return None
    parts, open_angles = _split_commas(rest[:-1], True)
    if open_angles:
        parts, _ = _split_commas(rest[:-1], False)
    names = []
    for p in parts:
        m = DECLARATOR.match(p)
        if m is None or m.group(1) in KEYWORDS:
            return None
        names.append(m.group(1))
    return names


def field_head(line: str) -> tuple[str, list[str]] | None:
    """(attributes + modifiers + type without spaces, declared names) of a field line; None if it is not one. Two
    lines with the same head declare the same fields the same way (only the list of names may differ)."""
    code = _code_only(line)
    m = FIELD_HEAD.match(code)
    names = _declarators(code[m.end():]) if m and m.group(3) not in KEYWORDS | MODIFIER_WORDS else None
    return (re.sub(r"\s+", "", code[:m.end()]), names) if names else None


def parse_decls(line: str, attrs_above: str) -> list[dict]:
    """The declarations in a source line: [{name, kind (type/field/event/property/method), serialized, type, key (the
    name Unity stores the value under)}] — several for `int a, b;` —; [] for anything else (statements, calls, local
    variables)."""
    s = line.split("//")[0] if "//" in line and '"' not in line else line
    if not s.strip():
        return []
    if (m := TYPE_DECL.search(s)) and _outside_quotes(s, m.start()) and "(" not in s[:m.start()] \
            and "=" not in s[:m.start()]:
        return [{"name": m.group(2), "kind": "type", "serialized": False, "type": "", "key": m.group(2)}]
    code = _code_only(line)
    m = FIELD_HEAD.match(code)
    names = _declarators(code[m.end():]) if m and m.group(3) not in KEYWORDS | MODIFIER_WORDS else None
    if names:
        attrs, mods, typ = m.group(1) + " " + attrs_above, m.group(2), re.sub(r"\s+", "", m.group(3))
        if re.search(r"\bevent\b", mods):
            return [{"name": n, "kind": "event", "serialized": False, "type": "", "key": n} for n in names]
        if (mods or m.group(1) or attrs_above) and not re.search(r"\b(static|const)\b", mods):
            ser = bool(SERIALIZE.search(attrs)) or ("public" in mods and "readonly" not in mods
                                                    and "NonSerialized" not in attrs)
            return [{"name": n, "kind": "field", "serialized": ser, "type": typ, "key": n} for n in names]
        return []
    d = parse_decl(s, attrs_above)
    return [d] if d else []


def parse_decl(line: str, attrs_above: str) -> dict | None:
    """A property / method / type declared in a source line (see parse_decls, which also reads fields)."""
    s = line.split("//")[0] if "//" in line and '"' not in line else line
    if not s.strip():
        return None
    if (m := TYPE_DECL.search(s)) and _outside_quotes(s, m.start()) and "(" not in s[:m.start()] \
            and "=" not in s[:m.start()]:
        return {"name": m.group(2), "kind": "type", "serialized": False, "type": "", "key": m.group(2)}
    m = PROP_DECL.match(s)
    if m and m.group(3) not in KEYWORDS | MODIFIER_WORDS and m.group(4) not in KEYWORDS:
        attrs = m.group(1) + " " + attrs_above
        backing = re.search(r"field\s*:\s*Serialize(Field|Reference)", attrs) is not None
        return {"name": m.group(4), "kind": "property", "serialized": backing, "type": re.sub(r"\s+", "", m.group(3)),
                "key": f"<{m.group(4)}>k__BackingField"}
    m = METHOD_DECL.match(s)
    if m and m.group(2) not in KEYWORDS | MODIFIER_WORDS and m.group(3) not in KEYWORDS:
        return {"name": m.group(3), "kind": "method", "serialized": False, "type": "", "key": m.group(3)}
    return None


DECL_START = re.compile(rf"^\s*(?:\[[^\]]*\]\s*)*{MODIFIERS}+\S")
MAX_DECL_LINES = 12


def _depth_end(code: str) -> tuple[int, bool]:
    """(bracket depth at the end, a `=` assignment at depth 0) of a piece of code (comments / strings removed)."""
    depth, assign = 0, False
    for i, ch in enumerate(code):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "=" and depth == 0 and code[i + 1:i + 2] not in ("=", ">") and code[i - 1:i] not in "=!<>":
            assign = True
    return depth, assign


def _complete(code: str) -> bool:
    """A declaration written over several lines is whole: `…;` at depth 0, or a property / method body opening `{`
    with no field initializer before it."""
    code = code.rstrip()
    depth, assign = _depth_end(code)
    if code.endswith(";") and depth == 0:
        return True
    if code.endswith("}") and depth == 0 and not assign:
        return True                    # `public int X { get; set; }`
    return code.endswith("{") and depth == 1 and not assign


def declarations(lines: list[str]) -> list[tuple[int, list[dict]]]:
    """The declarations in consecutive source lines: [(index of the first line, parse_decls())]. Attribute lines
    above a declaration belong to it; a declaration started with modifiers or attributes that goes on over the next
    lines (`public Dictionary<int,` / `    string> map;`, `public int Count` / `{`, a field initializer over several
    lines) is read as one."""
    out, above, i = [], "", 0
    while i < len(lines):
        text = lines[i]
        s = text.strip()
        if not s or s.startswith(("//", "/*", "*")):
            i += 1
            continue
        if ATTR_ONLY.match(s):
            above += " " + s           # an attribute block over several lines belongs to the next declaration
            i += 1
            continue
        if s.startswith("#"):          # #if / #endif between an attribute and its field
            i += 1
            continue
        ds = parse_decls(text, above)
        code = _code_only(text).strip()
        if not ds and (DECL_START.match(code) or above) and not _complete(code) \
                and not code.endswith(("}", ")")) and i + 1 < len(lines):
            j, joined = i + 1, code
            while j < len(lines) and j - i < MAX_DECL_LINES:
                if parse_decls(lines[j], ""):
                    break              # a declaration of its own (a string over lines we cannot follow ended)
                joined += " " + _code_only(lines[j]).strip()
                j += 1
                if _complete(joined):
                    break
            if _complete(joined) and (whole := parse_decls(joined, above)):
                out.append((i, whole))
                above, i = "", j
                continue
        if ds:
            out.append((i, ds))
        above = ""
        i += 1
    return out


def _lead_in(store, path: str, h: dict, text_cache: dict) -> list[str]:
    """Unchanged lines of the file just above a hunk that start the statement the hunk's first line belongs to
    (`[SerializeField] private GameObject` above `obj;`): back to a line ending with `;`, `{` or `}`, at most
    MAX_DECL_LINES. The same in the old and the new file, so they complete a declaration the hunk changed in part."""
    if path not in text_cache:
        try:
            text_cache[path] = (store.root / path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            text_cache[path] = []
    lines = text_cache[path]
    end = h["a"] if h["del"] else h["a"] - 1          # lines[:end] = everything above the hunk
    out = []
    for k in range(min(end, len(lines)) - 1, max(-1, end - 1 - MAX_DECL_LINES), -1):
        code = _code_only(lines[k]).strip()
        if not code or code.endswith((";", "{", "}")) or code.startswith("#"):
            break
        out.append(lines[k])
    return out[::-1]


def hunk_declarations(store, path: str, h: dict, text_cache: dict) -> list[dict]:
    """Declarations in the removed lines of a hunk, completed by the unchanged lines above it (_lead_in); one that
    starts above the hunk counts only when its name is in a removed line."""
    lead = _lead_in(store, path, h, text_cache) if not h.get("deleted") else []
    removed = "\n".join(h["removed"])
    out = []
    for i, ds in declarations(lead + h["removed"]):
        for d in ds:
            if i >= len(lead) or re.search(r"\b" + re.escape(d["name"]) + r"\b", removed):
                out.append(d)
    return out


def removed_decls(store, path: str, hunks: list[dict], deleted: bool) -> list[dict]:
    """Declarations the diff took out of one file: parse_decl() of each removed line, plus cls (the type row of
    the new file holding the hunk, None for a deleted file) and owner (the name of the class it was declared in,
    from the removed lines when the class itself went)."""
    types = [] if deleted else store.con().execute(
        f"SELECT rid, id, k, n, c, f, fp, l, le, fl FROM nodes WHERE f=? AND le IS NOT NULL "
        f"AND k IN ({','.join('?' * len(TYPE_KINDS))})", (path, *TYPE_KINDS)).fetchall()
    out, text_cache = [], {}
    for h in hunks:
        cls = None if deleted else _owner_type(types, h)
        owner = cls["n"] if cls is not None else None
        for ds in [hunk_declarations(store, path, {**h, "deleted": True} if deleted else h, text_cache)]:
            for d in ds:
                if d["kind"] == "type":
                    owner = d["name"]
                d.update(cls=cls, owner=owner if d["kind"] != "type" else (cls["n"] if cls is not None else None),
                         file=path, hunk=h)
                out.append(d)
    return out


def _type_rows(store, name: str) -> list:
    # n = ? COLLATE NOCASE uses the index on n; the second test keeps the exact case
    return store.con().execute(f"SELECT * FROM nodes WHERE n = ? COLLATE NOCASE AND n = ? "
                               f"AND k IN ({','.join('?' * len(TYPE_KINDS))})", (name, name, *TYPE_KINDS)).fetchall()


def _bases(store, rid: int) -> list[int]:
    out, cur, seen = [], rid, set()
    while cur is not None and cur not in seen:
        seen.add(cur)
        r = store.con().execute("SELECT dst FROM edges WHERE src=? AND kind='inherits'", (cur,)).fetchone()
        cur = r[0] if r else None
        if cur is not None:
            out.append(cur)
    return out


def _declared_on(store, type_rid: int, name: str) -> bool:
    """The member exists on the type or one of its base types (a field moved up to the base is not gone)."""
    con = store.con()
    for t in [type_rid] + _bases(store, type_rid):
        tid = con.execute("SELECT id FROM nodes WHERE rid=?", (t,)).fetchone()
        if tid and con.execute("SELECT 1 FROM nodes WHERE c=? AND n=? LIMIT 1", (tid[0], name)).fetchone():
            return True
    return False


def _class_of(store, d: dict):
    """The type row the removed member belonged to: the hunk's type, else a type of that name still in the map
    (the class moved to another file)."""
    if d["cls"] is not None:
        return d["cls"]
    rows = _type_rows(store, d["owner"]) if d.get("owner") else []
    return rows[0] if len(rows) == 1 else None


def _still_declared(store, d: dict) -> bool:
    if d["kind"] == "type":
        return bool(_type_rows(store, d["name"]))
    cls = _class_of(store, d)
    if cls is None:
        return False   # its class is gone too
    return _declared_on(store, cls["rid"], d["name"])


# ---- helpers on assets -------------------------------------------------------------------------------------------
def _guids_in(root: Path, guids: list[str], globs: tuple[str, ...]) -> dict[str, list[str]]:
    """guid -> files (matching globs) that contain `guid: <guid>`; one git grep for all (tracked + untracked)."""
    out: dict[str, list[str]] = {}
    guids = sorted(set(g for g in guids if g))
    for i in range(0, len(guids), 200):
        args = [x for g in guids[i:i + 200] for x in ("-e", "guid: " + g)]
        text = _git(root, "-c", "grep.fullName=true", "-c", "grep.lineNumber=false", "-c", "grep.column=false",
                    "grep", "-o", "-z", "--untracked", "-F", *args, "--", *globs)
        for rec in text.splitlines():
            path, _, hit = rec.partition("\0")
            g = hit.strip()[6:].strip()
            if path and g and path not in out.setdefault(g, []):
                out[g].append(path)
    return out


def _old_guids(root: Path, ref: str, paths: list[str]) -> dict[str, str]:
    """path -> guid of `<path>.meta` at ref, one `git cat-file --batch` for all."""
    if not paths:
        return {}
    text = _git(root, "cat-file", "--batch", stdin="".join(f"{ref}:{p}.meta\n" for p in paths))
    out, pos = {}, 0
    for p in paths:   # per input line: "<sha> blob <size>" + content + newline, or "<name> missing"
        nl = text.find("\n", pos)
        if nl < 0:
            break
        head, pos = text[pos:nl], nl + 1
        parts = head.split()
        if len(parts) != 3 or not parts[2].isdigit():
            continue
        body, pos = text[pos:pos + int(parts[2])], pos + int(parts[2]) + 1   # .meta files are ASCII: chars = bytes
        if m := re.search(r"^guid: ([0-9a-f]{32})", body, re.M):
            out[p] = m.group(1)
    return out


def _fsa_kept(store, cls, key: str) -> bool:
    """[FormerlySerializedAs("key")] somewhere in the class's files now."""
    files = [cls["f"]] + [p for p in (cls["fp"] or "").split("\n") if p]
    rx = re.compile(r"FormerlySerializedAs\s*\(\s*\"" + re.escape(key) + r"\"")
    for f in dict.fromkeys(files):
        try:
            if rx.search((store.root / f).read_text(encoding="utf-8-sig", errors="replace")):
                return True
        except OSError:
            pass
    return False


def _assets_storing(store, held: dict[str, set[int]], key: str) -> tuple[list[str], bool]:
    """Asset files whose serialized block of the holding script still has a value named `key:` (other scripts'
    blocks in the same prefab are not looked at). -> (files, cut short)."""
    rx = re.compile(r"^\s+" + re.escape(key) + r":", re.M)
    hit, files = [], sorted(held)
    for f in files[:MAX_ASSETS_READ]:
        guids = script_guids(store, held[f])
        if not guids:
            continue
        try:
            text = (store.root / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for block in text.split("\n--- !u!"):
            if any(f"guid: {g}" in block for g in guids) and rx.search(block):
                hit.append(f)
                break
    return hit, len(files) > MAX_ASSETS_READ


def _renamed_to(store, d: dict, removed_same_type: int) -> str | None:
    """The new name when the hunk that removed one field of a type added exactly one field of that type in its
    place (a rename)."""
    h = d.get("hunk")
    if not h or h["del"] or removed_same_type != 1:
        return None
    try:
        lines = (store.root / d["file"]).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return None
    lead = _lead_in(store, d["file"], h, {d["file"]: lines})
    was = {x["name"] for x in hunk_declarations(store, d["file"], h, {d["file"]: lines})}   # `int a, b;` -> `int a;`
    new = [x for i, ds in declarations(lead + lines[h["a"] - 1:h["b"]]) for x in ds
           if (i >= len(lead) or re.search(r"\b" + re.escape(x["name"]) + r"\b", "\n".join(lines[h["a"] - 1:h["b"]])))
           and x["kind"] == d["kind"] and x["type"] == d["type"] and x["name"] != d["name"] and x["name"] not in was]
    return new[0]["name"] if len(new) == 1 else None


SREF_TYPE = re.compile(r"type: \{class: ([\w`.+]+), ns: ([\w.]*), asm: ([^}]*)\}")


def _sref_assets(root: Path, names: list[str]) -> dict[tuple[str, str], list[str]]:
    """(class, ns) -> asset files storing an object of that class through [SerializeReference] (one git grep)."""
    out: dict[tuple[str, str], list[str]] = {}
    names = sorted(set(n for n in names if n))
    # most projects store nothing by [SerializeReference]: one cheap search first, then only those files
    holding = [f for f in _git(root, "-c", "grep.fullName=true", "grep", "-l", "--untracked", "-F",
                               "type: {class:", "--", *ASSET_GLOBS).splitlines() if f]
    if not names or not holding:
        return out
    for i in range(0, len(names), 200):
        args = [x for n in names[i:i + 200] for x in ("-e", f"type: {{class: {n}, ns:")]
        text = _git(root, "-c", "grep.fullName=true", "-c", "grep.lineNumber=false", "grep", "-z", "--untracked",
                    "-F", *args, "--", *holding)
        for rec in text.splitlines():
            path, _, hit = rec.partition("\0")
            m = SREF_TYPE.search(hit)
            if path and m and path not in out.setdefault((m.group(1), m.group(2)), []):
                out[(m.group(1), m.group(2))].append(path)
    return out


def _sref_storing(store, files: list[str], cls_name: str, ns: str, key: str) -> list[str]:
    """Of these assets, those where an object of cls_name (namespace ns) stored by [SerializeReference] still has a
    value named `key:` in its data."""
    rx = re.compile(r"^\s+" + re.escape(key) + r":", re.M)
    tag = f"type: {{class: {cls_name}, ns: {ns},"
    hit = []
    for f in files[:MAX_ASSETS_READ]:
        try:
            text = (store.root / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(tag in e and rx.search(e.split("\n", 1)[-1] if "\n" in e else "") for e in _sref_entries(text)):
            hit.append(f)
    return hit


def _sref_entries(text: str) -> list[str]:
    """Each object stored by [SerializeReference] in an asset: its block from the `- rid: N` line (format 2,
    `RefIds:` list) or the `NNNNNNNN:` key (format 1) to the next one at the same indent, inside one YAML document."""
    out = []
    for doc in text.split("\n--- !u!"):
        i = doc.find("RefIds:")
        if i >= 0:
            m = re.search(r"^( *)- rid: ", doc[i:], re.M)
            if m:
                out += re.split(rf"^{m.group(1)}- rid: ", doc[i + m.start():], flags=re.M)[1:]
            continue
        j = doc.find("references:")
        if j >= 0:
            m = re.search(r"^( *)\d{8}:", doc[j:], re.M)
            if m:
                out += re.split(rf"^{m.group(1)}\d{{8}}:", doc[j + m.start():], flags=re.M)[1:]
    return out


def _ns_of(store, cls) -> str:
    """Namespace of a type row as Unity writes it (`ns:`): the container of a top-level type, "" for none."""
    c = cls["c"] or ""
    if c == "<global namespace>":
        return ""
    r = store.con().execute("SELECT k FROM nodes WHERE id=?", (c,)).fetchone()
    return "" if r is not None else c          # a nested type: Unity writes Outer/Inner; not matched here


def _moved_from(store, name: str) -> bool:
    """A [MovedFrom(…"name"…)] in the code now (Unity then maps the old class name to the new one)."""
    text = _git(store.root, "grep", "-l", "-E", r"MovedFrom\s*\(.*\b" + re.escape(name) + r"\b", "--", "*.cs")
    return bool(text.strip())


def _attaches(store, asset_file: str) -> set[str]:
    """Short names of the scripts (and their base classes) a prefab / scene holds, nested prefabs included."""
    out, memo = set(), {}
    held = set()
    for (a,) in store.con().execute("SELECT rid FROM nodes WHERE f=? AND k IN ('prefab','scene')", (asset_file,)):
        held |= held_types(store, a, memo)
    for rid in held:
        r = store.con().execute("SELECT n FROM nodes WHERE rid=?", (rid,)).fetchone()
        if r is None:
            continue
        out.add(r[0].split("`")[0])
        for b in _bases(store, rid):
            r = store.con().execute("SELECT n FROM nodes WHERE rid=?", (b,)).fetchone()
            if r:
                out.add(r[0].split("`")[0])
    return out


# ---- the check ---------------------------------------------------------------------------------------------------
def check(store, root: Path, ref: str, files: list[dict], hunks: dict[str, list[dict]],
          guid: dict[str, str]) -> tuple[list[dict], list[dict]]:
    by_path = {f["path"]: f for f in files}
    old_paths = {f["old"]: f for f in files if f.get("old")}
    changed = set(by_path) | set(old_paths)
    findings: list[dict] = []

    def add(level: str, what: str, where: str, why: str):
        for x in findings:
            if (x["level"], x["what"], x["why"]) == (level, what, why):
                if where not in x["places"]:
                    x["places"].append(where)
                return
        findings.append({"level": level, "what": what, "places": [where], "why": why})

    # 1. what the code change removed: declarations no longer declared in their class (or its bases)
    gone: list[dict] = []
    for path, hs in hunks.items():
        f = by_path.get(path) or old_paths.get(path)
        if not f or f["st"] == "?":
            continue
        for d in removed_decls(store, path, hs, deleted=f["st"] == "D"):
            if not _still_declared(store, d):
                gone.append(d)
    gone_types = {d["name"] for d in gone if d["kind"] == "type"}
    # member name -> short names of the classes it left, and of their subclasses (a binding may name either)
    gone_members: dict[str, set[str]] = {}
    for d in gone:
        if d["kind"] not in ("method", "property"):
            continue
        cls = _class_of(store, d)
        owners = {d.get("owner") or ""} - {""}
        if cls is not None:
            owners.add(cls["n"].split("`")[0])
            sub_rids = derived_types(store, cls["rid"])
            for i in range(0, len(sub_rids), 900):
                chunk = sub_rids[i:i + 900]
                for (n,) in store.con().execute(f"SELECT n FROM nodes WHERE rid IN ({','.join('?' * len(chunk))})",
                                                chunk):
                    owners.add(n.split("`")[0])
        names = [d["name"]] + ([f"set_{d['name']}", f"get_{d['name']}"] if d["kind"] == "property" else [])
        for n in names:
            gone_members.setdefault(n, set()).update(owners)

    # 2. wiring the map cannot resolve: caused by this change, or already there in a touched file
    added_lines = {p: {ln for h in hs if not h["del"] for ln in range(h["a"], h["b"] + 1)} for p, hs in hunks.items()}
    moved_away = list(old_paths) + [f["path"] for f in files if f["st"] == "D"]
    removed_res = {re.sub(r"\.[^./]+$", "", p.split("/Resources/", 1)[1]) for p in moved_away if "/Resources/" in p}
    before: dict[str, dict] = {}
    attach_cache: dict[str, set[str]] = {}
    for b in store.con().execute("SELECT * FROM broken"):
        k, member, tshort = b["k"], b["member"], _short(b["type"])
        where = f"{b['f']}:{b['line']}" if b["line"] else b["f"]
        new_line = bool(b["line"]) and b["line"] in added_lines.get(b["f"], set())
        owners = gone_members.get(member)
        if k == "inspector" and ((owners and tshort and tshort in owners) or (tshort and tshort in gone_types)):
            add("CAO", f"event Inspector gọi {tshort}.{member}", where,
                "hàm/class này bị xóa hoặc đổi tên trong thay đổi → bấm/chạy tới đây Unity không gọi gì")
            continue
        if k in ("inspector", "anim-event") and owners and not tshort:
            held = attach_cache.setdefault(b["f"], _attaches(store, b["f"]))
            if held & owners or k == "anim-event":
                label = "event Inspector" if k == "inspector" else "Animation Event"
                add("VỪA", f"{label} gọi {member} (có thể)", where,
                    f"không ghi tên class; {member} vừa bị xóa/đổi tên ở {', '.join(sorted(owners)[:3])} → kiểm trong Unity")
                continue
        if k == "string-call" and ((owners and (not tshort or tshort in owners)) or new_line):
            level, note = ("CAO", "") if tshort or new_line else ("VỪA", " (có thể: SendMessage khớp theo tên)")
            add(level, f'{b["api"] or "gọi bằng chuỗi"}("{member}"){note}', where,
                "dòng gọi mới nhưng không có hàm tên này" if new_line else "hàm tên này bị xóa/đổi tên trong thay đổi")
            continue
        if k == "res-load" and (member.strip("/") in removed_res or new_line):
            add("CAO", f'Resources.Load("{member}")', where,
                "dòng nạp mới nhưng không có file này trong Resources/" if new_line
                else "file trong Resources/ bị xóa/dời trong thay đổi")
            continue
        if k == "missing-script" and member in changed:
            add("CAO", f"script {member}", b["f"], "file script sửa/đổi tên trong thay đổi và không còn class trùng tên "
                "file → Unity báo Missing script")
            continue
        if b["f"] in changed:
            what = f"{k}: {b['type'] + '.' if b['type'] else ''}{member}"
            e = before.setdefault(what, {"what": what, "places": []})
            e["places"].append(where)

    # 3. deleted scripts still on prefabs / scenes (unless a .meta still holds the GUID: the script moved);
    #    .meta whose GUID changed
    gone_scripts = [f["path"] for f in files
                    if f["path"].endswith(".cs") and f["st"] == "D" and not (root / (f["path"] + ".meta")).exists()]
    old = _old_guids(root, ref, gone_scripts)
    kept = _guids_in(root, list(old.values()), ("*.meta",))
    users = _guids_in(root, [g for g in old.values() if g not in kept] + list(guid.values()), ASSET_GLOBS)
    for path, g in old.items():
        if g in kept:
            continue
        u = users.get(g, [])
        if u:
            add("CAO", f"xóa script {path}", ", ".join(u[:3]) + (" …" if len(u) > 3 else ""),
                f"{len(u)} prefab/scene/asset còn gắn script này → Missing script")
    for meta, g in guid.items():
        u = users.get(g, [])
        if u:
            add("CAO", f"đổi GUID {meta}", ", ".join(u[:3]) + (" …" if len(u) > 3 else ""),
                f"{len(u)} file còn trỏ GUID cũ → mất tham chiếu")

    # 4. serialized fields removed / renamed, engine messages removed
    # [SerializeReference]: objects stored by class name (+ namespace) in assets
    sref_names = {d["name"] for d in gone if d["kind"] == "type"}
    for d in gone:
        if d["kind"] in ("field", "property") and d["serialized"] and (c := _class_of(store, d)) is not None:
            sref_names.add(c["n"].split("`")[0])
            for t in derived_types(store, c["rid"]):
                r = store.con().execute("SELECT n FROM nodes WHERE rid=?", (t,)).fetchone()
                if r:
                    sref_names.add(r[0].split("`")[0])
    # classes declared in the changed files may have moved to another namespace (same name): Unity matches both
    changed_types = set()
    for path in hunks:
        for (n,) in store.con().execute(f"SELECT n FROM nodes WHERE f=? AND k IN ({','.join('?' * len(TYPE_KINDS))})",
                                        (path, *TYPE_KINDS)):
            changed_types.add(n.split("`")[0])
    gone_type_names = {d["name"] for d in gone if d["kind"] == "type"}
    sref = _sref_assets(root, sorted(sref_names | changed_types)) if sref_names | changed_types else {}
    for (cname, ns), files in sorted(sref.items()):
        if cname not in gone_type_names | changed_types:
            continue
        if any(_ns_of(store, r) == ns for r in _type_rows(store, cname)) or _moved_from(store, cname):
            continue
        add("CAO", f"class {(ns + '.') if ns else ''}{cname} trong [SerializeReference]",
            ", ".join(files[:3]) + (" …" if len(files) > 3 else ""),
            f"class bị xóa, đổi tên hoặc đổi namespace (không có [MovedFrom]) mà {len(files)} prefab/scene/asset còn "
            "lưu object của nó → Unity bỏ dữ liệu đó khi nạp")
    for d in gone:
        cls = _class_of(store, d)
        if cls is None:
            continue
        if d["kind"] in ("field", "property") and d["serialized"] and not _fsa_kept(store, cls, d["key"]):
            stored, cut = _assets_storing(store, holders(store, cls["rid"]), d["key"])
            for t in [cls["rid"]] + derived_types(store, cls["rid"]):
                row = store.con().execute("SELECT * FROM nodes WHERE rid=?", (t,)).fetchone()
                tname, ns = row["n"].split("`")[0], _ns_of(store, row)
                for f in _sref_storing(store, sref.get((tname, ns), []), tname, ns, d["key"]):
                    if f not in stored:
                        stored.append(f)
            if not stored:
                continue
            where = ", ".join(stored[:3]) + (" …" if len(stored) > 3 else "")
            n = f"{len(stored)}{'+' if cut else ''}"
            same = sum(1 for x in gone if x.get("hunk") is d.get("hunk") and x["kind"] == d["kind"]
                       and x["type"] == d["type"])
            new = _renamed_to(store, d, same)
            if new:
                add("CAO", f"field serialized {cls['n']}.{d['name']} → {new}", where,
                    f"đổi tên mà không có [FormerlySerializedAs(\"{d['key']}\")]: {n} asset đang giữ giá trị "
                    f"của {d['name']} → {new} về mặc định khi Unity nạp lại")
            else:
                add("VỪA", f"field serialized {cls['n']}.{d['name']} bị xóa", where,
                    f"{n} asset còn giá trị cũ (thừa); object/tham chiếu đó trong prefab không còn được code "
                    "điều khiển → kiểm nó có nên xóa khỏi prefab không")
        elif d["kind"] == "method" and d["name"] in UNITY_MESSAGES and \
                "unity-component" in (cls["fl"] or "").split(","):
            add("VỪA", f"{cls['n']}.{d['name']}", d["file"], "hàm Unity tự gọi bị xóa/đổi tên → Unity không gọi nữa "
                "(cố ý thì bỏ qua)")
    pre = [{"what": e["what"] + (f" ×{len(e['places'])}" if len(e["places"]) > 1 else ""), "where": e["places"][0]}
           for e in before.values()]
    return findings, pre
