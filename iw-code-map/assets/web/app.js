"use strict";
/* Code map viewer — talks to server.py (/api/*). No build step, no network besides localhost.
   Two views: "overview" (whole project, overview.js) and "focus" (around one node, Cytoscape). */

const TYPE_KINDS = new Set(["class", "struct", "interface", "enum", "delegate"]);
const METHOD_KINDS = new Set(["method", "ctor"]);
const ASSET_KINDS = new Set(["prefab", "scene", "asset", "controller", "anim"]);
const KIND_VI = {
  class: "class", struct: "struct", interface: "interface", enum: "enum", delegate: "delegate",
  method: "hàm", ctor: "constructor", property: "property", field: "field", event: "event",
  prefab: "prefab", scene: "scene", asset: "asset", controller: "animator", anim: "animation",
};
// Edge kinds: label, what the incoming / outgoing list means, colour family.
const EDGE = {
  calls:        { vi: "Gọi hàm",          in: "Ai gọi nó",                         out: "Nó gọi",                    fam: "call" },
  creates:      { vi: "Tạo mới (new)",    in: "Ai tạo nó (new)",                   out: "Nó tạo (new)",              fam: "call" },
  references:   { vi: "Truyền hàm",       in: "Được truyền làm callback ở",        out: "Nó truyền làm callback",    fam: "call" },
  subscribes:   { vi: "Đăng ký event",    in: "Ai đăng ký",                        out: "Nó đăng ký vào",            fam: "event" },
  unsubscribes: { vi: "Hủy đăng ký",      in: "Ai hủy đăng ký",                    out: "Nó hủy đăng ký",            fam: "event" },
  handles:      { vi: "Xử lý event",      in: "Hàm xử lý event này",               out: "Nó xử lý event",            fam: "event" },
  raises:       { vi: "Phát event",       in: "Ai phát event",                     out: "Nó phát",                   fam: "event" },
  inherits:     { vi: "Kế thừa",          in: "Class con",                         out: "Kế thừa từ",                fam: "type" },
  implements:   { vi: "Implement",        in: "Ai implement",                      out: "Nó implement",              fam: "type" },
  overrides:    { vi: "Override",         in: "Bị override bởi",                   out: "Nó override",               fam: "type" },
  "type-ref":   { vi: "Nhắc tên class",   in: "Ai nhắc tới (GetComponent, typeof…)", out: "Nó nhắc tới",             fam: "type" },
  "field-type": { vi: "Kiểu của field",   in: "Field có kiểu này",                 out: "Field có kiểu",             fam: "type" },
  attaches:     { vi: "Gắn script",       in: "Prefab / scene gắn script này",     out: "Gắn script",                fam: "unity" },
  inspector:    { vi: "Inspector gọi",    in: "Event Inspector gọi tới",           out: "Gọi qua Inspector",         fam: "unity" },
  "anim-event": { vi: "Animation Event",  in: "Animation gọi tới",                 out: "Gọi qua Animation Event",   fam: "unity" },
  nests:        { vi: "Prefab lồng",      in: "Nằm trong",                         out: "Chứa prefab",               fam: "unity" },
  "string-call": { vi: "Gọi bằng chuỗi",  in: "Gọi bằng tên (Invoke, SendMessage…)", out: "Gọi bằng tên (gần đúng)",  fam: "call" },
  "res-load":   { vi: "Resources.Load",   in: "Nạp bằng Resources.Load ở",         out: "Nạp bằng Resources.Load",   fam: "unity" },
  uses:         { vi: "Đọc/ghi field",    in: "Ai đọc / ghi",                      out: "Nó đọc / ghi",              fam: "use" },
};
const FAMILIES = [
  ["call", "Gọi", "--e-call"], ["event", "Event", "--e-event"], ["type", "Kiểu", "--e-type"],
  ["unity", "Unity", "--e-unity"], ["use", "Dữ liệu", "--e-use"],
];
const FLAG_VI = {
  "unity-component": "Component Unity", "unity-so": "ScriptableObject", "unity-message": "Unity tự gọi (Awake/Update…)",
  serialized: "Hiện trong Inspector", override: "Override (class cha gọi)", iface: "Implement interface", coroutine: "Coroutine", async: "async", extension: "Extension method",
  entry: "Điểm vào (MenuItem, RuntimeInit…)", public: "public", static: "static", abstract: "abstract", const: "const",
};
const HOT_FLAGS = new Set(["unity-component", "unity-so", "unity-message", "serialized", "entry"]);

const $ = (s) => document.querySelector(s);
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const isBlock = () => document.documentElement.dataset.style === "block";
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  meta: null,
  mode: "overview",   // overview | focus
  center: null,       // focus view: node the user asked for
  dir: "both",
  depth: 1,
  folder: "",
  layout: "sides",
  edgeStyle: localStorage.getItem("cm.edgeStyle") || "neat", // neat (one line per pair, bracket-shaped) | old
  level: "auto",
  kinds: new Set(JSON.parse(localStorage.getItem("cm.kinds") || "null") || Object.keys(EDGE).filter((k) => k !== "uses")),
  graph: null,
  selected: null,     // node shown in the right panel
  tab: localStorage.getItem("cm.tab") || "info",
  inspected: null,
};
// Edge kinds added after a user saved their filter (09/12: calls by string) start switched on.
if (!localStorage.getItem("cm.kinds.v2")) {
  if (localStorage.getItem("cm.kinds")) ["string-call", "res-load"].forEach((k) => state.kinds.add(k));
  localStorage.setItem("cm.kinds.v2", "1");
}
let ov = null;

/* ---------- helpers ---------- */
function cat(k) {
  return TYPE_KINDS.has(k) ? "type" : METHOD_KINDS.has(k) ? "method" : ASSET_KINDS.has(k) ? "asset" : "data";
}
function shortType(id) {
  return (id || "").replace(/^[A-Z]:/, "").replace(/\(.*$/, "").replace(/`\d+/g, "").split(".").pop();
}
function label(n) {
  if (ASSET_KINDS.has(n.k) || TYPE_KINDS.has(n.k)) return n.n.replace(/`\d+$/, "");
  const owner = shortType(n.c);
  if (n.k === "ctor") return `new ${owner}()`;
  return owner ? `${owner}.${n.n}` : n.n;
}
const fullName = (n) => n.id.replace(/^[A-Z]:/, "");
const fileLine = (n, line) => `${n.f}:${line || n.l}`;
const fileName = (f) => f.split("/").pop();
// file path for display: folder (muted, may be cut at the start) + file name and line (always whole)
const pathHtml = (f, line) => {
  const i = f.lastIndexOf("/");
  return `<span class="pf-dir">${esc(i >= 0 ? f.slice(0, i + 1) : "").replaceAll("/", "/<wbr>")}</span><span class="pf-name">${esc(f.slice(i + 1))}${line ? `<span class="pf-line">:${line}</span>` : ""}</span>`;
};
function vscodeUrl(f, line) {
  const root = (state.meta?.root || "").replace(/\\/g, "/").replace(/\/$/, "");
  const path = (root + "/" + f).split("/").map(encodeURIComponent).join("/").replace(/^([A-Za-z])%3A/, "$1:");
  return `vscode://file/${path.replace(/^\//, "")}:${line || 1}`;
}
async function api(path, params = {}) {
  const qs = new URLSearchParams(params).toString();
  const r = await fetch(`/api/${path}${qs ? "?" + qs : ""}`);
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}
const setStatus = (html) => { $("#status").innerHTML = html; };

/* ---------- URL state ---------- */
// focus view:  #id=<node>&dir=&depth=&folder=&level=      overview: #sel=<node> (or empty)
function writeHash(push) {
  const p = new URLSearchParams();
  if (state.mode === "focus" && state.center) {
    p.set("id", state.center);
    if (state.dir !== "both") p.set("dir", state.dir);
    if (state.depth !== 1) p.set("depth", String(state.depth));
    if (state.folder) p.set("folder", state.folder);
    if (state.level !== "auto") p.set("level", state.level);
  } else if (state.mode === "overview" && state.selected) {
    p.set("sel", state.selected);
  }
  const h = "#" + p.toString();
  if (h === location.hash || (h === "#" && !location.hash)) return;
  if (push) history.pushState(null, "", h); else history.replaceState(null, "", h);
}
async function applyHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  state.dir = ["in", "out", "both"].includes(p.get("dir")) ? p.get("dir") : "both";
  state.depth = p.get("depth") === "2" ? 2 : 1;
  state.folder = p.get("folder") || "";
  state.level = ["detail", "class"].includes(p.get("level")) ? p.get("level") : "auto";
  syncControls();
  if (p.get("id")) {
    await setMode("focus", false);
    loadCenter(p.get("id"), false);
  } else {
    await setMode("overview", false);
    const sel = p.get("sel");
    if (sel && ov.selectById(sel)) selectNode({ id: sel });
    else if (!sel) { ov.clearSelection(); clearPanel(); }
  }
}

/* ---------- modes ---------- */
async function setMode(mode, push = true) {
  if (state.mode !== mode) $(".side").scrollTop = 0; // the two modes have different sidebars
  state.mode = mode;
  document.querySelectorAll("#modeSeg button").forEach((b) => b.classList.toggle("on", b.dataset.v === mode));
  $("#sideOverview").hidden = mode !== "overview";
  guideMode();
  $("#sideFocus").hidden = mode !== "focus";
  $("#sigma").hidden = mode !== "overview";
  $("#cy").hidden = mode !== "focus";
  if (mode === "focus") cyOn(); else cyOff();   // hidden, Cytoscape still drew 60 times a second
  $("#hover").hidden = true;
  $("#notice").hidden = true;
  if (mode === "overview") {
    if (!ov.ready()) {
      $("#loading").hidden = false;
      $("#loading").textContent = "Đang tải toàn cảnh…";
      try { await ov.init(); } catch (e) { $("#notice").hidden = false; $("#notice").textContent = /frame buffer|webgl|blendFunc/i.test(e.message)
        ? "Máy này không bật được WebGL (phần vẽ bằng card đồ họa) nên không vẽ được Toàn cảnh. Quanh một nút vẫn dùng được."
        : "Lỗi tải toàn cảnh: " + e.message; }
      if ($("#loading").textContent === "Đang tải toàn cảnh…") $("#loading").hidden = true;
    } else ov.show();
  } else {
    cy.resize();
    if (state.graph && state.renderedLook !== document.documentElement.dataset.style) render(state.graph);
    focusStatus();
    if (!state.center) {
      $("#notice").hidden = false;
      $("#notice").textContent = "Tìm một class, hàm hay prefab ở ô trên cùng, hoặc bấm đúp một chấm ở Toàn cảnh.";
    }
  }
  if (push !== null) writeHash(push);
}
document.querySelectorAll("#modeSeg button").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.v === state.mode) return;
  if (b.dataset.v === "overview") {
    setMode("overview", true).then(() => {
      // keep looking at the same thing: select the class of the focused node when it is on the overview
      const id = state.graph?.center || state.center;
      if (id && ov.selectById(id)) { selectNode({ id }); writeHash(false); }
    });
  } else {
    setMode("focus", true);
    if (state.selected) loadCenter(state.selected, false);
  }
}));

/* ---------- focus graph (Cytoscape) ---------- */
const cy = cytoscape({ container: $("#cy"), minZoom: 0.15, maxZoom: 2.5, boxSelectionEnabled: false, style: [] });
window.__cmFocus = cy; // fx.js keeps its map effects off the graph
// the focus graph is attached only while it is shown (setMode): detached, its 60 fps drawing loop stops
// (own flag: cy.container() still returns the old element after unmount)
let cyMounted = true;
function cyOn() { if (!cyMounted) { cy.mount($("#cy")); cyMounted = true; } }
function cyOff() { if (cyMounted) { cy.unmount(); cyMounted = false; } }

function graphStyle() {
  const fam = { call: css("--e-call"), event: css("--e-event"), type: css("--e-type"), unity: css("--e-unity"), use: css("--e-use") };
  const col = { type: css("--type"), method: css("--method"), data: css("--data"), asset: css("--asset") };
  const ink = css("--ink"), card = css("--card"), bg = css("--bg");
  if (isBlock()) return blockGraphStyle(fam, col, ink, card);
  return [
    { selector: "node", style: {
      shape: "round-rectangle", label: "data(label)", "font-size": 12, "font-family": "Segoe UI, system-ui, sans-serif",
      "text-valign": "center", "text-halign": "center", color: ink,
      width: "data(w)", height: 30, "background-color": card, "border-width": 1.4, "border-color": (e) => col[e.data("cat")],
      "underlay-color": (e) => col[e.data("cat")], "underlay-opacity": 0.12, "underlay-padding": 3, "underlay-shape": "round-rectangle",
      "text-max-width": 260, "text-wrap": "ellipsis",
    }},
    { selector: "node[cat='asset']", style: { shape: "cut-rectangle", "underlay-shape": "round-rectangle" } },
    { selector: "node[cat='type']", style: { "font-weight": 600 } },
    { selector: "node[level=2]", style: { opacity: 0.85, "font-size": 11, height: 26 } },
    { selector: "node.center", style: {
      "background-color": (e) => col[e.data("cat")], color: bg, "border-width": 0, "font-size": 13.5, "font-weight": 700, height: 38,
      "underlay-opacity": 0.3, "underlay-padding": 7,
    }},
    { selector: "node.selected", style: { "border-width": 2.5, "underlay-opacity": 0.35, "underlay-padding": 6 } },
    { selector: "node.dim", style: { opacity: 0.22 } },
    { selector: "edge", style: {
      width: "data(w)", "curve-style": "bezier", "target-arrow-shape": "triangle", "arrow-scale": 0.9,
      "line-color": (e) => fam[e.data("fam")], "target-arrow-color": (e) => fam[e.data("fam")], opacity: 0.7,
    }},
    { selector: "edge[fam='use']", style: { "line-style": "dashed" } },
    { selector: "edge[k='unsubscribes']", style: { "line-style": "dashed" } },
    { selector: "edge[k='string-call'], edge[k='res-load']", style: { "line-style": "dotted" } }, // matched by name: approximate
    { selector: "edge.hl", style: { width: (e) => e.data("w") + 1.2, opacity: 1, label: "data(vi)", "font-size": 11, color: ink,
      "text-background-color": card, "text-background-opacity": 0.95, "text-background-padding": 3, "text-rotation": "autorotate" } },
    { selector: "edge.dim", style: { opacity: 0.06 } },
    // "Gọn" look: one thin line per pair, no rotated label (the hover card lists the kinds instead).
    { selector: "edge.neat", style: { width: 2, "arrow-scale": 1.15, opacity: 0.8 } },
    // Bracket shape: lines leave/enter the SIDE of a box, run horizontally and share one vertical trunk.
    { selector: "edge.taxi", style: {
      "curve-style": "round-taxi", "taxi-direction": "horizontal", "taxi-turn": "50%", "taxi-radius": 10,
      "source-endpoint": "data(se)", "target-endpoint": "data(te)",
    }},
    { selector: "edge.neat.hl", style: { width: 3.2, opacity: 1, label: "" } },
    { selector: "edge.neat.dim", style: { opacity: 0.07 } },
  ];
}
// Block look: every node is a round bead (ink ring, colour of its kind), its name beside it on the outer side
// (left column: to the left, right column: to the right; the centre: a paper tag under it). Lines are soft curves
// that leave / reach the side of each circle ("curvy" edges, neatEdges) and stop at its ring.
function blockGraphStyle(fam, col, ink, card) {
  const ring = css("--edge"), head = "Segoe UI, system-ui, sans-serif";
  return [
    { selector: "node", style: {
      shape: "ellipse", width: 22, height: 22, "background-color": (e) => col[e.data("cat")],
      "border-width": 2.5, "border-color": ring,
      label: "data(label)", "font-size": 12, "font-family": "Segoe UI, system-ui, sans-serif", color: ink,
      "text-valign": "center", "text-halign": (e) => (e.data("side") < 0 ? "left" : "right"),
      "text-margin-x": (e) => (e.data("side") < 0 ? -8 : 8), "text-max-width": 240, "text-wrap": "ellipsis",
      "text-background-color": card, "text-background-opacity": 0.85, "text-background-padding": 2, "text-background-shape": "roundrectangle",
    }},
    { selector: "node[cat='type']", style: { "font-weight": 600 } },
    { selector: "node[level=2]", style: { width: 17, height: 17, "font-size": 11, opacity: 0.9 } },
    { selector: "node.center", style: {
      width: 40, height: 40, "border-width": 3.5, "text-valign": "bottom", "text-halign": "center", "text-margin-x": 0, "text-margin-y": 8,
      "font-family": head, "font-size": 13.5, "font-weight": 800, "text-background-opacity": 1, "text-background-padding": 4,
      "text-background-shape": "rectangle", "text-border-width": 2, "text-border-color": ring, "text-border-opacity": 1,
    }},
    { selector: "node.selected", style: { "border-color": css("--accent"), "border-width": 3.5,
      "underlay-color": (e) => col[e.data("cat")], "underlay-opacity": 0.28, "underlay-padding": 6, "underlay-shape": "ellipse" } },
    { selector: "node.dim", style: { opacity: 0.18 } },
    { selector: "edge", style: {
      width: 2, "curve-style": "bezier", "target-arrow-shape": "triangle", "arrow-scale": 1,
      "line-color": (e) => fam[e.data("fam")], "target-arrow-color": (e) => fam[e.data("fam")], opacity: 0.85,
      "source-distance-from-node": 2, "target-distance-from-node": 2,
    }},
    { selector: "edge[fam='use']", style: { "line-style": "dashed" } },
    { selector: "edge[k='unsubscribes']", style: { "line-style": "dashed" } },
    { selector: "edge[k='string-call'], edge[k='res-load']", style: { "line-style": "dotted" } },
    { selector: "edge.curvy", style: { "curve-style": "unbundled-bezier", "control-point-distances": (e) => e.data("cpd"), "control-point-weights": [0.45, 0.55] } },
    { selector: "edge.hl", style: { width: 3.2, opacity: 1 } },
    { selector: "edge.dim", style: { opacity: 0.07 } },
    { selector: "edge.neat", style: { "arrow-scale": 1.15 } },
  ];
}
const textWidth = (s, bold) => Math.min(270, Math.max(60, s.length * (bold ? 7.4 : 6.8) + 26));

function sidesLayout(g) {
  // Centre in the middle; who uses it on the left, what it uses on the right; level 2 further out.
  const pos = {};
  const centre = g.nodes.find((n) => n.level === 0);
  pos[centre.id] = { x: 0, y: 0 };
  const kindOf = {};
  for (const e of g.edges) {
    if (e.d === centre.id) kindOf[e.s] ??= e.k;
    if (e.s === centre.id) kindOf[e.d] ??= e.k;
  }
  const order = Object.keys(EDGE);
  // "Dây gọn": boxes of a column line up on the edge facing the centre (and columns are wider apart), so
  // bracket lines start/end at the same x and share one trunk. "Dây cũ": boxes centred as before.
  const neat = state.edgeStyle === "neat";
  const PER_COL = 16, ROW = 44, COL = neat ? 300 : 250, GAP = neat ? 205 : 330;
  for (const side of [-1, 1]) {
    let x0 = GAP;
    for (const level of [1, 2]) {
      const ns = g.nodes.filter((n) => n.side === side && n.level === level);
      if (!ns.length) continue;
      ns.sort((a, b) => (order.indexOf(kindOf[a.id]) - order.indexOf(kindOf[b.id])) || label(a).localeCompare(label(b)));
      const cols = Math.ceil(ns.length / PER_COL);
      ns.forEach((n, i) => {
        const c = Math.floor(i / PER_COL);
        const inCol = Math.min(PER_COL, ns.length - c * PER_COL);
        const half = neat && !isBlock() ? textWidth(label(n), TYPE_KINDS.has(n.k)) / 2 : 0; // block look: circles, names outside
        // Every other column sits half a row lower, so horizontal lines from an outer column pass between
        // the boxes of the inner column instead of straight through them.
        pos[n.id] = { x: side * (x0 + c * COL + half), y: (i - c * PER_COL - (inCol - 1) / 2) * ROW + (c % 2) * ROW / 2,
                      col: side * (level * 100 + c) };
      });
      x0 += cols * COL + 60;
    }
  }
  return { name: "preset", positions: (n) => pos[n.id()] || { x: 0, y: 0 }, fit: true, padding: 50, animate: false };
}

// "Gọn" edges: one line per (from, to) pair, coloured by its most frequent kind; in the two-sides layout the
// line is bracket-shaped and attaches to the side of each box (not its centre), unless it crosses the centre.
function neatEdges(g, layout) {
  const order = Object.keys(EDGE);
  const pairs = new Map();
  for (const e of g.edges) {
    const key = e.s + "\u0001" + e.d;
    let p = pairs.get(key);
    if (!p) pairs.set(key, (p = { s: e.s, d: e.d, kinds: [], line: e.line }));
    p.kinds.push({ k: e.k, n: e.n || 1 });
  }
  const pos = layout.name === "preset" ? (id) => layout.positions({ id: () => id }) : null;
  const centre = g.nodes.find((n) => n.level === 0)?.id;
  return [...pairs.values()].map((p, i) => {
    p.kinds.sort((a, b) => b.n - a.n || order.indexOf(a.k) - order.indexOf(b.k));
    const top = EDGE[p.kinds[0].k] || { fam: "use" };
    const vi = p.kinds.map(({ k, n }) => `${EDGE[k]?.vi || k}${n > 1 ? ` ×${n}` : ""}`).join(" · ");
    const data = { id: "e" + i, source: p.s, target: p.d, k: p.kinds[0].k, fam: top.fam, line: p.line, vi, w: 2 };
    let classes = "neat";
    if (pos) {
      const a = pos(p.s), b = pos(p.d);
      const touchesCentre = p.s === centre || p.d === centre;
      const sameSide = Math.sign(a.x) === Math.sign(b.x);
      const sameColumn = a.col !== undefined && a.col === b.col; // e.g. two tests that use each other: keep a curve
      if (!sameColumn && (touchesCentre || sameSide) && isBlock()) {
        // S-curve: control points level with each end, half way across (horizontal at both circles)
        const dx = b.x - a.x, dy = b.y - a.y, L = Math.hypot(dx, dy) || 1;
        if (Math.abs(dy) > 2 && Math.abs(dx) > 20) {
          const d = 0.45 * dx * dy / L;
          data.cpd = [d, -d];
          classes += " curvy";
        }
      } else if (!sameColumn && (touchesCentre || sameSide)) {
        const lr = a.x < b.x;
        data.se = lr ? "50% 0" : "-50% 0";
        data.te = lr ? "-50% 0" : "50% 0";
        classes += " taxi";
      }
    }
    return { group: "edges", data, classes };
  });
}

function render(g) {
  if (state.mode !== "focus") { state.graph = g; state.renderedLook = null; return; }   // drawn when the focus view opens
  cyOn();
  state.graph = g;
  state.renderedLook = document.documentElement.dataset.style;
  cy.elements().remove();
  cy.style(graphStyle());
  const els = [];
  for (const n of g.nodes) {
    const lb = label(n);
    els.push({ group: "nodes", data: { id: n.id, label: lb, cat: cat(n.k), level: n.level, side: n.side || 0, w: textWidth(lb, TYPE_KINDS.has(n.k) || n.level === 0), raw: n },
               classes: n.level === 0 ? "center" : "" });
  }
  const layout = state.layout === "free"
    ? { name: "cose", animate: false, fit: true, padding: 50, nodeRepulsion: () => 9000, idealEdgeLength: () => 110, randomize: true }
    : sidesLayout(g);
  if (state.edgeStyle === "neat") els.push(...neatEdges(g, layout));
  else g.edges.forEach((e, i) => {
    const m = EDGE[e.k] || { vi: e.k, fam: "use" };
    const n = e.n || 1;
    els.push({ group: "edges", data: { id: "e" + i, source: e.s, target: e.d, k: e.k, fam: m.fam, line: e.line,
      vi: n > 1 ? `${m.vi} ×${n}` : m.vi, w: Math.min(6, 1.6 + Math.log2(n)) } });
  });
  cy.add(els);
  cy.layout(layout).run();
  // Keep labels readable: never zoom in past 1.3 nor out below MIN (pan / "fit" button to see the rest).
  // At least 0.85: 12 px labels stay ≥ 10 px on screen.
  const minZ = 0.85;
  if (cy.zoom() > 1.3 || cy.zoom() < minZ) { cy.zoom(Math.min(1.3, Math.max(minZ, cy.zoom()))); cy.center(cy.$("node.center")); }
  const notes = (g.truncated || []).map((t) => `${t.dir === "in" ? (EDGE[t.kind]?.in || t.kind) : (EDGE[t.kind]?.out || t.kind)}: hiện <b>${t.shown}/${t.total}</b>`);
  if (g.capped) notes.push("đã chạm giới hạn 160 nút");
  const nb = $("#notice");
  if (g.nodes.length === 1) {
    nb.hidden = false;
    nb.textContent = state.kinds.size ? "Không có dây nào với bộ lọc hiện tại. Thử bật thêm loại dây, đổi hướng hoặc bỏ lọc thư mục." : "Đang tắt hết các loại dây.";
  } else if (notes.length) { nb.innerHTML = notes.join(" · ") + " — danh sách đủ ở khung bên phải."; nb.hidden = false; } else nb.hidden = true;
  focusStatus();
}
function focusStatus() {
  if (state.mode !== "focus") return;
  const g = state.graph;
  if (!g) { setStatus(""); return; }
  const c = g.nodes.find((n) => n.level === 0);
  const lv = { auto: "tự động", detail: "chi tiết", class: "theo class" }[state.level];
  setStatus(`<span>quanh <b>${esc(c ? label(c) : "")}</b></span><span><b>${g.nodes.length - 1}</b> nút nối</span><span><b>${cy.edges().length || g.edges.length}</b> dây</span>`
    + `<span>mức ${lv} · độ sâu ${state.depth}</span><span class="muted">trái: ai dùng nó · phải: nó dùng gì</span>`);
}

cy.on("tap", "node", (ev) => {
  selectNode(ev.target.data("raw"));
  const r = $("#cy").getBoundingClientRect(), p = ev.target.renderedPosition(), n = ev.target;
  window.cmFx?.pop(r.left + p.x, r.top + p.y, n.renderedOuterWidth() / 2, n.style("background-color"));
});
cy.on("dbltap", "node", (ev) => { const id = ev.target.id(); if (id !== state.center && id !== state.graph?.center) loadCenter(id, true); });
cy.on("tap", (ev) => { if (ev.target === cy && state.graph) selectNode(state.graph.nodes.find((n) => n.level === 0)); });
cy.on("mouseover", "node", (ev) => {
  const n = ev.target;
  cy.elements().addClass("dim");
  n.closedNeighborhood().removeClass("dim");
  n.connectedEdges().addClass("hl");
  const raw = n.data("raw");
  const h = $("#hover");
  // What links this box to the others (centre first), e.g. "→ ScoreManager · Gọi hàm ×12 · Tạo mới ×2".
  let links = "";
  if (!n.hasClass("center")) {
    const es = n.connectedEdges().sort((a, b) => (b.connectedNodes(".center").length - a.connectedNodes(".center").length));
    links = `<div class="lks">` + es.slice(0, 5).map((e) => {
      const out = e.source().same(n), other = out ? e.target() : e.source();
      return `<div class="lk"><b>${out ? "→" : "←"}</b> ${esc(other.data("label"))} <span class="muted">· ${esc(e.data("vi"))}</span></div>`;
    }).join("") + (es.length > 5 ? `<div class="muted">… và ${es.length - 5} dây khác</div>` : "") + `</div>`;
  }
  h.innerHTML = `<div><span class="badge ${cat(raw.k)}">${esc(KIND_VI[raw.k] || raw.k)}</span> ${esc(fullName(raw))}</div><div class="f">${esc(fileLine(raw))}</div>${links}`;
  h.hidden = false;
  placeHover(h, n);
});
// Put the card on the outer side of the box (left boxes: grows to the left; right boxes: to the right) so it
// never covers the centre box; above the box if there is no room below.
function placeHover(h, n) {
  const box = $("#cy"), W = box.clientWidth, H = box.clientHeight;
  const p = n.renderedPosition(), nw = n.renderedOuterWidth(), nh = n.renderedOuterHeight();
  const c = cy.$("node.center");
  const cx = c.length ? c.renderedPosition().x : W / 2;
  const left = !n.hasClass("center") && p.x < cx;
  // Narrow the card (text wraps) when there is not enough room on the outer side.
  const room = n.hasClass("center") ? W - 12 : left ? p.x + nw / 2 - 6 : W - (p.x - nw / 2) - 6;
  h.style.maxWidth = Math.max(220, Math.min(420, room)) + "px";
  const tw = h.offsetWidth, th = h.offsetHeight;
  let x = n.hasClass("center") ? p.x - tw / 2 : left ? p.x + nw / 2 - tw : p.x - nw / 2;
  x = Math.max(6, Math.min(W - tw - 6, x));
  let y = p.y + nh / 2 + 8;
  if (y + th > H - 6) y = Math.max(6, p.y - nh / 2 - 8 - th);
  h.style.left = x + "px";
  h.style.top = y + "px";
}
cy.on("mouseout", "node", () => { cy.elements().removeClass("dim hl"); $("#hover").hidden = true; });
cy.on("viewport", () => { $("#hover").hidden = true; });

let graphSeq = 0;
async function loadGraph() {
  if (!state.center) return;
  $("#loading").hidden = false;
  $("#loading").textContent = "Đang vẽ…";
  const seq = ++graphSeq;  // a slower, older answer must not replace a newer one
  try {
    const g = await api("graph", { id: state.center, depth: state.depth, dir: state.dir, kinds: [...state.kinds].join(","), folder: state.folder, level: state.level });
    if (seq !== graphSeq) return;
    render(g);
    // The class view centres the method's class: keep the user's node in the URL, show the drawn centre.
    if (!state.selected || !g.nodes.some((n) => n.id === state.selected)) selectNode(g.nodes.find((n) => n.level === 0));
  } catch (e) {
    if (seq !== graphSeq) return;
    cy.elements().remove();
    state.graph = null;
    $("#notice").hidden = false;
    $("#notice").textContent = e.message === "không thấy nút"
      ? "Không thấy nút này trong bản đồ (bản đồ dựng lại nên id đổi?). Tìm lại bằng ô tìm kiếm."
      : "Lỗi: " + e.message;
    clearPanel("Không có gì để hiện.");
  } finally {
    if (seq === graphSeq) $("#loading").hidden = true;
  }
}

async function loadCenter(id, push) {
  if (state.mode !== "focus") await setMode("focus", null);
  state.center = id;
  state.selected = null;
  $("#notice").hidden = true;
  writeHash(push);
  await loadGraph();
}

/* ---------- right panel: details ---------- */
function clearPanel(text = "Bấm một nút để xem chi tiết.") {
  state.selected = null;
  document.dispatchEvent(new Event("cm:select"));
  $("#panel").innerHTML = `<div class="panel-empty">${esc(text)}</div>`;
  $("#inspector").innerHTML = `<div class="panel-empty">Chọn một nút để xem code và các chỗ dùng nó.</div>`;
  $("#codeCount").textContent = "";
  state.inspected = null;
}

async function selectNode(n) {
  if (!n) return;
  state.selected = n.id;
  document.dispatchEvent(new Event("cm:select")); // chat tab shows which node a question is about
  if (state.mode === "focus") {
    cy.nodes().removeClass("selected");
    cy.getElementById(n.id).addClass("selected");
  } else writeHash(false);
  const panel = $("#panel");
  panel.innerHTML = `<div class="muted">Đang tải…</div>`;
  state.inspected = null;
  $("#codeCount").textContent = "";
  if (state.tab === "code") loadInspector(n.id);
  let d;
  try { d = await api("node", { id: n.id }); } catch (e) { panel.innerHTML = `<div class="muted">Lỗi: ${esc(e.message)}</div>`; return; }
  if (state.selected !== n.id) return;
  panel.innerHTML = panelHtml(d);
  bindPanel(panel);
  bindLazy(panel, n.id);
}

function rowHtml(item, dir, ownerId) {
  // incoming: the usage line lies in the neighbour's file; outgoing: in the selected node's file.
  const srcId = dir === "in" ? item.id : ownerId;
  const loc = item.line
    ? (dir === "in" ? `${fileName(item.f)}:${item.line}` : `dòng ${item.line}`)
    : `${fileName(item.f)}:${item.l}`;
  const codeId = item.line ? srcId : item.id;
  return `<div class="row"><span class="nm" data-go="${esc(item.id)}" title="${esc(fullName(item))}\n${esc(item.f)}">${esc(label(item))}</span>`
       + `<span class="loc" data-code="${esc(codeId)}" data-line="${item.line || item.l}" title="Xem code">${esc(loc)}</span></div>`;
}

let ownerHasClassList = false;
function groupsHtml(groups, dir, ownerId) {
  const kinds = Object.keys(groups).sort((a, b) => Object.keys(EDGE).indexOf(a) - Object.keys(EDGE).indexOf(b));
  if (!kinds.length) return ownerHasClassList ? "" : `<div class="muted">Không có.</div>`;
  return kinds.map((k) => {
    const g = groups[k];
    const m = EDGE[k] || { in: k, out: k, fam: "use" };
    const color = `var(${FAMILIES.find((f) => f[0] === m.fam)?.[2] || "--e-use"})`;   // follows light / dark
    const open = k !== "uses" && g.total <= 40 && !ownerHasClassList ? " open" : "";
    const rows = g.items.map((it) => rowHtml(it, dir, ownerId)).join("");
    const more = g.total > g.items.length ? `<div class="more">… còn ${g.total - g.items.length} nữa</div>` : "";
    return `<details class="grp"${open}><summary><i class="dot" style="background:${color}"></i>${esc(dir === "in" ? m.in : m.out)}<span class="cnt">${g.total}</span></summary>${rows}${more}</details>`;
  }).join("");
}

function classListHtml(list, dir) {
  if (!list || !list.total) return "";
  const title = dir === "in" ? "Class / prefab dùng nó" : "Nó dùng class nào";
  const hint = dir === "in" ? "gộp mọi thành viên: ai gọi hàm, đọc field, gắn script… của class này" : "gộp mọi thành viên của class này";
  const rows = list.items.map((it) => {
    const kinds = Object.entries(it.kinds).sort((a, b) => b[1] - a[1]).map(([k, c]) => `${EDGE[k]?.vi || k} ${c}`).join(" · ");
    return `<div class="row"><span class="nm" data-go="${esc(it.id)}" title="${esc(fullName(it))}\n${esc(it.f)}">`
      + `<span class="badge ${cat(it.k)}" style="margin-right:6px">${esc(KIND_VI[it.k] || it.k)}</span>${esc(label(it))}</span>`
      + `<span class="loc" title="${esc(kinds)}">${it.uses}×</span></div>`;
  }).join("");
  const more = list.total > list.items.length ? `<div class="more">… còn ${list.total - list.items.length} nữa</div>` : "";
  return `<details class="grp" open><summary title="${esc(hint)}"><i class="dot" style="background:var(--type)"></i>${title}<span class="cnt">${list.total}</span></summary>${rows}${more}</details>`;
}

function membersHtml(d) {
  if (!d.members || !d.members.length) return "";
  const byKind = {};
  for (const m of d.members) (byKind[m.k] ??= []).push(m);
  const order = ["ctor", "method", "property", "event", "field", "class", "struct", "interface", "enum", "delegate"];
  const html = Object.keys(byKind).sort((a, b) => order.indexOf(a) - order.indexOf(b)).map((k) => {
    const rows = byKind[k].map((m) => {
      const used = m.nin ? `<span class="loc" title="số chỗ dùng (không tính đọc/ghi field)">${m.nin}×</span>` : "";
      return `<div class="row"><span class="nm" data-go="${esc(m.id)}" title="${esc(fullName(m))}">${esc(m.k === "ctor" ? "constructor" : m.n)}</span>${used}</div>`;
    }).join("");
    return `<details class="grp"${k === "method" || k === "ctor" ? " open" : ""}><summary><span class="badge ${cat(k)}">${esc(KIND_VI[k] || k)}</span><span class="cnt">${byKind[k].length}</span></summary>${rows}</details>`;
  }).join("");
  const more = d.membersTotal > d.members.length ? `<div class="muted">… còn ${d.membersTotal - d.members.length} thành viên</div>` : "";
  return `<div class="sec"><div class="sec-head">Thành viên <span class="side-n">${d.membersTotal}</span></div>${html}${more}</div>`;
}

function panelHtml(d) {
  const n = d.node;
  ownerHasClassList = !!d.class_in;
  const flags = (n.fl || []).filter((f) => f !== "public").map((f) => `<span class="flag${HOT_FLAGS.has(f) ? " hot" : ""}">${esc(FLAG_VI[f] || f)}</span>`).join("");
  const container = d.container ? `<div class="p-container">trong <a data-go="${esc(d.container.id)}">${esc(fullName(d.container))}</a></div>` : "";
  const parts = n.fp ? `<div class="muted">partial, khai ở ${n.fp.length} file: ${n.fp.map((f) => esc(fileName(f))).join(", ")}</div>` : "";
  const isCenter = state.mode === "focus" && (n.id === state.center || n.id === state.graph?.center);
  const onOverview = state.mode === "focus" && ov?.has(n.id);
  const inCount = d.class_in ? d.class_in.total : Object.values(d.in).reduce((a, g) => a + g.total, 0);
  const outCount = d.class_out ? d.class_out.total : Object.values(d.out).reduce((a, g) => a + g.total, 0);
  return `
    <div class="p-kind"><span class="badge ${cat(n.k)}">${esc(KIND_VI[n.k] || n.k)}</span></div>
    <div class="p-name">${esc(label(n))}</div>
    ${container}
    <div class="flags">${flags}</div>
    <div class="p-file"><a data-code="${esc(n.id)}" data-line="${n.l}" title="Xem code: ${esc(fileLine(n))}">${pathHtml(n.f, n.l)}</a></div>
    ${parts}
    <div class="p-actions">
      ${isCenter ? "" : `<button class="btn primary" data-go="${esc(n.id)}"><i class="ic ic-focus">⌖</i> Vẽ quanh nút này</button>`}
      ${onOverview ? `<button class="btn" data-ov="${esc(n.id)}"><i class="ic ic-overview">◎</i> Trên toàn cảnh</button>` : ""}
      ${ASSET_KINDS.has(n.k) ? "" : `<button class="btn" data-tab="code">Code + chỗ dùng</button>`}
      <a class="btn" href="${esc(vscodeUrl(n.f, n.l))}" title="Mở file trong VS Code">VS Code</a>
      <button class="btn" data-copy="${esc(fileLine(n))}" title="Chép file:dòng">Chép</button>
    </div>
    <div class="sec"><div class="sec-head">Ai dùng nó <span class="side-n">${inCount}</span></div>${classListHtml(d.class_in, "in")}${groupsHtml(d.in, "in", n.id)}</div>
    <div class="sec"><div class="sec-head">Nó dùng gì <span class="side-n">${outCount}</span></div>${classListHtml(d.class_out, "out")}${groupsHtml(d.out, "out", n.id)}</div>
    ${ASSET_KINDS.has(n.k) ? "" : whenEditHtml()}
    ${membersHtml(d)}`;
}

/* ---------- "Khi sửa nút này": impact (map_impact) and run paths (map_trace), loaded when opened ---------- */
function whenEditHtml() {
  const tipImpact = "Ai phụ thuộc vào nút này, đi lên nhiều tầng: tầng 1 dùng trực tiếp, tầng 2–3 dùng qua trung gian. "
    + "Có cả prefab/Inspector và gọi qua class cha/interface. Sửa nút này thì xem các chỗ này trước.";
  const tipTrace = "Bấm gì / màn nào / test nào thì code chạy tới đây: đường ngắn nhất từ mỗi điểm vào "
    + "(nút Inspector trong prefab, hàm Unity tự gọi như Start/Update, test). Dùng để biết cần thử tay ở đâu.";
  return `<div class="sec"><div class="sec-head">Khi sửa nút này</div>
    <details class="grp lazy" data-lazy="impact"><summary><i class="dot" style="background:var(--e-call)"></i>Ảnh hưởng tới đâu<span class="tip" title="${esc(tipImpact)}">?</span><span class="cnt"></span></summary><div class="lazy-body"><div class="more">Đang tính…</div></div></details>
    <details class="grp lazy" data-lazy="trace"><summary><i class="dot" style="background:var(--e-unity)"></i>Đường chạy tới đây<span class="tip" title="${esc(tipTrace)}">?</span><span class="cnt"></span></summary><div class="lazy-body"><div class="more">Đang tính…</div></div></details>
  </div>`;
}

function nodeRowHtml(n, line, extra = "") {
  const loc = line ? `${fileName(n.f)}:${line}` : `${fileName(n.f)}:${n.l}`;
  return `<div class="row"><span class="nm" data-go="${esc(n.id)}" title="${esc(fullName(n))}\n${esc(n.f)}">`
    + `<span class="badge ${cat(n.k)}" style="margin-right:6px">${esc(KIND_VI[n.k] || n.k)}</span>${esc(label(n))}${extra}</span>`
    + `<span class="loc" data-code="${esc(n.id)}" data-line="${line || n.l}" title="Xem code">${esc(loc)}</span></div>`;
}

const LEVEL_VI = ["Tầng 1 — dùng trực tiếp", "Tầng 2 — qua tầng 1", "Tầng 3 — xa hơn", "Tầng 4"];
function impactHtml(r) {
  const c = r.counts || {};
  const facts = [`${c.users || 0} chỗ dùng trực tiếp` + (c.classes > 1 && c.classes < c.users ? ` (${c.classes} class)` : "")];
  if (c.via_base) facts.push(`+${c.via_base} qua class cha/interface`);
  if (c.unity) facts.push(`${c.unity} dây Unity (Inspector, Animation Event, chuỗi)`);
  if (c.attached) facts.push(`gắn trong ${c.attached} prefab/scene`);
  let html = `<div class="more">${esc(facts.join(" · "))}</div>`;
  if (!r.levels.length) return html + `<div class="more">Bản đồ không thấy gì phụ thuộc vào nó.</div>`;
  r.levels.forEach((lv, i) => {
    const rows = lv.items.map((it) => nodeRowHtml(it.node, ASSET_KINDS.has(it.node.k) ? 0 : it.line,
      it.base ? ` <span class="muted" title="gọi hàm gốc ở class cha/interface; có thể chạy tới đây">(qua base)</span>` : "")).join("");
    const more = lv.total > lv.items.length ? `<div class="more">… còn ${lv.total - lv.items.length} chỗ</div>` : "";
    html += `<details class="grp lvl"${i === 0 ? " open" : ""}><summary>${LEVEL_VI[i] || "Tầng " + (i + 1)}<span class="cnt">${lv.total}</span></summary>${rows}${more}</details>`;
  });
  if (r.cut) html += `<div class="more">Đã cắt ${r.cut} nút vì quá nhiều.</div>`;
  return html;
}

function traceHtml(r) {
  if (!r.cats.length) return `<div class="more">Không thấy điểm vào nào chạy tới đây.</div>`;
  const firstUseful = r.cats.findIndex((c) => c.cat !== "root" && c.cat !== "outside");
  return r.cats.map((c, i) => {
    const rows = c.paths.map((p) => {
      const chips = p.steps.map((s, j) => {
        const how = j < p.steps.length - 1 ? `<span class="pth-how">${esc([s.how, s.base ? "qua base" : ""].filter(Boolean).join(", ") || "")}→</span>` : "";
        return `<span class="pth-step" data-go="${esc(s.node.id)}" title="${esc(fullName(s.node))}\n${esc(s.node.f)}">${esc(label(s.node))}</span>${how}`;
      }).join("");
      return `<div class="row pth">${chips}<span class="loc" title="số bước">${p.n} bước</span></div>`;
    }).join("");
    const more = c.total > c.paths.length ? `<div class="more">… còn ${c.total - c.paths.length}</div>` : "";
    return `<details class="grp lvl"${i === firstUseful ? " open" : ""}><summary>${esc(c.label)}<span class="cnt">${c.total}</span></summary>${rows}${more}</details>`;
  }).join("") + (r.cut ? `<div class="more">Đã cắt ${r.cut} nút vì quá nhiều.</div>` : "");
}

function bindLazy(el, id) {
  el.querySelectorAll("details[data-lazy]").forEach((d) => d.addEventListener("toggle", async () => {
    if (!d.open || d.dataset.loaded) return;
    d.dataset.loaded = "1";
    const body = d.querySelector(".lazy-body");
    try {
      const kind = d.dataset.lazy;
      const r = await api(kind, { id });
      if (state.selected !== id) return;
      body.innerHTML = kind === "impact" ? impactHtml(r) : traceHtml(r);
      const total = kind === "impact" ? r.levels.reduce((a, l) => a + l.total, 0) : r.cats.reduce((a, c) => a + c.total, 0);
      d.querySelector("summary .cnt").textContent = String(total);
      bindPanel(body);
    } catch (e) {
      delete d.dataset.loaded;
      body.innerHTML = `<div class="more">Lỗi: ${esc(e.message)}</div>`;
    }
  }));
}

function bindPanel(el) {
  el.querySelectorAll("[data-go]").forEach((x) => x.addEventListener("click", () => loadCenter(x.dataset.go, true)));
  el.querySelectorAll("[data-code]").forEach((x) => x.addEventListener("click", (ev) => { ev.stopPropagation(); openCode(x.dataset.code, +x.dataset.line || 0); }));
  el.querySelectorAll("[data-copy]").forEach((x) => x.addEventListener("click", () => copy(x.dataset.copy, x)));
  el.querySelectorAll("[data-tab]").forEach((x) => x.addEventListener("click", () => setTab(x.dataset.tab)));
  el.querySelectorAll("[data-ov]").forEach((x) => x.addEventListener("click", async () => {
    await setMode("overview", true);
    if (ov.selectById(x.dataset.ov)) { selectNode({ id: x.dataset.ov }); }
  }));
}

async function copy(text, el) {
  try { await navigator.clipboard.writeText(text); } catch { /* clipboard blocked */ }
  if (el) { const t = el.textContent; el.textContent = "Đã chép ✓"; setTimeout(() => (el.textContent = t), 1200); }
}

/* ---------- right panel: code inspector ---------- */
function setTab(tab) {
  state.tab = tab;
  localStorage.setItem("cm.tab", tab);
  document.querySelectorAll("#panelTabs button").forEach((b) => b.classList.toggle("on", b.dataset.v === tab));
  $("#panel").hidden = tab !== "info";
  $("#inspector").hidden = tab !== "code";
  $("#chat").hidden = tab !== "chat";
  if (tab === "chat") document.dispatchEvent(new Event("cm:select"));
  if (tab === "code" && state.selected && state.inspected !== state.selected) loadInspector(state.selected);
}
document.querySelectorAll("#panelTabs button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.v)));

function codeLines(lines, start, focus) {
  return lines.map((t, i) => {
    const no = start + i;
    return `<span class="ln${no === focus ? " focus" : ""}"><span class="no">${no}</span>${highlight(t)}</span>`;
  }).join("");
}

async function loadInspector(id, limit = 15) {
  state.inspected = id;
  const box = $("#inspector");
  box.innerHTML = `<div class="muted">Đang tải code…</div>`;
  let src, us;
  try {
    [src, us] = await Promise.all([api("source", { id }), api("usages", { id, limit })]);
  } catch (e) { box.innerHTML = `<div class="muted">Lỗi: ${esc(e.message)}</div>`; return; }
  if (state.inspected !== id) return;
  const n = us.node;
  $("#codeCount").textContent = us.total ? String(us.total) : "";
  const famColor = (k) => `var(${FAMILIES.find((f) => f[0] === (EDGE[k]?.fam || "use"))[2]})`;   // follows light / dark
  let html = `<div class="ci-head"><span class="badge ${cat(n.k)}">${esc(KIND_VI[n.k] || n.k)}</span><div class="p-name">${esc(label(n))}</div></div>`;
  if (src.asset) {
    html += `<div class="muted">Asset Unity: không có code C#. Các script gắn vào nó nằm ở tab Chi tiết.</div>`;
  } else if (src.missing) {
    html += `<div class="muted">File không còn trên đĩa (bản đồ cũ hơn code?).</div>`;
  } else {
    html += `<div class="card decl"><div class="card-head"><span class="kind-tag" style="color:var(--accent2)">khai báo</span>`
      + `<span class="where" data-code="${esc(n.id)}" data-line="${src.focus}">${esc(fileName(src.file))}:${src.focus}</span></div>`
      + `<pre class="code">${codeLines(src.lines.slice(0, Math.min(src.lines.length, 30)), src.start, src.focus)}</pre></div>`;
  }
  html += `<div class="sec-head" style="margin-top:14px">Chỗ dùng <span class="side-n">${us.total}${us.total > us.items.length ? ` · hiện ${us.items.length}` : ""}</span></div>`;
  if (!us.items.length) html += `<div class="muted">Không thấy chỗ nào dùng nó (ngoài đọc/ghi field).</div>`;
  for (const it of us.items) {
    const m = EDGE[it.kind] || { vi: it.kind };
    const kindVi = it.kind === "uses" && it.acc ? ({ 1: "Đọc", 2: "Ghi", 3: "Đọc + ghi" }[it.acc] || m.vi) : m.vi;
    const target = it.to.id !== n.id ? ` → ${esc(label(it.to))}` : "";
    const more = (it.more || []).map((l) => `<span class="where" data-code="${esc(it.from.id)}" data-line="${l}" title="cũng dùng ở dòng này">:${l}</span>`).join("");
    html += `<div class="card"><div class="card-head"><span class="kind-tag" style="color:${famColor(it.kind)}">${esc(kindVi)}</span>`
      + `<span class="who" data-go="${esc(it.from.id)}" title="${esc(fullName(it.from))}">${esc(label(it.from))}${target}</span>`
      + `<span class="where" data-code="${esc(it.from.id)}" data-line="${it.line}" title="${esc(it.from.f)}">${esc(fileName(it.from.f))}:${it.line}</span>${more}</div>`
      + (it.lines ? `<pre class="code">${codeLines(it.lines, it.start, it.line)}</pre>` : `<div class="muted" style="padding:6px 10px">${esc(it.from.f)}</div>`)
      + `</div>`;
  }
  if (us.total > us.items.length && limit < 60) html += `<button class="btn" id="ciMore" style="width:100%;justify-content:center">Xem thêm (tối đa 60)</button>`;
  box.innerHTML = html;
  box.querySelectorAll("[data-go]").forEach((x) => x.addEventListener("click", () => loadCenter(x.dataset.go, true)));
  box.querySelectorAll("[data-code]").forEach((x) => x.addEventListener("click", () => openCode(x.dataset.code, +x.dataset.line || 0)));
  $("#ciMore")?.addEventListener("click", () => loadInspector(id, 60));
}

/* ---------- code viewer ---------- */
const KW = /\b(abstract|as|async|await|base|bool|break|case|catch|class|const|continue|default|delegate|do|double|else|enum|event|explicit|false|finally|float|for|foreach|get|if|implicit|in|int|interface|internal|is|lock|long|namespace|new|null|object|out|override|params|partial|private|protected|public|readonly|ref|return|sealed|set|static|string|struct|switch|this|throw|true|try|typeof|uint|using|var|virtual|void|while|yield)\b/g;
function highlight(line) {
  // tokens: comment | string | other text (keywords coloured)
  const re = /(\/\/.*$)|(@?"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)')/g;
  let out = "", last = 0, m;
  const plain = (s) => esc(s).replace(KW, '<span class="kw">$1</span>');
  while ((m = re.exec(line))) {
    out += plain(line.slice(last, m.index));
    out += m[1] ? `<span class="com">${esc(m[1])}</span>` : `<span class="str">${esc(m[2])}</span>`;
    last = re.lastIndex;
  }
  return out + plain(line.slice(last));
}

async function openCode(id, line) {
  const modal = $("#codeModal");
  $("#codeBody").innerHTML = `<span class="muted" style="padding:0 16px">Đang tải…</span>`;
  modal.hidden = false;
  let s;
  try { s = await api("source", line ? { id, line } : { id }); } catch (e) { $("#codeBody").textContent = "Lỗi: " + e.message; return; }
  showSource(s);
}
// Open a project file by path (links in chat answers).
async function openFile(f, line) {
  $("#codeBody").innerHTML = `<span class="muted" style="padding:0 16px">Đang tải…</span>`;
  $("#codeModal").hidden = false;
  let s;
  try { s = await api("file", line ? { f, line } : { f }); } catch (e) { $("#codeBody").textContent = "Lỗi: " + e.message; return; }
  showSource(s);
}
function showSource(s) {
  const loc = `${s.file}:${s.focus || 1}`;
  $("#codeFile").textContent = loc;
  $("#codeVs").href = vscodeUrl(s.file, s.focus);
  $("#codeCopy").onclick = (ev) => copy(loc, ev.currentTarget);
  if (s.asset) { $("#codeBody").innerHTML = `<span class="muted" style="padding:0 16px">Đây là asset Unity. Mở bằng Unity hoặc VS Code.</span>`; return; }
  if (s.missing) { $("#codeBody").innerHTML = `<span class="muted" style="padding:0 16px">File không còn trên đĩa (bản đồ cũ hơn code? dựng lại bản đồ).</span>`; return; }
  const end = s.start + s.lines.length - 1;
  $("#codeBody").innerHTML = codeLines(s.lines, s.start, s.focus)
    + (end < s.total ? `<span class="ln"><span class="no">…</span><span class="muted">còn ${s.total - end} dòng, mở bằng VS Code để xem tiếp</span></span>` : "");
  $("#codeBody").querySelector(".focus")?.scrollIntoView({ block: "center" });
}

/* ---------- search ---------- */
let results = [], active = 0;
const runSearch = debounce(async () => {
  const q = $("#q").value.trim();
  const box = $("#results");
  if (!q) { box.hidden = true; return; }
  let r;
  const folder = state.mode === "focus" ? state.folder : "";
  try { r = await api("search", { q, folder }); } catch { return; }
  if ($("#q").value.trim() !== q) return;
  results = r.items; active = 0;
  if (!results.length) {
    box.innerHTML = `<div class="result-more">Không thấy "${esc(q)}"${folder ? " trong thư mục đang lọc" : ""}.</div>`;
  } else {
    box.innerHTML = results.map((n, i) => `<div class="result${i === 0 ? " active" : ""}" data-i="${i}">
      <span class="badge ${cat(n.k)}">${esc(KIND_VI[n.k] || n.k)}</span>
      <span class="name" title="${esc(fullName(n))}">${esc(label(n))}</span>
      <span class="where">${esc(fileLine(n))}</span></div>`).join("")
      + (r.total > results.length ? `<div class="result-more">… ${r.total - results.length} kết quả nữa, gõ cụ thể hơn</div>` : "");
  }
  box.hidden = false;
}, 140);

function pick(i) {
  const n = results[i];
  if (!n) return;
  $("#results").hidden = true;
  $("#q").value = label(n);
  $("#q").blur();
  // On the overview, stay there: fly to the dot (a member's dot = the class holding it) and show the picked node's
  // details on the right. Nothing on the overview for it (or in the focus view) → open it in the focus view.
  if (state.mode === "overview" && ov.jumpTo(n.id, n.c)) { selectNode(n); writeHash(true); }
  else loadCenter(n.id, true);
}
$("#q").addEventListener("input", runSearch);
$("#q").addEventListener("focus", () => { if ($("#q").value.trim()) runSearch(); });
$("#q").addEventListener("keydown", (e) => {
  const items = [...document.querySelectorAll(".result")];
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if (!items.length) return;
    active = (active + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
    items.forEach((el, i) => el.classList.toggle("active", i === active));
    items[active].scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter") pick(active);
  else if (e.key === "Escape") $("#results").hidden = true;
});
$("#results").addEventListener("mousedown", (e) => {
  const el = e.target.closest(".result");
  if (el) { e.preventDefault(); pick(+el.dataset.i); }
});
document.addEventListener("click", (e) => { if (!e.target.closest(".search")) $("#results").hidden = true; });

/* ---------- focus controls ---------- */
function syncControls() {
  for (const [sel, val] of [["#dirSeg", state.dir], ["#depthSeg", String(state.depth)], ["#layoutSeg", state.layout], ["#levelSeg", state.level], ["#fEdgeSeg", state.edgeStyle]])
    document.querySelectorAll(`${sel} button`).forEach((b) => b.classList.toggle("on", b.dataset.v === val));
  $("#folder").value = state.folder;
}
function seg(sel, apply) {
  document.querySelectorAll(`${sel} button`).forEach((b) => b.addEventListener("click", () => {
    apply(b.dataset.v);
    syncControls();
    writeHash(false);
    loadGraph();
  }));
}
seg("#dirSeg", (v) => (state.dir = v));
seg("#depthSeg", (v) => (state.depth = +v));
seg("#layoutSeg", (v) => (state.layout = v));
seg("#levelSeg", (v) => (state.level = v));
seg("#fEdgeSeg", (v) => { state.edgeStyle = v; localStorage.setItem("cm.edgeStyle", v); });
$("#folder").addEventListener("change", () => { state.folder = $("#folder").value; writeHash(false); loadGraph(); });
$("#backBtn").addEventListener("click", () => history.back());
window.addEventListener("popstate", applyHash);

function buildLegend(counts) {
  $("#legend").innerHTML = FAMILIES.map(([fam, name, v]) => {
    const kinds = Object.keys(EDGE).filter((k) => EDGE[k].fam === fam);
    return `<div class="fam-title">${esc(name)}</div>` + kinds.map((k) => `<button class="li ek${state.kinds.has(k) ? "" : " off"}" data-k="${k}" title="Bấm để bật / tắt">`
      + `<i class="bar" style="background:var(${v})"></i><span class="nm">${esc(EDGE[k].vi)}</span><span class="n">${(counts[k] || 0).toLocaleString("vi-VN")}</span></button>`).join("");
  }).join("");
  $("#kindCount").textContent = `${state.kinds.size}/${Object.keys(EDGE).length} bật`;
  $("#legend").querySelectorAll(".ek").forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.k;
    if (state.kinds.has(k)) state.kinds.delete(k); else state.kinds.add(k);
    b.classList.toggle("off", !state.kinds.has(k));
    localStorage.setItem("cm.kinds", JSON.stringify([...state.kinds]));
    $("#kindCount").textContent = `${state.kinds.size}/${Object.keys(EDGE).length} bật`;
    loadGraph();
  }));
}

/* ---------- zoom, theme, modals ---------- */
$("#zoomIn").addEventListener("click", () => state.mode === "overview" ? ov.zoom(1) : cy.animate({ zoom: cy.zoom() * 1.3, center: { eles: cy.$("node.center") } }, { duration: 200 }));
$("#zoomOut").addEventListener("click", () => state.mode === "overview" ? ov.zoom(-1) : cy.animate({ zoom: cy.zoom() / 1.3 }, { duration: 200 }));
$("#fitBtn").addEventListener("click", () => state.mode === "overview" ? ov.fit() : cy.fit(undefined, 50));
function applyThemeIcon() {
  $("#themeBtn").innerHTML = document.documentElement.dataset.theme === "light" ? `<i class="ic ic-moon">☾</i>` : `<i class="ic ic-sun">☀</i>`;
}
// Drag the edge between a panel and the map to make the panel wider / narrower (arrow keys on a focused edge too).
// Width per panel in localStorage; double-click an edge = default width (the CSS one). The map keeps >= MIN_STAGE.
(function setupSplitters() {
  const MIN_STAGE = 360;
  const sides = [
    { el: $(".side"), bar: $("#splitSide"), key: "cm.width.side", min: 180, max: 560, dir: 1 },
    { el: $(".panel"), bar: $("#splitPanel"), key: "cm.width.panel", min: 300, max: 1100, dir: -1 },
  ];
  const other = (s) => sides.find((x) => x !== s);
  function clamp(s, w) {
    const room = window.innerWidth - other(s).el.getBoundingClientRect().width - MIN_STAGE;
    return Math.round(Math.max(s.min, Math.min(w, s.max, Math.max(s.min, room))));
  }
  let frame = 0, lastDraw = 0, trail = 0;
  function refreshMap(full) {     // the map canvas changed size: redraw it (while dragging at most 5 times a second)
    if (frame) cancelAnimationFrame(frame);
    clearTimeout(trail);
    frame = requestAnimationFrame(() => {
      frame = 0;
      const wait = 200 - (performance.now() - lastDraw);
      if (!full && wait > 0) { trail = setTimeout(() => refreshMap(false), wait); return; }
      lastDraw = performance.now();
      if (state.mode === "overview") { if (ov && ov.ready()) full ? ov.show() : ov.resize(); } else cy.resize();
    });
  }
  function setWidth(s, w, save) {
    s.el.style.width = clamp(s, w) + "px";
    if (save) localStorage.setItem(s.key, String(parseInt(s.el.style.width, 10)));
    refreshMap(save);
  }
  for (const s of sides) {
    const saved = parseInt(localStorage.getItem(s.key) || "", 10);
    if (saved > 0) s.el.style.width = clamp(s, saved) + "px";
    s.bar.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      try { s.bar.setPointerCapture(e.pointerId); } catch { /* pointer already gone */ }
      const x0 = e.clientX, w0 = s.el.getBoundingClientRect().width;
      let moved = false, done = false;
      s.bar.classList.add("drag");
      document.body.classList.add("resizing");
      const move = (ev) => {
        if (Math.abs(ev.clientX - x0) > 2) moved = true;
        if (moved) setWidth(s, w0 + (ev.clientX - x0) * s.dir, false);
      };
      const up = () => {          // also when the capture is lost (Alt+Tab mid-drag): never leave the page "resizing"
        if (done) return;
        done = true;
        for (const [t, f] of [["pointermove", move], ["pointerup", up], ["pointercancel", up], ["lostpointercapture", up]])
          s.bar.removeEventListener(t, f);
        s.bar.classList.remove("drag");
        document.body.classList.remove("resizing");
        if (moved) setWidth(s, s.el.getBoundingClientRect().width, true); // a plain click keeps the default width
      };
      s.bar.addEventListener("pointermove", move);
      s.bar.addEventListener("pointerup", up);
      s.bar.addEventListener("pointercancel", up);
      s.bar.addEventListener("lostpointercapture", up);
    });
    s.bar.addEventListener("dblclick", () => {
      s.el.style.width = "";
      localStorage.removeItem(s.key);
      refreshMap(true);
    });
    s.bar.addEventListener("keydown", (e) => {
      const step = e.shiftKey ? 64 : 16;
      const d = e.key === "ArrowRight" ? step : e.key === "ArrowLeft" ? -step : 0;
      if (!d) return;
      e.preventDefault();
      setWidth(s, s.el.getBoundingClientRect().width + d * s.dir, true);
    });
  }
  window.addEventListener("resize", () => {  // a smaller window: shrink saved widths so the map stays usable
    for (const s of sides) if (s.el.style.width) s.el.style.width = clamp(s, parseInt(s.el.style.width, 10)) + "px";
  });
})();
// Folding sidebar sections remember their state.
document.querySelectorAll("details.fold").forEach((d) => {
  const k = "cm.fold." + d.dataset.fold, v = localStorage.getItem(k);
  if (v !== null) d.open = v === "1";
  d.addEventListener("toggle", () => localStorage.setItem(k, d.open ? "1" : "0"));
});
function restyle(lookChanged) {  // colours changed (light / dark, or the look): redraw what reads them
  applyThemeIcon();
  cy.style(graphStyle());
  if (lookChanged && state.mode === "focus" && state.graph) render(state.graph); // the block look places circles and curves differently
  ov?.setTheme();   // the right panel's colours are CSS variables: it keeps its scroll and opened sections
  document.dispatchEvent(new Event("cm:theme"));
}
$("#themeBtn").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  const apply = () => {
    document.documentElement.dataset.theme = next;
    localStorage.setItem("cm.theme", next);
    restyle();
  };
  if (window.cmFx) window.cmFx.swapTheme(apply, $("#themeBtn"), next === "dark"); else apply();
});
// help dialog: look (block / classic) and effects on / off
function syncLook() {
  document.querySelectorAll("#styleSeg button").forEach((b) => b.classList.toggle("on", b.dataset.v === document.documentElement.dataset.style));
  $("#fxOn").checked = localStorage.getItem("cm.fx") !== "off";
  $("#fxLbl").style.opacity = isBlock() ? "" : ".5";
}
document.querySelectorAll("#styleSeg button").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.v === document.documentElement.dataset.style) return;
  document.documentElement.dataset.style = b.dataset.v;
  localStorage.setItem("cm.style", b.dataset.v);
  syncLook();
  restyle(true);
}));
$("#fxOn").addEventListener("change", (e) => window.cmFx ? window.cmFx.setEnabled(e.target.checked) : localStorage.setItem("cm.fx", e.target.checked ? "on" : "off"));
syncLook();

/* ---------- block look left panel: guide steps + colour legend (hover = that kind lights up on the map) ---------- */
(function setupGuide() {
  const g = $("#vGuide");
  // each card folds on its own (its ▾ button or a click on its title bar); remembered per card in cm.guide.<sec>
  // (before 18/12 one ▾ on the first card folded the second card: cm.guide = "closed" meant the legend)
  if (localStorage.getItem("cm.guide") === "closed" && localStorage.getItem("cm.guide.legend") === null) localStorage.setItem("cm.guide.legend", "closed");
  localStorage.removeItem("cm.guide");
  document.querySelectorAll(".v-sec[data-sec]").forEach((sec) => {   // the guide cards and the block look's option cards
    const key = "cm.guide." + sec.dataset.sec, btn = sec.querySelector(".v-fold");
    const set = (closed) => {
      sec.classList.toggle("closed", closed);
      btn.setAttribute("aria-expanded", String(!closed));
      btn.title = closed ? "Mở ra" : "Thu gọn";
    };
    set((localStorage.getItem(key) || sec.dataset.default) === "closed");
    sec.querySelector(".v-head").addEventListener("click", (e) => {
      if (e.target.closest("button:not(.v-fold), .tip")) return;     // "Hiện hết" etc. in the title bar
      const closed = !sec.classList.contains("closed");
      set(closed);
      localStorage.setItem(key, closed ? "closed" : "open");
      if (window.cmFx?.enabled()) window.cmFx.roll(sec, closed);     // block look: rolls up / unrolls like old paper
    });
  });
  g.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.step === "search") $("#q").focus();
    else if (b.dataset.step === "chat") setTab("chat");
    else setStatus(state.mode === "overview" ? "Bấm một chấm trên bản đồ. Bấm đúp để xem quanh nó." : "Bấm một chấm để xem chi tiết, bấm đúp để đổi tâm.");
  }));
  const light = (c) => {
    if (state.mode === "overview") ov?.highlightCat(c);
    else if (c) { cy.elements().addClass("dim"); cy.nodes(`[cat='${c}']`).removeClass("dim"); }
    else cy.elements().removeClass("dim");
  };
  g.querySelectorAll("[data-cat]").forEach((b) => {
    b.addEventListener("mouseenter", () => light(b.dataset.cat));
    b.addEventListener("focus", () => light(b.dataset.cat));
    b.addEventListener("mouseleave", () => light(null));
    b.addEventListener("blur", () => light(null));
  });
})();
function guideMode() {             // the whole-project view has only classes and Unity assets
  document.querySelectorAll("#vLegend [data-cat]").forEach((b) => {
    const none = state.mode === "overview" && (b.dataset.cat === "method" || b.dataset.cat === "data");
    b.classList.toggle("none", none);
    b.title = none ? "Có ở chế độ Quanh một nút (bấm đúp một chấm)" : "Rê chuột vào: các chấm loại này sáng lên";
  });
}
document.querySelectorAll(".modal").forEach((m) => m.addEventListener("click", (e) => {
  if (e.target === m || e.target.closest("[data-close]")) m.hidden = true;
}));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") document.querySelectorAll(".modal").forEach((m) => (m.hidden = true));
  const t = document.activeElement;   // "/" jumps to search, except while typing somewhere (chat, start screen path)
  const typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
  if (e.key === "/" && !typing && $("#start").hidden) { e.preventDefault(); $("#q").focus(); }
});
$("#helpBtn").addEventListener("click", () => ($("#helpModal").hidden = false));

/* ---------- map freshness: "N file sửa sau" + Dựng lại ---------- */
const fresh = { st: null, timer: 0 };
async function pollStatus() {
  clearTimeout(fresh.timer);
  if (!$("#start").hidden) { fresh.timer = setTimeout(pollStatus, 60000); return; } // start screen polls itself
  let st;
  try { st = await api("status"); } catch { fresh.timer = setTimeout(pollStatus, 60000); return; }
  if (st.state === "idle" && st.generated && st.generated !== state.meta.generated && !window.cmChatBusy) { // not mid-answer
    if (fresh.st && (fresh.st.state === "building" || fresh.st.state === "waiting")) sessionStorage.setItem("cm.fx.built", "1");
    // a new map is served (rebuilt here, in another tab, or by `codemap.py build`); meta and status come from the
    // same map after the reload, so this cannot loop
    location.reload();
    return;
  }
  fresh.st = st;
  const b = $("#staleBtn"), t = $("#mapTime");
  b.classList.remove("busy", "err");
  b.disabled = false;
  if (st.state === "building" || st.state === "waiting") {
    b.hidden = false;
    b.classList.add("busy");
    b.disabled = true;
    b.textContent = st.state === "waiting" ? "chờ nạp bản đồ…" : `đang dựng… ${st.seconds}s / ~1 phút`;
    b.title = st.msg || "Đang dựng lại bản đồ. Xong trang tự tải lại.";
  } else if (st.state === "error") {
    b.hidden = false;
    b.classList.add("err");
    b.textContent = "dựng lỗi · thử lại";
    b.title = "Dựng lại bị lỗi: " + st.msg;
  } else if (st.changed > 0 && st.canRebuild) {
    b.hidden = false;
    b.textContent = `${st.changed} file sửa sau · Dựng lại`;
    b.title = "Code/asset sửa sau giờ dựng bản đồ nên bản đồ có thể thiếu hoặc lệch. Bấm để dựng lại.";
  } else {
    b.hidden = true;
  }
  if (st.changed > 0 && st.state === "idle" && !st.canRebuild) {
    b.hidden = false;
    b.disabled = true;
    b.textContent = `${st.changed} file sửa sau`;
    b.title = 'Bản đồ này không nằm ở chỗ mặc định: dựng lại bằng lệnh "codemap.py build".';
  }
  t.classList.toggle("stale", st.changed > 0);
  const busy = st.state === "building" || st.state === "waiting";
  fresh.timer = setTimeout(pollStatus, busy ? 3000 : 60000);
}
$("#staleBtn").addEventListener("click", () => {
  const st = fresh.st;
  if (!st || !st.canRebuild || st.state === "building" || st.state === "waiting") return;
  $("#rebuildWhy").textContent = st.changed > 0
    ? `${st.changed} file code/asset sửa sau giờ dựng bản đồ, ví dụ:` : "Dựng lại bản đồ từ code hiện tại.";
  const short = (f) => f.split("/").slice(-3).join("/");
  $("#rebuildFiles").innerHTML = (st.sample || []).map((f) => `<li title="${esc(f)}">${esc(short(f))}</li>`).join("")
    + (st.changed > (st.sample || []).length ? `<li>… còn ${st.changed - st.sample.length}</li>` : "");
  $("#rebuildModal").hidden = false;
});
$("#rebuildGo").addEventListener("click", async () => {
  $("#rebuildModal").hidden = true;
  try {
    const r = await fetch("/api/rebuild", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const j = await r.json();
    if (!r.ok && j.error) setStatus(esc(j.error));
  } catch (e) { setStatus("Không gửi được lệnh dựng lại: " + esc(e.message)); }
  fresh.st = { ...(fresh.st || {}), state: "building" };
  pollStatus();
});
document.addEventListener("visibilitychange", () => { if (!document.hidden && state.meta) pollStatus(); });

/* ---------- start ---------- */
(async function init() {
  applyThemeIcon();
  if (!(await window.cmStart.gate())) return; // no map open: the start screen picks / builds a project
  try {
    state.meta = await api("meta");
  } catch (e) {
    $("#projectInfo").textContent = "Không nối được server: " + e.message;
    return;
  }
  const m = state.meta, s = m.stats || {};
  const name = (m.project || m.root).split("/").filter(Boolean).pop() || m.root;
  const built = (m.generated || "").replace("T", " ").slice(0, 16);
  $("#projectInfo").textContent = name;
  const g = /^(\d{4})-(\d\d)-(\d\d) (\d\d:\d\d)/.exec(built);
  const t = $("#mapTime");
  t.textContent = g ? `${g[3]}/${g[2]} ${g[4]}` : built;
  t.title = `Bản đồ dựng lúc ${built}. Code sửa sau giờ này chưa có trong bản đồ: bấm nút cam "Dựng lại" khi nó hiện.`;
  t.hidden = false;
  pollStatus();
  $("#projectInfo").title = m.root + "/" + m.project;
  const nodes = Object.values(m.nodeKinds).reduce((a, b) => a + b, 0);
  const edges = Object.values(m.edgeKinds).reduce((a, b) => a + b, 0);
  $("#helpStats").textContent = `Bản đồ này: ${nodes.toLocaleString("vi-VN")} nút, ${edges.toLocaleString("vi-VN")} dây; ${s.unresolvedCalls ?? "?"} lời gọi không nối được.`;
  const sel = $("#folder");
  for (const f of m.folders) {
    const o = document.createElement("option");
    o.value = f.path;
    o.textContent = `${m.project && f.path.startsWith(m.project + "/") ? f.path.slice(m.project.length + 1) : f.path}  (${f.count})`;
    sel.appendChild(o);
  }
  buildLegend(m.edgeKinds);
  ov = createOverview({
    esc, css, kindVi: KIND_VI, meta: () => state.meta, setStatus,
    edgeVi: Object.fromEntries(Object.entries(EDGE).map(([k, v]) => [k, v.vi])),
    onSelect: (id) => { selectNode({ id }); },
    onDeselect: () => { clearPanel(); writeHash(false); },
    onOpen: (id) => loadCenter(id, true),
  });
  setTab(state.tab);
  applyHash();
})();
