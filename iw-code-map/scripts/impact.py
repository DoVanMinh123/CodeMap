"""How much depends on one declaration of the code map, and how risky a change to it is (read-only).

  dependents(store, rids, with_uses)  edges into any of rids, with the source node (one level; a later
                                      multi-level walk expands from these)
  base_chain(store, rid)              every member it overrides / implements, up to the root
  impact(store, row, deleted)         counts for one node: direct users in code, users reached through the base /
                                      interface member, Unity wiring (Inspector events, Animation Events, calls by
                                      string), prefabs/scenes holding its script, other runtime assemblies
  risk(row, imp, change)              -> (level, reasons) for a changed declaration

Levels (own rules; thresholds are plain numbers so they are easy to tune):
  CAO       ≥ HIGH_USERS users in code; or the header (name / parameters / type) or a serialize attribute
            changed while Unity depends on it by name — Inspector / Animation Event / string calls, a serialized
            field stored in prefabs/scenes, an engine message (Awake, Update…); or deleted while used elsewhere
  VỪA       ≥ MID_USERS users; Unity wiring; a serialized field stored in prefabs/scenes; other runtime
            assemblies; callers through a base / interface; code that runs every frame
  THẤP      a few users in code (the compiler checks them), only Unity / the runtime calls it, comments only
  CHƯA RÕ   nobody uses it according to the map: NOT "safe" — reflection, built strings, tests or dead code
  MỚI       a declaration this change added (no users yet is worth a look: forgot to call / wire it?)

Users in code are counted like `map_usages` / the class view: a type counts uses of any of its members from
outside the type, field reads/writes count for fields/properties/events; prefabs holding a script are counted
separately (`attached`).
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from map_db import ASSET_KINDS, DATA_KINDS, TYPE_KINDS

GUID_LINE = re.compile(r"^guid: ([0-9a-f]{32})", re.M)
UNITY_KINDS = ("inspector", "anim-event", "string-call")   # wiring the C# compiler never checks
PER_FRAME = {"Update", "LateUpdate", "FixedUpdate", "OnGUI"}
STRUCTURE = ("overrides", "implements")

HIGH_USERS = 15      # this many places using it -> CAO whatever changed
MID_USERS = 5        # -> at least VỪA

LEVELS = ("CAO", "VỪA", "THẤP", "CHƯA RÕ", "MỚI")


def flags_of(row) -> set[str]:
    return set((row["fl"] or "").split(",")) - {""}


def _asm_kind(a: str | None, f: str | None = None) -> str:
    """'editor' / 'test' / 'runtime' from the assembly name (or folder): Editor and test code ship nowhere."""
    a = (a or "").lower()
    last = a.split(".")[-1]
    if "test" in last or "/tests/" in "/" + (f or "").lower():
        return "test"
    if "editor" in a:
        return "editor"
    return "runtime"


def dependents(store, rids: list[int], with_uses: bool) -> list:
    """Edges into any of rids with the source node: rows (kind, line, dst, src, a, k, c, f, n)."""
    out = []
    con = store.con()
    for i in range(0, len(rids), 900):
        chunk = rids[i:i + 900]
        out += con.execute(
            "SELECT e.kind, e.line, e.dst, e.src, s.a, s.k, s.c, s.f, s.n FROM edges e JOIN nodes s ON s.rid=e.src "
            f"WHERE e.dst IN ({','.join('?' * len(chunk))})" + ("" if with_uses else " AND e.kind != 'uses'"),
            chunk).fetchall()
    return out


def base_chain(store, rid: int) -> list[int]:
    """Every member this one overrides or implements, following overrides of overrides up to the root."""
    seen, todo, con = set(), [rid], store.con()
    while todo:
        cur = todo.pop()
        for (d,) in con.execute("SELECT dst FROM edges WHERE src=? AND kind IN ('overrides','implements')", (cur,)):
            if d not in seen and d != rid:
                seen.add(d)
                todo.append(d)
    return sorted(seen)


def _type_of(store, rid: int) -> int:
    """The type a node belongs to (climbs out of local functions / nested members up to a type)."""
    con, cur = store.con(), rid
    for _ in range(6):
        r = con.execute("SELECT k FROM nodes WHERE rid=?", (cur,)).fetchone()
        if r is None or r["k"] in TYPE_KINDS:
            return cur
        nxt = store.owner.get(cur, cur)
        if nxt == cur:
            return cur
        cur = nxt
    return cur


def ancestors(store, type_rid: int) -> set[int]:
    """The type and everything it inherits / implements, any depth."""
    out, todo, con = {type_rid}, [type_rid], store.con()
    while todo:
        cur = todo.pop()
        for (d,) in con.execute("SELECT dst FROM edges WHERE src=? AND kind IN ('inherits','implements')", (cur,)):
            if d not in out:
                out.add(d)
                todo.append(d)
    return out


_RECV = re.compile(r"(\w+)\s*$")
_SINGLETON_RECV = re.compile(r"(?<![\w.])(\w+)\s*\.\s*(?:instance|Instance)\s*$")
_SIMPLE_RECV = re.compile(r"(?<![\w.)\]>])([A-Za-z_]\w*)\s*$")
_TYPEARG_RECV = re.compile(r"<\s*(\w+)\s*>\s*\(\s*\)\s*$|\bas\s+(\w+)\s*\)\s*$")
_KEYWORDS = {"this", "base", "new", "return", "await", "var", "out", "ref", "in", "is", "as", "null", "typeof"}


def _line(store, f: str | None, line: int | None, cache: dict) -> str | None:
    """One source line (1-based, split on \\n like the indexer), files read once per cache."""
    if not f or not line:
        return None
    if f not in cache:
        try:
            cache[f] = (store.root / f).read_text(encoding="utf-8-sig", errors="replace").split("\n")
        except OSError:
            cache[f] = []
    lines = cache[f]
    return lines[line - 1].rstrip("\r") if 0 < line <= len(lines) else None


def _uses_in(text: str, name: str) -> list[tuple[str, str]]:
    """Each use of `name` on a line: ('self', '') for `X()` / `this.X` / `base.X` / `X = …`; ('single', 'T') for
    `T.instance.X`; ('typed', 'v') for `v.X` with v a plain local / field / parameter (its declared type is looked up
    later); ('typearg', 'T') for `GetComponent<T>().X` / `(o as T).X`; ('other', '') for anything else. Uses inside a
    string literal (`SendMessage("X")`, `Invoke("X")`: the object is not known) count as 'other'."""
    out = []
    for m in re.finditer(rf"(?<![\w$@]){re.escape(name)}\b", text):
        before = text[:m.start()]
        if before.count('"') % 2 == 1:
            out.append(("other", ""))                  # inside "…": SendMessage / Invoke on some object
            continue
        before = before.rstrip()
        if not before.endswith("."):
            out.append(("self", ""))                   # X() / X = … / AddListener(X): implicit this
            continue
        recv = before[:-1].rstrip()
        if recv.endswith("?") or recv.endswith("!"):
            out.append(("other", ""))
            continue
        r, s = _RECV.search(recv), _SINGLETON_RECV.search(recv)
        if r is not None and r.group(1) in ("this", "base") and not recv[:r.start()].rstrip().endswith("."):
            out.append(("self", ""))
        elif s is not None:
            out.append(("single", s.group(1)))
        elif (t := _TYPEARG_RECV.search(recv)) is not None:
            out.append(("typearg", t.group(1) or t.group(2)))
        elif (v := _SIMPLE_RECV.search(recv)) is not None and v.group(1) not in _KEYWORDS:
            out.append(("typed", v.group(1)))
        else:
            out.append(("other", ""))                  # a.b.X(), (cast).X(), call().X(): may be this type
    return out


def held_types(store, asset: int, memo: dict | None = None, stack: frozenset = frozenset()) -> set[int]:
    """Script types a prefab / scene holds: its own (attaches) and those of the prefabs it nests, minus the scripts
    it removed from a nested copy (table `detached`, map.db 8+; older dbs: nothing removed)."""
    memo = {} if memo is None else memo
    if asset in memo:
        return memo[asset]
    con = store.con()
    out: set[int] = set()
    cut = False                                   # a nesting cycle (broken data) skipped: do not remember a part
    for d, kind in con.execute("SELECT dst, kind FROM edges WHERE src=? AND kind IN ('attaches','nests')", (asset,)):
        if kind == "attaches":
            out.add(d)
        elif d != asset and d not in stack and len(stack) < 30:
            out |= held_types(store, d, memo, stack | {asset})
        elif d != asset:
            cut = True
    if _has_table(store, "detached"):
        out -= {t for (t,) in con.execute("SELECT type FROM detached WHERE asset=?", (asset,))}
    if not cut:
        memo[asset] = out
    return out


def _has_table(store, name: str) -> bool:
    if not hasattr(store, "_tables"):
        store._tables = {r[0] for r in store.con().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return name in store._tables


class Receivers:
    """Which object a step backwards runs on, for calls into an override through its base / interface member.

    A call to the base member runs override O (declared in type C) only when the object is a C: C itself or a type
    derived from it (`allowed`). Code of a base of C (`above`, e.g. PopupBase<T>.Close calling Hide()) runs on a C
    only when its own object is one, so such a step carries the constraint further back. Read from the caller's
    source (its whole body: an edge keeps only the line of its first use):
      - on `this` / `base` / no receiver from code in type T: T in allowed -> "clear" (nothing more to check); T in
        above -> "carry"; any other T (a sibling subclass: `base.Awake()` in another Singleton<T> subclass, `Hide()`
        inside another PopupBase<T>) -> "drop";
      - on an object whose type is known — `T.instance` (the type whose static `instance` it is), a local / field /
        parameter declared `T v`, `GetComponent<T>()`, `CreatePopup<T>(…)` for code inside the generic method —
        T in allowed or above (the object may be a C) -> "clear", else "drop";
      - on any other object -> "clear" (its run-time type is unknown);
      - a use on a line where the caller also calls another member with the same name (`reward.Close()` next to
        `base.Close()`) is left out: that line belongs to the other member.
    A prefab / scene wired to a constrained member holds a C ("clear"), only other subclasses of the wired member's
    type ("drop") or none known ("clear"); Animation Events ("clear"). A constraint is (allowed, above) as two
    frozensets, or (allowed, above, k) = "the object is type argument k of this generic method" (k = "T" on maps
    before indexer 5: read by name), decided where it is called (`CreatePopup<ShopPopup>(…)`); None = unconstrained.

    Maps from indexer 5 on record the object of every use (edges.rv, from the compiler: "s" this, "b" base., the
    static type of the receiver, a type parameter, "?"), so nothing is read from the source: `var v = Make(); v.X()`,
    a field of a base class or of another partial file are typed too. Through a base / interface member, `base.X()`
    never runs an override ("drop"). Older maps fall back to reading the caller's lines (below)."""

    def __init__(self, store, cache: dict | None = None):
        self.store = store
        self.cache = {} if cache is None else cache
        self._type: dict[int, int] = {}
        self._names: dict[int, str] = {}
        self._cons: dict[int, tuple] = {}
        self._attached: dict[int, set[int]] = {}
        self._handlers: dict[tuple, object] = {}
        self._derived: dict[int, frozenset] = {}
        self._single: dict[str, list[int]] = {}
        self._declared: dict[tuple, str | None] = {}
        self._rows: dict[int, object] = {}
        self._same: dict[tuple, set[int]] = {}
        self._types: dict[str, list[int]] | None = None
        self._bases: dict[int, frozenset] = {}
        self._fields: dict[int, list] = {}
        self._rid: dict[str, int | None] = {}
        self._anc: dict[int, set[int]] = {}
        self._codes: dict[tuple, list[str]] = {}
        try:
            self.exact = int(store.meta.get("indexer", "1")) >= 5
        except ValueError:
            self.exact = False

    @property
    def con(self):
        return self.store.con()      # per thread (the server answers each request on its own thread)

    # --- nodes ---------------------------------------------------------------------------------------------------
    def _row(self, rid: int):
        if rid not in self._rows:
            self._rows[rid] = self.con.execute("SELECT * FROM nodes WHERE rid=?", (rid,)).fetchone()
        return self._rows[rid]

    def type_of(self, rid: int) -> int:
        if rid not in self._type:
            self._type[rid] = _type_of(self.store, rid)
        return self._type[rid]

    def name_of(self, rid: int) -> str:
        if rid not in self._names:
            r = self._row(rid)
            n = (r["n"] if r else "") or ""
            self._names[rid] = n.split("(")[0].split("`")[0].split(".")[-1]
        return self._names[rid]

    def _by_name(self, tname: str) -> list[int]:
        if self._types is None:
            self._types = {}
            kinds = ",".join("?" * len(TYPE_KINDS))
            for rid, n in self.con.execute(f"SELECT rid, n FROM nodes WHERE k IN ({kinds})", tuple(TYPE_KINDS)):
                self._types.setdefault((n or "").split("`")[0], []).append(rid)
        return self._types.get(tname, [])

    def _type_params(self, rid: int) -> set[str]:
        """Type parameter names of a generic method, from its declaration header (`Name<T, U>(`)."""
        r = self._row(rid)
        if not r or "``" not in r["id"]:
            return set()
        head = " ".join(_line(self.store, r["f"], n, self.cache) or "" for n in range(r["sl"] or r["l"] or 0,
                                                                                    (r["se"] or r["l"] or 0) + 1))
        m = re.search(rf"\b{re.escape(self.name_of(rid))}\s*<([^<>()]+)>\s*\(", head)
        return {p.strip().split()[-1] for p in m.group(1).split(",")} if m else set()

    def derived(self, t: int) -> frozenset:
        if t not in self._derived:
            self._derived[t] = frozenset({t, *derived_types(self.store, t)})
        return self._derived[t]

    def constraint(self, rid: int) -> tuple[frozenset, frozenset]:
        """(allowed, above) for an override `rid`: the types its object may be, and the types above its own."""
        t = self.type_of(rid)
        if t not in self._cons:
            allowed = self.derived(t)
            self._cons[t] = (allowed, frozenset(ancestors(self.store, t) - allowed))
        return self._cons[t]

    def span(self, src: int, line: int | None) -> list[int]:
        """Lines to read for a use by `src`: its whole body — an edge keeps only the line of the first use, so a
        member calling the same target twice (`CreatePopup<A>` then `CreatePopup<B>`) has the others elsewhere."""
        r = self._row(src)
        if r and r["l"] and r["le"] and 0 <= r["le"] - r["l"] <= 600:
            return list(range(r["l"], r["le"] + 1))
        return [line] if line else []

    def _other_lines(self, src: int, targets: frozenset, n: str) -> set[int]:
        """Lines where src uses another member with the same name (not one of `targets`): `reward.Close()` beside
        `base.Close()` belongs to MP_Reward.Close, not to the base Close being judged."""
        key = (src, targets)
        if key not in self._same:
            rows = self.con.execute("SELECT e.dst, e.line FROM edges e JOIN nodes d ON d.rid=e.dst "
                                    "WHERE e.src=? AND d.n=?", (src, n)).fetchall()
            mine = {ln for d, ln in rows if d in targets}
            self._same[key] = {ln for d, ln in rows if d not in targets} - mine
        return self._same[key]

    # --- object types ----------------------------------------------------------------------------------------------
    def singleton_type(self, tname: str) -> list[int]:
        """The types `T.instance` may be: the type that declares `instance`, or — for a generic base like
        Singleton<T> / PopupBase<T> — the class deriving straight from it (WinPopup : ResultPopup :
        PopupBase<ResultPopup> -> ResultPopup). [] = unknown."""
        if tname not in self._single:
            out = []
            for t in self._by_name(tname):
                prev, cur, seen = t, t, set()
                while cur is not None and cur not in seen:
                    seen.add(cur)
                    cid = self._row(cur)["id"] if self._row(cur) else ""
                    if self.con.execute("SELECT 1 FROM nodes WHERE c=? AND n IN ('instance','Instance')",
                                        (cid,)).fetchone():
                        out.append(prev if "`" in cid and cur != t else cur)
                        break
                    nxt = self.con.execute(
                        "SELECT e.dst FROM edges e JOIN nodes d ON d.rid=e.dst WHERE e.src=? AND e.kind='inherits' "
                        "AND d.k='class'", (cur,)).fetchone()
                    prev, cur = cur, (nxt[0] if nxt else None)
            self._single[tname] = out
        return self._single[tname]

    _FACTORY = re.compile(r"\b(?:GetComponent|GetComponentInChildren|GetComponentInParent|AddComponent|"
                          r"FindObjectOfType|FindFirstObjectByType|FindAnyObjectByType|CreatePopup|CreatePopupByResource|"
                          r"CreatePrefab|Instantiate)\s*<\s*(\w+)\s*>\s*\(|\bnew\s+(\w+)\s*[({]|\bas\s+(\w+)\s*[;)]")

    _NOT_TYPES = {"return", "else", "in", "out", "ref", "is", "as", "await", "new", "throw", "yield", "case",
                  "goto", "using", "params", "this", "base", "static", "readonly", "const", "public", "private",
                  "protected", "internal", "override", "virtual", "abstract", "sealed", "extern", "volatile",
                  "unsafe", "async", "partial", "event", "operator", "implicit", "explicit", "where", "select",
                  "from", "let", "on", "equals", "by", "into", "orderby", "group", "join", "if", "while", "for",
                  "foreach", "switch", "lock", "catch", "fixed", "when", "and", "or", "not"}

    def _decl(self, text: str, var: str):
        """A declaration of `var` on a line: (True, type name or None if unknown) or (False, None) when none.
        Typed: `T v =` / `T v;` / `(T v,` / `foreach (T v in` / `out T v` / `is T v` / `catch (T v)`; `var v =
        <known factory>` gives its type; `var v` otherwise, `foreach (var v`, a lambda parameter `v =>` /
        `(v, …) =>` -> unknown."""
        v = re.escape(var)
        if re.search(rf"(?<![\w.]){v}\s*=>|\(([^()]*,\s*)?{v}\s*(,[^()]*)?\)\s*=>", text):
            return True, None                                   # lambda parameter
        for m in re.finditer(rf"(?<![\w.])([A-Za-z_]\w*)(?:<[^<>()]*>)?(?:\[[,\s]*\])?\??\s+{v}\b(?!\s*[(.<])"
                             rf"\s*(=(?!=)|[;,)]|\bin\b)?(.*)", text):
            t = m.group(1)
            if t in self._NOT_TYPES:
                continue
            if t == "var":
                g = self._FACTORY.search(m.group(3)) if (m.group(2) or "").startswith("=") else None
                return True, (next((x for x in g.groups() if x), None) if g else None)
            return True, t
        return False, None

    def _field_lines(self, src: int) -> list[tuple[str, int]]:
        """(file, line) of the caller's own type outside its members' bodies: where its fields are declared
        (innermost type first, then the types enclosing it)."""
        t0 = self.type_of(src)
        if t0 in self._fields:
            return self._fields[t0]
        out, con = [], self.con
        t = t0
        seen = set()
        while t is not None and t not in seen:
            seen.add(t)
            tr = self._row(t)
            if tr is None or not tr["l"] or not tr["le"] or tr["le"] - tr["l"] > 20000:
                break
            bodies = [(m["l"], m["le"]) for m in con.execute(
                "SELECT l, le, k FROM nodes WHERE c=? AND f=? AND k NOT IN ('field', 'const', 'event') "
                "AND l IS NOT NULL AND le IS NOT NULL", (tr["id"], tr["f"]))]
            for n in range(tr["l"], tr["le"] + 1):
                if not any(a <= n <= b for a, b in bodies):
                    out.append((tr["f"], n))
            nxt = self.store.owner.get(t, t)
            t = None if nxt == t else nxt
        self._fields[t0] = out
        return out

    def declared_type(self, src: int, f: str | None, var: str) -> str | None:
        """The type of `var` used in src: a parameter / local in src's own header + body, else a field of src's own
        type (or of the types enclosing it), never another class or method of the same file. `var v =` gives the
        type only for known factories (`GetComponent<T>()`, `CreatePopup<T>(…)`, `new T(…)`, `… as T`). A
        declaration whose type cannot be read (`foreach (var v …)`, a lambda parameter) -> None, no further search;
        a field of a base class or another partial file is not seen -> None (unknown, the caller is kept)."""
        key = (src, var)
        if key not in self._declared:
            found = None
            r = self._row(src)
            body = [(f, n) for n in range(r["sl"] or r["l"] or 0, (r["le"] or 0) + 1)] if r else []
            for scope in (body, None):
                if scope is None:
                    scope = self._field_lines(src)
                hit = False
                for ff, n in scope:
                    ok, t = self._decl(_line(self.store, ff, n, self.cache) or "", var)
                    if ok:
                        found, hit = t, True
                        break
                if hit:
                    break
            self._declared[key] = found
        return self._declared[key]

    def _object(self, ts: list[int], cons: tuple) -> str:
        """Object of one of these types (or a subtype): may it be a C?"""
        if not ts or any(t in cons[0] or t in cons[1] for t in ts):
            return "clear"
        # an interface the override's type does not implement may still be implemented by a subclass of it
        # (`interface J : I`, `D : C, J`): J j may hold a D
        for t in ts:
            r = self._row(t)
            if r is not None and r["k"] == "interface" and any(t in self._ancestors(x) for x in cons[0]):
                return "clear"
        return "drop"

    def _ancestors(self, t: int) -> set[int]:
        if t not in self._anc:
            self._anc[t] = ancestors(self.store, t)
        return self._anc[t]

    # --- receivers recorded by the indexer (5+) ----------------------------------------------------------------------
    def rid_of(self, node_id: str) -> int | None:
        if node_id not in self._rid:
            r = self.con.execute("SELECT rid FROM nodes WHERE id=?", (node_id,)).fetchone()
            self._rid[node_id] = r[0] if r else None
        return self._rid[node_id]

    def codes(self, src: int, targets: frozenset, generic: bool = False) -> list[str]:
        """Receiver codes (or with generic=True the "g:" type-argument codes) of src's uses of any of targets."""
        key = (src, targets, generic)
        if key not in self._codes:
            out = []
            q = ",".join("?" * len(targets))
            for (rv,) in self.con.execute(f"SELECT rv FROM edges WHERE src=? AND dst IN ({q}) AND rv IS NOT NULL",
                                          (src, *targets)):
                out += [c for c in rv.split("|") if c.startswith("g:") == generic]
            self._codes[key] = list(dict.fromkeys(out))
        return self._codes[key]

    def _code_verdict(self, src: int, code: str, cons: tuple, virtual: bool) -> str:
        if code == "b":
            if virtual:
                return "drop"                       # base.X() runs that member itself, never an override of it
            code = "s"                              # same object as this
        if code == "s":
            t = self.type_of(src)
            return "clear" if t in cons[0] else "carry" if t in cons[1] else "drop"
        if code.startswith("tm") and code[2:].isdigit():
            return "typearg:" + code[2:]
        if code == "?" or code.startswith("tc"):
            return "clear"                          # outside the project / a type parameter of the class: unknown
        rid = self.rid_of(code)
        return self._object([rid], cons) if rid is not None else "clear"

    # --- verdicts --------------------------------------------------------------------------------------------------
    def judge(self, src: int, f: str | None, line: int | None, name: str, cons: tuple,
              targets: frozenset = frozenset(), virtual: bool = False) -> str:
        """'clear' / 'carry' / 'drop' / 'typearg[:k]' for the uses of member `name` in `src` (file f; edge line).
        targets = the member(s) the edge goes to: lines using other members of the same name are skipped.
        virtual = a call through a base / interface member (`base.X()` cannot run the override)."""
        if self.exact and targets:
            verdicts = {self._code_verdict(src, c, cons, virtual) for c in self.codes(src, targets)}
            if not verdicts:
                return "clear"                      # static / struct member, call by string…: the object is not known
            for v in ("clear",):
                if v in verdicts:
                    return v
            ta = sorted((v for v in verdicts if v.startswith("typearg")), key=lambda v: (len(v), v))
            if ta:
                return ta[0]
            return "carry" if "carry" in verdicts else "drop"
        t0 = next(iter(targets), None)
        skip = self._other_lines(src, targets, self._row(t0)["n"]) if t0 is not None and self._row(t0) else set()
        verdicts = set()
        params = None
        for n in self.span(src, line):
            if n in skip:
                continue
            text = _line(self.store, f, n, self.cache)
            if not text:
                continue
            for how, tname in _uses_in(text, name):
                if how == "other":
                    verdicts.add("clear")
                elif how == "self":
                    t = self.type_of(src)
                    verdicts.add("clear" if t in cons[0] else "carry" if t in cons[1] else "drop")
                elif how == "single":
                    verdicts.add(self._object(self.singleton_type(tname), cons))
                else:   # typed / typearg
                    if how == "typed":
                        tname = self.declared_type(src, f, tname) or ""
                    if params is None:
                        params = self._type_params(src)
                    if tname and tname in params:
                        verdicts.add("typearg")
                    else:
                        verdicts.add(self._object(self._by_name(tname), cons) if tname else "clear")
        if not verdicts:
            return "clear"                                  # not found (call split over lines…): unknown
        for v in ("clear", "typearg", "carry"):
            if v in verdicts:
                return v
        return "drop"

    def attached(self, asset: int) -> set[int]:
        """Script types a prefab / scene holds, nested prefabs included (held_types)."""
        return held_types(self.store, asset, self._attached)

    def asset_step(self, cons: tuple, asset: int, dst: int):
        """A prefab / scene wired (Inspector) to constrained member dst: fits when it holds a C; does not when it
        holds only other subclasses of dst's type; unknown (nothing of that family held) -> fits."""
        r = self._row(asset)
        if r is None or r["k"] not in ("prefab", "scene"):
            return None                                     # .anim / .controller: no scripts attached
        held = self.attached(asset)
        if held & cons[0]:
            return None
        family = self.derived(self.type_of(dst))
        return False if held & family else None

    def step(self, cons: tuple | None, src: int, f: str | None, line: int | None, kind: str, dst: int):
        """For a step backwards dst <- src while dst carries `cons`: the constraint src carries (None = clear), or
        False when that caller cannot run dst on a fitting object."""
        if cons is None:
            return None
        if kind in ("inspector", "anim-event"):
            return self.asset_step(cons, src, dst)
        if kind in ("raises", "creates"):
            return None
        if len(cons) == 3:
            return self._type_arg_step(cons, src, f, line, dst)
        return self._verdict(cons, self.judge(src, f, line, self.name_of(dst), cons, frozenset({dst})))

    @staticmethod
    def _verdict(cons: tuple, v: str):
        if v.startswith("typearg"):
            return (cons[0], cons[1], int(v[8:]) if v[8:].isdigit() else "T")
        return False if v == "drop" else cons[:2] if v == "carry" else None

    def _type_arg_step(self, cons: tuple, src: int, f: str | None, line: int | None, dst: int):
        """dst is a generic method whose type argument is the object's type: read it at each call in src
        (`Name<X>(`); one fitting / unknown call is enough."""
        if isinstance(cons[2], int):
            verdicts, keep = set(), None
            for g in self.codes(src, frozenset({dst}), generic=True):
                args = g[2:].split(",")
                code = args[cons[2]] if cons[2] < len(args) else "?"
                if code.startswith("tm") and code[2:].isdigit():
                    keep = int(code[2:])            # src's own type parameter: decided at its callers
                    verdicts.add("keep")
                elif code == "?" or code.startswith("tc"):
                    verdicts.add("clear")
                else:
                    rid = self.rid_of(code)
                    verdicts.add(self._object([rid], cons) if rid is not None else "clear")
            if not verdicts or "clear" in verdicts:
                return None
            return (cons[0], cons[1], keep) if "keep" in verdicts else False
        name, verdicts = self.name_of(dst), set()
        params = None
        for n in self.span(src, line):
            text = _line(self.store, f, n, self.cache) or ""
            for m in re.finditer(rf"(?<![\w$@]){re.escape(name)}\s*(<\s*([\w.]+))?\s*[(<]?", text):
                if not m.group(2):
                    if text[m.end() - 1:m.end()] == "(":
                        verdicts.add("clear")            # type argument inferred: unknown
                    continue
                arg = m.group(2).split(".")[-1]
                if params is None:
                    params = self._type_params(src)
                if arg in params:
                    verdicts.add("keep")                 # src's own type parameter: decided at its callers
                else:
                    verdicts.add(self._object(self._by_name(arg), cons))
        if not verdicts or "clear" in verdicts:
            return None                                   # not found (call split over lines) / fitting: unknown
        return cons if "keep" in verdicts else False

    def handler_step(self, cons: tuple, handler: int, event: int):
        """A constrained handler runs when its event is raised only if some `event += Handler` subscribes it on a
        fitting object: judged at each subscription of the event whose line names the handler (`handles` edges carry
        no line since indexer 5; older maps gave it the subscription line). The raiser's own object has nothing to do
        with it: never carries."""
        key = (handler, event, cons)
        if key not in self._handlers:
            name, verdict, found = self.name_of(handler), False, False
            has_ls = "ls" in {r[1] for r in self.con.execute("PRAGMA table_info(edges)")}
            rows = self.con.execute(
                f"SELECT DISTINCT s.src, n.f, s.line, {'s.ls' if has_ls else 'NULL'} FROM edges h JOIN edges s "
                "ON s.dst=h.dst AND s.kind='subscribes' JOIN nodes n ON n.rid=s.src "
                "WHERE h.kind='handles' AND h.src=? AND h.dst=?", (handler, event)).fetchall()
            for src, f, first, ls in rows:
                for line in sorted({first, *(int(x) for x in (ls or "").split(",") if x)} - {0, None}):
                    text = _line(self.store, f, line, self.cache) or ""
                    if not re.search(rf"(?<![\w$@]){re.escape(name)}\b", text):
                        continue                          # a subscription of another handler
                    found = True
                    if self.judge(src, f, line, name, cons[:2],
                                  frozenset({handler}) if self.exact else frozenset()) != "drop":
                        verdict = None
                        break
                if verdict is None:
                    break
            self._handlers[key] = verdict if found else None
        return self._handlers[key]

    def base_step(self, cons: tuple | None, src: int, f: str | None, line: int | None, override: int):
        """For a caller of the base / interface member of `override`: the constraint the caller carries (None),
        or False when it never runs this override. `cons` = the override's own constraint, if it carries one."""
        cons = (cons or self.constraint(override))[:2]
        targets = frozenset(base_chain(self.store, override)) if override not in self._bases else self._bases[override]
        self._bases[override] = targets
        return self._verdict(cons, self.judge(src, f, line, self.name_of(override), cons, targets, virtual=True))


_RECEIVERS: dict[int, tuple[float, Receivers]] = {}


def receivers(store) -> Receivers:
    """One Receivers per map for a short while (30 s): its caches (types, files read) serve a whole changes run, and
    a file edited after that is read again."""
    import time
    now = time.monotonic()
    hit = _RECEIVERS.get(id(store))
    if hit is None or now - hit[0] > 30 or hit[1].store is not store:
        hit = _RECEIVERS[id(store)] = (now, Receivers(store))
        for k in [k for k, (t, _) in _RECEIVERS.items() if now - t > 30]:
            _RECEIVERS.pop(k, None)
    return hit[1]


def via_base_filter(store, rid: int):
    """keep(src, f, line) for callers of the base / interface members of override `rid` (Receivers.base_step)."""
    rec = receivers(store)
    return lambda src, f, line: rec.base_step(None, src, f, line, rid) is not False


MAX_HOLDER_DEPTH = 4
MAX_DERIVED = 500


def derived_types(store, type_rid: int) -> list[int]:
    """Every type inheriting from this one, any depth (capped)."""
    out, todo, con = [], [type_rid], store.con()
    seen = {type_rid}
    while todo and len(out) < MAX_DERIVED:
        cur = todo.pop()
        for (s,) in con.execute("SELECT src FROM edges WHERE dst=? AND kind='inherits'", (cur,)):
            if s not in seen:
                seen.add(s)
                out.append(s)
                todo.append(s)
    return out


def holders(store, type_rid: int, _depth: int = 0, _seen: set | None = None) -> dict[str, set[int]]:
    """Prefab / scene / asset file -> the scripts (type rids) whose serialized block in it stores data of this type.
      - a component / ScriptableObject: the assets holding it or any subclass (base fields live in the subclass's
        block);
      - a plain [Serializable] class / struct: inline in every script with a serialized field of this type
        (`field-type` edges), followed a few levels (A has a field of type B, B one of type C…). A field whose type
        is a component / ScriptableObject is only a reference, so it is not followed.
    Maps without `field-type` edges fall back to the enclosing type (a nested class is usually its outer's data)."""
    seen = _seen if _seen is not None else set()
    if type_rid in seen or _depth > MAX_HOLDER_DEPTH:
        return {}
    seen.add(type_rid)
    con = store.con()
    row = con.execute("SELECT fl FROM nodes WHERE rid=?", (type_rid,)).fetchone()
    unity = row is not None and bool({"unity-component", "unity-so"} & set((row["fl"] or "").split(",")))
    out: dict[str, set[int]] = {}
    for t in [type_rid] + derived_types(store, type_rid):
        for (f,) in con.execute("SELECT DISTINCT s.f FROM edges e JOIN nodes s ON s.rid=e.src "
                                "WHERE e.dst=? AND e.kind='attaches'", (t,)):
            out.setdefault(f, set()).add(t)
    if unity:
        return out
    owners = []
    if "field-type" in store.edge_kinds:
        for (src, fl) in con.execute("SELECT s.rid, s.fl FROM edges e JOIN nodes s ON s.rid=e.src "
                                     "WHERE e.dst=? AND e.kind='field-type'", (type_rid,)):
            if "serialized" in (fl or "").split(","):
                owners.append(store.owner.get(src, src))
    elif not out:
        r = con.execute("SELECT p.rid, p.k FROM nodes n JOIN nodes p ON p.id=n.c WHERE n.rid=?", (type_rid,)).fetchone()
        if r is not None and r["k"] in TYPE_KINDS:
            owners.append(r["rid"])
    for o in dict.fromkeys(owners):
        for f, ts in holders(store, o, _depth + 1, seen).items():
            out.setdefault(f, set()).update(ts)
    return out


def holder_assets(store, type_rid: int) -> list[str]:
    """Files of the prefabs / scenes / assets that store data of this type (see holders)."""
    return sorted(holders(store, type_rid))


def script_guids(store, type_rids) -> set[str]:
    """GUIDs of the script files declaring these types (the file named like the class, as Unity requires)."""
    out = set()
    for r in nodes_by_rid(store, type_rids).values():
        files = [r["f"]] + [x for x in (r["fp"] or "").split("\n") if x]
        name = (r["n"] or "").split("`")[0]
        f = next((x for x in files if Path(x).stem == name), r["f"])
        try:
            m = GUID_LINE.search((store.root / (f + ".meta")).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if m:
            out.add(m.group(1))
    return out


def holder_attached(store, row) -> int:
    """For a field: how many prefabs / scenes / assets store its value (see holders)."""
    r = store.con().execute("SELECT rid, k FROM nodes WHERE id=?", (row["c"],)).fetchone() if row["c"] else None
    return len(holders(store, r["rid"])) if r is not None and r["k"] in TYPE_KINDS else 0


def _self_started(store, rid: int) -> bool:
    """A type with a member Unity calls by itself ([RuntimeInitializeOnLoadMethod], [InitializeOnLoad]…)."""
    members = store.members.get(rid, [])
    for i in range(0, len(members), 900):
        chunk = members[i:i + 900]
        for (fl,) in store.con().execute(f"SELECT fl FROM nodes WHERE rid IN ({','.join('?' * len(chunk))})", chunk):
            if "entry" in (fl or "").split(","):
                return True
    return False


def impact(store, row, deleted: bool = False) -> dict:
    """Who depends on one node. deleted=True: places in the same file go away with it and are not counted."""
    rid, k = row["rid"], row["k"]
    is_type = k in TYPE_KINDS
    targets = [rid] + (store.members.get(rid, []) if is_type else [])
    own = set(targets)
    # Same rule as map_usages: field reads/writes count for a field/property/event, not for a whole type.
    rows = [x for x in dependents(store, targets, with_uses=k in DATA_KINDS)
            if x["src"] not in own and (not is_type or store.owner.get(x["src"], x["src"]) not in own)
            and not (deleted and x["f"] == row["f"])]
    attaches = [x for x in rows if x["kind"] == "attaches"]
    rows = [x for x in rows if x["kind"] != "attaches"]
    kinds = Counter(x["kind"] for x in rows)
    # Callers of the base / interface members: they may run this override at run time. Left out: other overrides
    # of the same members (their `base.X()` runs the base, not this one), calls on `this` / `base` from types outside
    # this one's lineage (via_base_filter) and prefabs / animations (unity_wiring resolved those to the member the
    # wired component really runs: wired to the base = this override not run).
    via = set()
    if not is_type:
        bases = base_chain(store, rid)
        if bases:
            into = dependents(store, bases, with_uses=k in DATA_KINDS)
            siblings = {x["src"] for x in into if x["kind"] in STRUCTURE}
            keep = via_base_filter(store, rid)
            via = {x["src"] for x in into if x["kind"] not in STRUCTURE and x["src"] not in own | siblings
                   and x["k"] not in ASSET_KINDS and not (deleted and x["f"] == row["f"])
                   and keep(x["src"], x["f"], x["line"])}
    other_asm = sorted({x["a"] for x in rows if x["a"] and x["a"] != row["a"] and x["k"] not in ASSET_KINDS
                        and _asm_kind(x["a"], x["f"]) == "runtime"})
    if is_type:
        attached = len({x["src"] for x in attaches})
    elif k == "field":
        attached = holder_attached(store, row)
    else:
        attached = 0
    owner = store.con().execute("SELECT k FROM nodes WHERE id=?", (row["c"],)).fetchone() if row["c"] else None
    return {"users": len({x["src"] for x in rows}), "classes": len({store.owner.get(x["src"], x["src"]) for x in rows}),
            "direct": len({x["src"] for x in rows if x["dst"] == rid}),
            "kinds": kinds, "via_base": len(via), "unity": {u: kinds.get(u, 0) for u in UNITY_KINDS},
            "attached": attached, "other_asm": other_asm, "flags": flags_of(row),
            "where": _asm_kind(row["a"], row["f"]), "self_start": is_type and _self_started(store, rid),
            "in_enum": owner is not None and owner["k"] == "enum"}


def _called_by(row, imp: dict) -> str | None:
    """Who calls it when project code does not: Unity, the runtime, a base class / interface outside the map."""
    fl = imp["flags"]
    if "unity-message" in fl or "entry" in fl or imp["self_start"]:
        return "Unity tự gọi"
    if row["k"] == "ctor" and "static" in fl:
        return "runtime tự gọi (static constructor)"
    if "override" in fl or "iface" in fl:
        return "gọi qua class cha/interface (có thể từ Unity/thư viện)"
    if imp["where"] == "test":
        return "code test (Test Runner gọi)"
    return None


def risk(row, imp: dict, change: dict | None = None) -> tuple[str, list[str]]:
    """Level + short reasons (Vietnamese, as shown to the reviewer) for a changed declaration.
    change: sig (header lines changed), attr (a serialize attribute changed), new (added by the change),
    deleted (removed), comment (only comments changed), dropped (a type: lines between its members were only
    deleted — a member removed?)."""
    c = change or {}
    sig, new, deleted = c.get("sig", False), c.get("new", False), c.get("deleted", False)
    k, fl = row["k"], imp["flags"]
    unity = {u: n for u, n in imp["unity"].items() if n}
    wired = sum(unity.values())
    users, via = imp["users"], imp["via_base"]
    serialized = "serialized" in fl and k == "field"
    stored = serialized and imp["attached"] > 0        # values live in prefabs / scenes / assets
    message = "unity-message" in fl or "entry" in fl     # Unity finds it by name
    called_by = _called_by(row, imp)
    why: list[str] = []
    if sig and not new:
        why.append("đổi dòng khai báo (tên/tham số/kiểu?)")
    if c.get("attr") and not new:
        why.append("đổi attribute serialize (SerializeField/FormerlySerializedAs…)")
    if unity.get("inspector"):
        why.append(f"gắn trong event Inspector ×{unity['inspector']}")
    if unity.get("anim-event"):
        why.append(f"Animation Event ×{unity['anim-event']}")
    if unity.get("string-call"):
        why.append(f"gọi bằng chuỗi ×{unity['string-call']}")
    if serialized:
        why.append("field serialized" + (f", script gắn trong {imp['attached']} prefab/scene/asset" if stored else ""))
    elif k in TYPE_KINDS and imp["attached"]:
        why.append(f"gắn trong {imp['attached']} prefab/scene/asset")
    if imp["other_asm"]:
        why.append(f"dùng từ {len(imp['other_asm'])} assembly runtime khác")
    if via:
        why.append(f"+{via} chỗ gọi qua base/interface")
    per_frame = "unity-message" in fl and row["n"] in PER_FRAME
    if per_frame:
        why.append("chạy mỗi frame")
    elif called_by and not users:
        why.append(called_by)

    if deleted:
        if users or wired or via or imp["attached"]:
            return "CAO", ["bị xóa mà nơi khác còn dùng"] + why
        return "THẤP", ["bị xóa, không thấy nơi khác dùng"] + why
    if new:
        if not (users or wired or via or called_by or serialized or k in TYPE_KINDS
                or set(STRUCTURE) & set(imp["kinds"])):
            why.append("chưa thấy ai gọi/gắn — có quên nối không?")
        return "MỚI", why
    if c.get("comment"):
        return "THẤP", ["chỉ đổi comment"]
    by_name = sig or c.get("attr")
    if k in TYPE_KINDS and not by_name:
        # A change between members (not the header): the members changed are assessed on their own, so only
        # what refers to the type itself counts here (inherits, type-ref, new…), not every member's users.
        users = imp["direct"]
        if c.get("dropped"):
            why.insert(0, "xóa dòng giữa các thành viên (field/hàm bị xóa? prefab/Inspector có thể còn trỏ tới)")
            return ("VỪA" if imp["attached"] else "THẤP"), why
        if not users and imp["users"]:
            return "THẤP", why   # only used through its members
    if users >= HIGH_USERS or (by_name and (wired or stored or message or (k in TYPE_KINDS and imp["attached"]))):
        return "CAO", why
    if users >= MID_USERS or wired or stored or imp["other_asm"] or via or per_frame:
        return "VỪA", why
    if users or called_by or (k in TYPE_KINDS and imp["attached"]):
        return "THẤP", why
    if serialized:
        return "THẤP", why + ["giá trị có thể chỉ đặt trong Inspector"]
    if imp["in_enum"]:
        return "CHƯA RÕ", why + ["giá trị enum có thể chỉ được lưu dạng số (save/prefab): chèn giữa làm lệch số"]
    return "CHƯA RÕ", why + ["bản đồ không thấy ai dùng: có thể gọi ngầm (reflection, chuỗi ghép) hoặc là code chết"]


def users_text(imp: dict) -> str:
    """'N chỗ dùng (M class)': distinct places (members, prefabs…) using it; reads/writes count for data."""
    n, c = imp["users"], imp["classes"]
    return f"{n} chỗ dùng" + (f" ({c} class)" if 1 < c < n else "")


# ---- several levels up (map_impact) ------------------------------------------------------------------------------
LEAF_KINDS = {"overrides", "implements", "handles", "attaches", "nests", "inspector", "anim-event", "res-load",
              "field-type"}   # what depends on the node, but whose own users are not affected by the change
MAX_FRONTIER = 300            # nodes expanded per level (the rest is counted as cut)


def nodes_by_rid(store, rids) -> dict:
    out, rids = {}, list(rids)
    for i in range(0, len(rids), 900):
        chunk = rids[i:i + 900]
        for r in store.con().execute(f"SELECT * FROM nodes WHERE rid IN ({','.join('?' * len(chunk))})", chunk):
            out[r["rid"]] = r
    return out


def walk_up(store, row, depth: int = 3) -> dict:
    """What depends on a node, level by level: level 1 uses it directly, level 2 uses something of level 1…
    Each entry: {rid, kind (edge into the node it reaches), to (that node's rid), line, base (reached through
    the base / interface member)}. Leaves (prefabs, overrides, event handlers, field types) are not expanded.
    Same counting as map_usages / impact(): a type counts uses of its members from outside it. Code of a base class
    reached through `this` from an override only takes users that can run it on that override's type (Receivers)."""
    rid, is_type = row["rid"], row["k"] in TYPE_KINDS
    start = [rid] + (store.members.get(rid, []) if is_type else [])
    seen = set(start)
    known = {rid: row}
    frontier = [rid]
    levels, cut = [], 0
    rec = receivers(store)
    need: dict[int, tuple] = {}

    def put(entries: dict, src: int, entry: dict, c) -> None:
        """Record src at this level; a node known only under a constraint (an earlier level, or this one) that is
        now reached without one moves here and loses the constraint."""
        if src in seen and src not in entries:
            for lv in levels:
                lv[:] = [e for e in lv if e["rid"] != src]
            seen.discard(src)
        entries[src] = entry
        if c:
            need[src] = c
        else:
            need.pop(src, None)
    for d in range(1, max(1, depth) + 1):
        entries: dict[int, dict] = {}
        for n in frontier:
            nrow = known[n]
            targets = start if n == rid else [n]
            own = set(targets)
            data = nrow["k"] in DATA_KINDS
            for x in dependents(store, targets, with_uses=data):
                src = x["src"]
                if n == rid and is_type and store.owner.get(src, src) in own:
                    continue
                again = (src in seen or src in entries) and src in need     # known only under a constraint
                if (src in seen or src in entries) and not again:
                    continue
                c = rec.step(need.get(n), src, x["f"], x["line"], x["kind"], n)
                if c is False or (again and c):
                    continue                       # an entry already there is only replaced by an unconstrained one
                put(entries, src, {"rid": src, "kind": x["kind"], "to": n, "line": x["line"], "base": False}, c)
            if nrow["k"] not in TYPE_KINDS and nrow["k"] not in ASSET_KINDS:
                bases = base_chain(store, n)
                if bases:
                    into = dependents(store, bases, with_uses=data)
                    siblings = {x["src"] for x in into if x["kind"] in STRUCTURE}
                    for x in into:
                        src = x["src"]
                        if x["kind"] in STRUCTURE or src in siblings or x["k"] in ASSET_KINDS or src == n:
                            continue
                        again = (src in seen or src in entries) and src in need
                        if (src in seen or src in entries) and not again:
                            continue
                        c = rec.base_step(need.get(n), src, x["f"], x["line"], n)
                        if c is False or (again and c):
                            continue
                        put(entries, src, {"rid": src, "kind": x["kind"], "to": n, "line": x["line"], "base": True}, c)
        if not entries:
            break
        seen.update(entries)
        known.update(nodes_by_rid(store, entries))
        levels.append(list(entries.values()))
        nxt = [e["rid"] for e in entries.values()
               if e["kind"] not in LEAF_KINDS and known[e["rid"]]["k"] not in ASSET_KINDS]
        if len(nxt) > MAX_FRONTIER:
            cut += len(nxt) - MAX_FRONTIER
            nxt = nxt[:MAX_FRONTIER]
        frontier = nxt
        if not frontier:
            break
    return {"levels": levels, "nodes": known, "cut": cut}
