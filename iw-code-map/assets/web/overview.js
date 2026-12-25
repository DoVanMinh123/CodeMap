"use strict";
/* Whole-project view: every top-level class and Unity asset as one dot (WebGL, Sigma.js + graphology).
   Layout: ForceAtlas2 in a web worker, seeded by feature folder, cached in localStorage. */

function createOverview(deps) {
  const { Graph, Sigma, FA2Layout, forceAtlas2, createNodeBorderProgram, createEdgeCurveProgram } = window.GraphLib;
  // Neon look: bright ring (node colour) around a dark core (fillColor).
  const NodeRing = createNodeBorderProgram({ borders: [
    { size: { value: 0.3 }, color: { attribute: "color" } },
    { size: { fill: true }, color: { attribute: "fillColor" } },
  ] });
  // Block look: a round bead = ink ring, a lighter inner ring (the bead's shine), the colour of its kind / folder.
  const NodeStamp = createNodeBorderProgram({ borders: [
    { size: { value: 0.17 }, color: { attribute: "color" } },
    { size: { value: 0.09 }, color: { attribute: "inner" } },
    { size: { fill: true }, color: { attribute: "fillColor" } },
  ] });
  // Folder colours, block look: the 20 biggest folders get their own colour, ordered so that folders placed next to
  // each other (consecutive groups sit side by side on the seed spiral) differ in hue AND lightness; smaller folders
  // and "Còn lại" get two stone greys, so the main clusters stand out.
  const BLOCK_LIGHT = ["#d63f2e", "#2f63c9", "#e8a612", "#3f9a3a", "#8a4cc6", "#ec7a1c", "#1fa39b", "#e0507a", "#7c9a12", "#4a4fd0",
    "#f08a6e", "#5fa8e8", "#f2cc4a", "#7fcf6a", "#b48ae0", "#9a5a2a", "#4fd6d0", "#f29ab8", "#b8cf3a", "#6a5a4a"];
  const BLOCK_DARK = ["#ff5a4a", "#5aa2ff", "#f2b632", "#3fbf6a", "#b77cf0", "#ff9440", "#4fd6d0", "#ff7aa2", "#b5d442", "#8f8cff",
    "#ffb8a0", "#a8d4ff", "#ffe08a", "#9ee88e", "#d6b8f5", "#d09060", "#9af0ea", "#ffc0d4", "#dcef8a", "#a89a8a"];
  const BLOCK_REST = { light: ["#c4bfb2", "#b3ad9f"], dark: ["#4a4f5c", "#40444f"] };
  const shade = (hex, k) => "#" + [1, 3, 5].map((i) => Math.round(parseInt(hex.slice(i, i + 2), 16) * k).toString(16).padStart(2, "0")).join("");
  const tint = (hex, k) => "#" + [1, 3, 5].map((i) => { const v = parseInt(hex.slice(i, i + 2), 16); return Math.round(v + (255 - v) * k).toString(16).padStart(2, "0"); }).join("");
  const isBlock = () => document.documentElement.dataset.style === "block";
  // New edge look: thin curved lines with a small, slim arrow head (old look = Sigma's straight "arrow").
  // Shader tweak: line width is in screen pixels (Sigma normally thickens lines as you zoom in, which made
  // them look heavy), and the invisible hover area is at least 7 px wide so thin lines are easy to point at.
  // Arrow head about 10 px long and 9 px wide at the normal 2 px line (session 3: 1.6 px / slim head was too faint).
  const CurveBase = createEdgeCurveProgram({ arrowHead: { extremity: "target", lengthToThicknessRatio: 5, widenessToThicknessRatio: 4.5 } });
  const THICKNESS = "float curveThickness = max(minThickness, a_thickness / u_sizeRatio);";
  class EdgeCurve extends CurveBase {
    getDefinition() {
      const d = super.getDefinition();
      if (!d.VERTEX_SHADER_SOURCE.includes(THICKNESS)) return d; // library changed: keep its default look
      const fixed = "float curveThickness = a_thickness;\n  #ifdef PICKING_MODE\n  curveThickness = max(curveThickness, 7.0);\n  #endif";
      return { ...d, VERTEX_SHADER_SOURCE: d.VERTEX_SHADER_SOURCE.replace(THICKNESS, fixed) };
    }
  }
  const CURVATURE = 0.2, EDGE_SIZE = 2, EDGE_SIZE_HOVER = 3, EDGE_SIZE_ALL = 0.8, BLOCK_SCALE = 1.4;
  const { esc, css, kindVi, edgeVi, onSelect, onOpen, setStatus } = deps;
  const container = document.getElementById("sigma");
  const KINDS = ["class", "interface", "struct", "enum", "delegate", "prefab", "scene", "asset", "controller", "anim"];
  const KIND_LABEL = { class: "Class", interface: "Interface", struct: "Struct", enum: "Enum", delegate: "Delegate",
    prefab: "Prefab", scene: "Scene", asset: "Asset / ScriptableObject", controller: "Animator", anim: "Animation" };
  const LAYOUT_MS = 7000;

  const store = (k, v) => localStorage.setItem("cm." + k, JSON.stringify(v));
  const load = (k, d) => { try { const v = JSON.parse(localStorage.getItem("cm." + k)); return v ?? d; } catch { return d; } };

  const opt = {
    colorBy: load("ov.colorBy", "group"),
    edges: load("ov.edges", "focus"),
    edgeStyle: load("ov.edgeStyle", "curve"), // "curve" (new) | "straight" (old, kept to compare)
    uses: load("ov.uses", false),
    hideEditor: load("ov.hideEditor", true),
    hiddenGroups: new Set(load("ov.hiddenGroups", [])),
    hiddenKinds: new Set(load("ov.hiddenKinds", ["delegate"])),
  };
  // `graph` is what Sigma draws: every dot, but only the lines that can show now (the focused dot's, or all of them
  // with "Luôn hiện"); `all` keeps every line for lookups. Sigma redraws everything it holds on each hover, so ~20k
  // hidden lines in it made every hover cost 50–130 ms.
  let all = null, shownFor;
  let data = null, graph = null, renderer = null, fa2 = null, layoutTimer = null, layoutGraph = null, layoutCopy = 0;
  let initP = null, stale = false;   // init in flight (one overview, however often it is asked for); a redraw owed while hidden
  let hovered = null, selected = null, hoveredEdge = null, lit = new Set(), named = new Set();
  let groupColors = [], kindColors = {}, theme = {};
  const keyOf = new Map(); // node id ("T:ScoreManager") -> graph key (rid as string)

  /* ---------- colours ---------- */
  function hsl2hex(h, s, l) {
    s /= 100; l /= 100;
    const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
    const f = (n) => Math.round(255 * (l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1))))).toString(16).padStart(2, "0");
    return `#${f(0)}${f(8)}${f(4)}`;
  }
  function readTheme() {
    const dark = document.documentElement.dataset.theme !== "light";
    if (isBlock()) return readBlock(dark);
    theme = {
      dark,
      dim: dark ? "#1a2236" : "#dde1ea",
      dimSee: dark ? "rgba(26,34,54,0.75)" : "rgba(200,206,220,0.75)",
      edge: dark ? "rgba(120,140,190,0.10)" : "rgba(80,90,120,0.12)",
      edgeIn: css("--accent"), edgeOut: css("--accent2"),
      labelBg: dark ? "rgba(8,12,22,0.86)" : "rgba(255,255,255,0.92)",
      labelInk: dark ? "#e6ecf8" : "#1f2430",
    };
    const n = data ? data.groups.length : 30;
    groupColors = Array.from({ length: n }, (_, i) => hsl2hex((i * 137.508 + 200) % 360, dark ? 78 : 62, dark ? (i % 2 ? 66 : 58) : (i % 2 ? 46 : 38)));
    if (data) data.groups.forEach((g, i) => { if (g.key === "Khác") groupColors[i] = dark ? "#6b7590" : "#9aa2b4"; });
    kindColors = {
      class: css("--type"), interface: css("--accent2"), struct: dark ? "#7dd3fc" : "#0369a1", enum: css("--data"),
      delegate: css("--muted"), prefab: css("--asset"), scene: dark ? "#ff8f5a" : "#c2410c",
      asset: dark ? "#b6f36a" : "#4d7c0f", controller: css("--accent"), anim: css("--accent"),
    };
  }
  function readBlock(dark) {
    theme = {
      dark, block: true,
      ring: dark ? "#0c0d11" : "#1e1e1e",
      dim: dark ? "#2a2e38" : "#d6cfbd", dimFill: dark ? "#22252e" : "#e8e2d2",
      dimSee: dark ? "rgba(42,46,56,0.7)" : "rgba(170,160,135,0.5)",
      edge: dark ? "rgba(170,180,200,0.13)" : "rgba(30,30,30,0.12)",
      // "Tất cả": every line drawn — visible on the ground (0.12 / 0.8 px was almost invisible), still behind the dots.
      // Solid colours already mixed with the ground: the curve shader shows a see-through colour as rgb ÷ alpha
      // (brown at 0.34 came out orange, grey at 0.2 came out white).
      edgeAll: dark ? "#4d5362" : "#8d8579", edgeAllSize: 1.5,
      edgeIn: css("--accent"), edgeOut: css("--accent2"),
      labelBg: dark ? "#2b2f3a" : "#fbf8f0", labelInk: dark ? "#e9edf5" : "#1e1e1e", labelLine: dark ? "#0c0d11" : "#1e1e1e",
      font: "'Segoe UI', system-ui, sans-serif",
    };
    const pal = dark ? BLOCK_DARK : BLOCK_LIGHT, rest = BLOCK_REST[dark ? "dark" : "light"];
    const n = data ? data.groups.length : 30;
    groupColors = Array.from({ length: n }, (_, i) => rest[i % 2]);
    let j = 0;
    (data ? data.groups : []).forEach((g, i) => { if (g.key !== "Khác" && j < pal.length) groupColors[i] = pal[j++]; });
    const ty = css("--type"), as = css("--asset");
    kindColors = { class: ty, interface: ty, struct: ty, enum: css("--data"), delegate: css("--muted"),
      prefab: as, scene: as, asset: as, controller: as, anim: as };
  }
  const colorOf = (a) => (opt.colorBy === "kind" ? kindColors[a.k] : groupColors[a.grp]) || "#888";
  function mix(hex, t) { // hex colour blended toward the background (t = share of the colour)
    const h = (x) => parseInt(x, 16), bg = theme.dark ? [11, 17, 30] : [255, 255, 255];
    const c = [h(hex.slice(1, 3)), h(hex.slice(3, 5)), h(hex.slice(5, 7))];
    return "#" + c.map((v, i) => Math.round(v * t + bg[i] * (1 - t)).toString(16).padStart(2, "0")).join("");
  }
  const groupName = (key) => key.replace(/^Assets\//, "");
  // Sidebar label of a feature group: parent folder muted + last folder; "X/…" = the smaller folders of X merged.
  function groupHtml(key) {
    if (key === "Khác") return `<span class="nm"><span class="g-leaf">Còn lại</span></span>`;
    const k = groupName(key);
    if (k.endsWith("/…")) return `<span class="nm"><span class="g-leaf">${esc(k.slice(0, -2).split("/").pop())}</span> <span class="g-dir">· khác</span></span>`;
    const i = k.lastIndexOf("/");
    return `<span class="nm">${i >= 0 ? `<span class="g-dir">${esc(k.slice(0, i + 1))}</span>` : ""}<span class="g-leaf">${esc(k.slice(i + 1))}</span></span>`;
  }

  /* ---------- filters ---------- */
  function isHidden(a) {
    return opt.hiddenKinds.has(a.k) || opt.hiddenGroups.has(a.grp) || (opt.hideEditor && a.editor);
  }
  function edgeVisible(a) { return a.w > 0 || opt.uses; }
  function neighbours(key) {
    const s = new Set();
    all.forEachEdge(key, (e, a, src, dst) => { if (edgeVisible(a)) s.add(src === key ? dst : src); });
    // Only the 30 biggest neighbours get a forced label; the rest show theirs when there is room.
    named = new Set([...s].sort((x, y) => graph.getNodeAttribute(y, "deg") - graph.getNodeAttribute(x, "deg")).slice(0, 14)); // fewer forced labels = less overlap
    return s;
  }

  /* ---------- drawing ---------- */
  function box(ctx, x, y, w, h, r) {
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, r); else ctx.rect(x, y, w, h);
  }
  function drawLabel(ctx, d, s, strong) {
    if (!d.label) return;
    if (theme.block) return drawLabelBlock(ctx, d, s, strong);
    const size = s.labelSize;
    ctx.font = `${strong ? 700 : 600} ${size}px ${s.labelFont}`;
    const w = ctx.measureText(d.label).width, h = size + 7, x = d.x + d.size + 6, y = d.y - h / 2;
    box(ctx, x - 5, y, w + 10, h, 5);
    ctx.fillStyle = theme.labelBg; ctx.fill();
    ctx.lineWidth = strong ? 1.5 : 1; ctx.strokeStyle = d.color; ctx.globalAlpha = strong ? 1 : 0.75; ctx.stroke(); ctx.globalAlpha = 1;
    ctx.fillStyle = theme.labelInk; ctx.fillText(d.label, x, d.y + size / 3);
  }
  // block look: a raised tag (ink border, hard shadow), bold name
  function drawLabelBlock(ctx, d, s, strong) {
    const size = s.labelSize + (strong ? 1 : 0);
    ctx.font = `${strong ? 800 : 700} ${size}px ${theme.font}`;
    const w = Math.ceil(ctx.measureText(d.label).width), h = Math.round(size + 8), x = Math.round(d.x + d.size + 7), y = Math.round(d.y - h / 2);
    ctx.fillStyle = "rgba(0,0,0,0.22)"; ctx.fillRect(x - 3, y + 2, w + 10, h);
    ctx.fillStyle = theme.labelBg; ctx.fillRect(x - 5, y, w + 10, h);
    ctx.lineWidth = strong ? 2 : 1.5; ctx.strokeStyle = theme.labelLine; ctx.globalAlpha = strong ? 1 : 0.85;
    ctx.strokeRect(x - 5 + 0.5, y + 0.5, w + 9, h - 1); ctx.globalAlpha = 1;
    ctx.fillStyle = theme.labelInk; ctx.fillText(d.label, x, d.y + size / 3);
  }
  function drawHover(ctx, d, s) {
    if (theme.block) {     // a dashed ink ring around the bead, no glow
      ctx.save();
      ctx.setLineDash([4, 3]);
      ctx.beginPath(); ctx.arc(d.x, d.y, d.size + 4, 0, Math.PI * 2);
      ctx.lineWidth = 2; ctx.strokeStyle = theme.ring; ctx.stroke();
      ctx.restore();
      drawLabel(ctx, d, s, true);
      return;
    }
    ctx.save();
    ctx.shadowColor = d.color; ctx.shadowBlur = 16;
    ctx.beginPath(); ctx.arc(d.x, d.y, d.size + 3, 0, Math.PI * 2);
    ctx.lineWidth = 2; ctx.strokeStyle = d.color; ctx.stroke();
    ctx.restore();
    drawLabel(ctx, d, s, true);
  }

  function nodeReducer(key, a) {
    if (isHidden(a)) return { ...a, hidden: true };
    if (theme.block) return stampReducer(key, a);
    const c = colorOf(a);
    const res = { ...a, color: c, fillColor: mix(c, theme.dark ? 0.28 : 0.35) };
    const focus = hovered || selected;
    if (focus) {
      if (key === focus || lit.has(key)) {
        res.zIndex = 2; res.forceLabel = key === focus || named.has(key);
        if (key === focus) { res.highlighted = true; res.size = a.size * 1.3 + 2; res.fillColor = mix(c, 0.75); }
      } else {
        res.color = theme.dim; res.fillColor = theme.dark ? "#0d1322" : "#eef0f5"; res.label = ""; res.zIndex = 0;
        // New edge look: faded dots become see-through so the lit lines are not hidden behind them.
        if (opt.edgeStyle === "curve") { res.color = theme.dimSee; res.fillColor = "rgba(0,0,0,0)"; }
      }
    }
    return res;
  }
  // cat lit from the left panel's colour legend (null = none)
  let litCat = null;
  const catOf = (k) => (ASSETS.has(k) ? "asset" : "type");
  function stampReducer(key, a) {
    const c = colorOf(a);
    // big dots: ink ring + a lighter inner ring (a bead); small ones: only a darker ring of their own colour (less noise)
    const big = a.size >= 6;
    // the ink + shine rings eat into the bead, so it looked smaller than the old neon dot: draw it bigger
    const size = a.size * BLOCK_SCALE;
    const res = { ...a, type: "stamp", size, color: big ? theme.ring : shade(c, theme.dark ? 0.55 : 0.6), inner: big ? tint(c, 0.4) : c, fillColor: c };
    const focus = hovered || selected;
    const off = (litCat && catOf(a.k) !== litCat) || (focus && key !== focus && !lit.has(key));
    if (focus && (key === focus || lit.has(key))) {
      res.zIndex = 2; res.forceLabel = key === focus || named.has(key);
      if (key === focus) { res.highlighted = true; res.size = size * 1.3 + 2; }
    }
    if (litCat && !off) res.zIndex = 2;
    if (off) {
      res.color = theme.dim; res.inner = theme.dimFill; res.fillColor = theme.dimFill; res.label = ""; res.zIndex = 0;
      if (opt.edgeStyle === "curve") { res.color = theme.dimSee; res.inner = "rgba(0,0,0,0)"; res.fillColor = "rgba(0,0,0,0)"; }
    }
    return res;
  }
  function edgeReducer(key, a) {
    const focus = hovered || selected;
    if (!focus && opt.edges !== "all") return { hidden: true };             // the usual case: no line drawn, no lookups
    const src = graph.source(key), dst = graph.target(key);
    if (focus && src !== focus && dst !== focus && opt.edges !== "all") return { hidden: true };
    if (!edgeVisible(a)) return { ...a, hidden: true };
    if (isHidden(graph.getNodeAttributes(src)) || isHidden(graph.getNodeAttributes(dst))) return { ...a, hidden: true };
    const curve = opt.edgeStyle === "curve";
    const type = curve ? "curve" : "arrow";
    if (focus && (src === focus || dst === focus)) {
      const c = dst === focus ? theme.edgeIn : theme.edgeOut;
      if (!curve) return { ...a, type, hidden: false, zIndex: 2, color: c, size: Math.min(4, 0.8 + Math.log2(1 + a.w + (opt.uses ? a.wu : 0)) * 0.6) };
      const hot = key === hoveredEdge;
      return { ...a, type, curvature: CURVATURE, hidden: false, zIndex: hot ? 3 : 2, color: c, size: hot ? EDGE_SIZE_HOVER : EDGE_SIZE };
    }
    if (opt.edges === "all" && !focus) {
      if (key === hoveredEdge) return { ...a, type, curvature: CURVATURE, hidden: false, zIndex: 3, color: theme.edgeOut, size: curve ? EDGE_SIZE_HOVER : 2 };
      return { ...a, type, curvature: CURVATURE, hidden: false, color: theme.edgeAll || theme.edge,
        size: theme.edgeAllSize || (curve ? EDGE_SIZE_ALL : 0.6) };
    }
    return { ...a, hidden: true };
  }

  /* ---------- build ---------- */
  function seedPositions() {
    // Each feature group starts on its own spot of a spiral, so ForceAtlas2 begins from sensible clusters.
    const centres = data.groups.map((g, i) => {
      const r = 260 * Math.sqrt(i + 0.5), t = i * 2.39996;
      return [r * Math.cos(t), r * Math.sin(t), 14 * Math.sqrt(g.count)];
    });
    const pos = {};
    let seed = 7;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    for (const n of data.nodes) {
      const c = centres[n[6]] || [0, 0, 400];
      const ang = rnd() * Math.PI * 2, rad = Math.sqrt(rnd()) * c[2];
      pos[n[0]] = [c[0] + rad * Math.cos(ang), c[1] + rad * Math.sin(ang)];
    }
    return pos;
  }
  const layoutKey = () => `layout.${data.generated}.${data.nodes.length}`;
  // the last saved arrangement (any build of this map): { id: [x, y] } (older saves are keyed by row number)
  function savedLayout() {
    const own = load(layoutKey(), null);
    if (own) return { pos: own, exact: true };
    const k = Object.keys(localStorage).find((x) => x.startsWith("cm.layout."));
    const old = k && load(k.slice(3), null);
    return old && old.byId ? { pos: old.byId, exact: false } : null;
  }

  // one overview however often it is asked for (switching mode / going back while it loads made a second Sigma)
  function init() {
    if (!initP) initP = doInit().catch((e) => { initP = null; throw e; });
    return initP;
  }
  async function doInit() {
    const raw = await fetch("/api/overview").then((r) => { if (!r.ok) throw new Error(r.statusText); return r.json(); });
    data = raw;
    data.generated = deps.meta().generated;
    readTheme();
    graph = new Graph({ type: "directed", multi: false, allowSelfLoops: false });
    const saved = savedLayout(), seed = seedPositions();
    // this very map saved before: as it was. A rebuilt map: each dot where it was by id; dots new since then start
    // in their folder's cluster. Enough of the old arrangement left = no new layout run (7 s of busy page)
    let known = 0;
    const posOf = (rid, id) => {
      if (saved?.exact) return (saved.pos.byId ? saved.pos.byId[id] : saved.pos[rid]) || seed[rid];
      const p = saved?.pos[id];
      if (p) { known++; return p; }
      return seed[rid];
    };
    for (const [rid, id, k, n, f, fl, grp, deg, members] of data.nodes) {
      const key = String(rid);
      keyOf.set(id, key);
      const p = posOf(rid, id) || [0, 0];
      graph.addNode(key, {
        x: p[0], y: p[1], label: n, id, k, f, grp, deg, members,
        fl, editor: /\/Editor\//.test(f),
        size: Math.min(15, (ASSETS.has(k) ? 2.2 : 2.6) + Math.sqrt(deg) * 0.42),
        color: "#888",
      });
    }
    all = new Graph({ type: "directed", multi: false, allowSelfLoops: false });
    graph.forEachNode((k) => all.addNode(k));
    for (const [a, b, w, wu, kinds] of data.edges) {
      const s = String(a), t = String(b);
      if (all.hasNode(s) && all.hasNode(t)) all.addDirectedEdge(s, t, { w, wu, kinds, type: "arrow", size: 1 });
    }
    shownFor = undefined;
    syncEdges();
    renderer = new Sigma(graph, container, {
      renderLabels: true,
      labelFont: "Segoe UI, system-ui, sans-serif",
      labelSize: 11.5,
      labelWeight: "600",
      // fewer, non-overlapping labels (bigger grid cells)
      labelRenderedSizeThreshold: 8,
      labelDensity: 0.32,
      labelGridCellSize: 140,
      zIndex: true,
      minCameraRatio: 0.02,
      maxCameraRatio: 3,
      defaultEdgeType: "arrow",
      defaultNodeType: "ring",
      nodeProgramClasses: { ring: NodeRing, stamp: NodeStamp },
      edgeProgramClasses: { curve: EdgeCurve }, // "arrow" (old look) stays built in
      enableEdgeEvents: true, // hover a line to see who uses whom and how often
      nodeReducer, edgeReducer,
      defaultDrawNodeLabel: (ctx, d, s) => drawLabel(ctx, d, s, false),
      defaultDrawNodeHover: drawHover,
      stagePadding: 40,
      allowInvalidContainer: true, // the view is hidden while the focus view is shown
    });
    window.__cmOverview = { renderer, graph }; // handy for debugging in the browser console
    renderer.on("enterNode", ({ node }) => { hovered = node; lit = neighbours(node); syncEdges(); renderer.scheduleRefresh({ skipIndexation: true }); showTip(node); });
    renderer.on("leaveNode", () => { hovered = null; lit = selected ? neighbours(selected) : new Set(); syncEdges(); renderer.scheduleRefresh({ skipIndexation: true }); hideTip(); });
    renderer.on("enterEdge", ({ edge, event }) => { hoveredEdge = edge; renderer.scheduleRefresh({ skipIndexation: true }); showEdgeTip(edge, event); container.style.cursor = "pointer"; });
    renderer.on("leaveEdge", () => { hoveredEdge = null; renderer.scheduleRefresh({ skipIndexation: true }); hideTip(); container.style.cursor = ""; });
    renderer.on("clickNode", ({ node }) => {
      select(node, true);
      // a ring + pixel bits from the exact rim of the clicked dot, in its colour (after the redraw: the dot grew)
      requestAnimationFrame(() => {
        const d = renderer.getNodeDisplayData(node);
        if (!d || !window.cmFx) return;
        const vp = renderer.framedGraphToViewport(d), r = container.getBoundingClientRect();
        window.cmFx.pop(r.left + vp.x, r.top + vp.y, renderer.scaleSize(d.size), d.fillColor || d.color);
      });
    });
    renderer.on("doubleClickNode", (e) => { e.preventSigmaDefault(); onOpen(graph.getNodeAttribute(e.node, "id")); });
    renderer.on("clickStage", () => { if (selected) { selected = null; lit = new Set(); syncEdges(); renderer.refresh({ skipIndexation: true }); deps.onDeselect(); updateStatus(); } });
    renderer.getCamera().on("updated", hideTip);
    buildSidebar();
    updateStatus();
    if (saved && !saved.exact && known >= data.nodes.length * 0.9) saveLayout();   // kept the old arrangement
    else if (!saved || !saved.exact) relayout();
  }
  const ASSETS = new Set(["prefab", "scene", "asset", "controller", "anim"]);
  // put in the drawn graph exactly the lines that can show for the current focus / "Dây" option
  function syncEdges() {
    if (!all) return;
    const want = opt.edges === "all" ? "all" : (hovered || selected || null);
    if (want === shownFor) return;
    shownFor = want;
    const add = (k) => { if (!graph.hasEdge(k)) graph.addDirectedEdgeWithKey(k, all.source(k), all.target(k), { ...all.getEdgeAttributes(k) }); };
    if (want === "all") { all.forEachEdge(add); return; }
    // clear all at once: Sigma re-reads the whole map for every single dropped line (a hub has ~2000)
    if (graph.size) graph.clearEdges();
    hoveredEdge = null;
    if (want) all.forEachEdge(want, add);
  }

  /* ---------- layout ---------- */
  function relayout() {
    if (!graph) return;
    stopLayout();
    const settings = { ...forceAtlas2.inferSettings(graph), barnesHutOptimize: true, linLogMode: true,
                       scalingRatio: 10, gravity: 0.08, slowDown: 3, strongGravityMode: true, adjustSizes: false };
    // on a bare copy of the graph: Sigma re-reads every dot and line on each change of the graph it draws, so
    // copying positions twice a second instead of every layout step keeps the page responsive meanwhile
    layoutGraph = new Graph({ type: "directed", multi: false, allowSelfLoops: false });
    graph.forEachNode((k, a) => layoutGraph.addNode(k, { x: a.x, y: a.y, size: a.size }));
    all.forEachEdge((k, a, s, t) => layoutGraph.addDirectedEdge(s, t, { w: a.w, wu: a.wu }));
    fa2 = new FA2Layout(layoutGraph, { settings, getEdgeWeight: (e, a) => Math.log2(1 + a.w + 0.25 * a.wu) });
    fa2.start();
    layoutCopy = setInterval(copyLayout, 500);
    const loading = document.getElementById("loading");
    loading.hidden = false;
    loading.textContent = "Đang xếp bố cục… (bấm để dừng)";
    loading.onclick = () => finishLayout();
    layoutTimer = setTimeout(finishLayout, LAYOUT_MS);
  }
  function copyLayout() {
    if (!layoutGraph) return;
    graph.updateEachNodeAttributes((k, a) => { const p = layoutGraph.getNodeAttributes(k); a.x = p.x; a.y = p.y; return a; }, { attributes: ["x", "y"] });
  }
  function stopLayout() {
    clearTimeout(layoutTimer);
    clearInterval(layoutCopy);
    if (fa2) { fa2.kill(); fa2 = null; }
    if (layoutGraph) { copyLayout(); layoutGraph = null; }
  }
  function saveLayout() {
    const pos = { byId: {} };
    graph.forEachNode((k, a) => { pos.byId[a.id] = [Math.round(a.x * 10) / 10, Math.round(a.y * 10) / 10]; });
    // keep only this map's layout in storage
    Object.keys(localStorage).filter((k) => k.startsWith("cm.layout.")).forEach((k) => localStorage.removeItem(k));
    try { store(layoutKey(), pos); } catch { /* storage full: layout runs again next time */ }
  }
  function finishLayout() {
    stopLayout();
    const loading = document.getElementById("loading");
    loading.hidden = true; loading.onclick = null;
    saveLayout();
    renderer.refresh();
    renderer.getCamera().animatedReset({ duration: 400 });
  }

  /* ---------- selection ---------- */
  function select(key, fromClick) {
    selected = key;
    lit = neighbours(key);
    syncEdges();
    renderer.refresh({ skipIndexation: true });
    updateStatus();
    if (fromClick) onSelect(graph.getNodeAttribute(key, "id"));
  }
  // The dot that stands for a node: itself (class / asset), else the class that holds it (a method, field, nested
  // class…). owner = the node's "c" when known; otherwise the holder is read off the id ("M:Ns.Foo.Bar(int)" → Ns.Foo).
  function locate(id, owner) {
    if (!graph) return null;
    for (const cand of [id, owner]) if (cand && keyOf.has(cand)) return keyOf.get(cand);
    let rest = (owner || id || "").replace(/^[A-Z]:/, "").replace(/\(.*$/, "");
    for (let i = rest.lastIndexOf("."); i > 0; i = rest.lastIndexOf(".")) {
      rest = rest.slice(0, i);
      const k = keyOf.get("T:" + rest);
      if (k) return k;
    }
    return null;
  }
  function reveal(key) {   // a dot hidden by the sidebar filters is shown again
    const a = graph.getNodeAttributes(key);
    if (isHidden(a)) { opt.hiddenGroups.delete(a.grp); opt.hiddenKinds.delete(a.k); if (a.editor) opt.hideEditor = false; saveOpt(); buildSidebar(); }
  }
  // Search → fly the camera onto the dot (zoomed in, not framing all its links), then a ring pops from its rim.
  function jumpTo(id, owner) {
    const key = locate(id, owner);
    if (!key) return false;
    reveal(key);
    select(key, false);
    const d = renderer.getNodeDisplayData(key);
    if (!d) return true;
    const cam = renderer.getCamera();
    const ratio = Math.min(cam.getState().ratio, 0.14);
    const done = cam.animate({ x: d.x, y: d.y, ratio }, { duration: 700, easing: "cubicInOut" });
    const pop = () => {
      const dd = renderer.getNodeDisplayData(key);
      if (!dd || !window.cmFx || selected !== key) return;
      const vp = renderer.framedGraphToViewport(dd), r = container.getBoundingClientRect();
      window.cmFx.pop(r.left + vp.x, r.top + vp.y, renderer.scaleSize(dd.size), dd.fillColor || dd.color);
    };
    if (done && done.then) done.then(pop); else setTimeout(pop, 720);
    return true;
  }
  function selectById(id) {
    const key = locate(id);
    if (!key) return false;
    reveal(key);
    select(key, false);
    // Frame the node and everything it is wired to (not just the node).
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const k of [key, ...lit]) {
      const d = renderer.getNodeDisplayData(k);
      if (!d || d.hidden) continue;
      x0 = Math.min(x0, d.x); y0 = Math.min(y0, d.y); x1 = Math.max(x1, d.x); y1 = Math.max(y1, d.y);
    }
    if (x0 !== Infinity) {
      const ratio = Math.min(1.1, Math.max(0.08, Math.max(x1 - x0, y1 - y0) * 1.25));
      renderer.getCamera().animate({ x: (x0 + x1) / 2, y: (y0 + y1) / 2, ratio }, { duration: 600 });
    }
    return true;
  }

  /* ---------- tooltip / status ---------- */
  const tip = document.getElementById("hover");
  function showTip(key) {
    const a = graph.getNodeAttributes(key);
    const d = renderer.getNodeDisplayData(key);
    const vp = renderer.framedGraphToViewport(d);
    const g = data.groups[a.grp];
    tip.innerHTML = `<div><b>${esc(a.label)}</b> <span class="muted">${esc(kindVi[a.k] || a.k)}${a.members ? ` · ${a.members} thành viên` : ""}</span></div>`
      + `<div class="muted">${g ? esc(groupName(g.key)) + " · " : ""}${a.deg ? `${a.deg} chỗ dùng` : "chưa thấy ai dùng"} · ${lit.size} nút nối</div>`
      + `<div class="f">${esc(a.f)}</div>`;
    tip.style.left = Math.min(vp.x + 16, container.clientWidth - 320) + "px";
    tip.style.top = vp.y + 14 + "px";
    tip.style.maxWidth = ""; // the focus view may have narrowed the shared card
    tip.hidden = false;
  }
  function showEdgeTip(edge, ev) {
    const a = graph.getEdgeAttributes(edge);
    const name = (k) => esc(graph.getNodeAttribute(k, "label"));
    const kinds = (a.kinds || "").split(",").filter((k) => k && (opt.uses || k !== "uses")).map((k) => esc(edgeVi?.[k] || k));
    const n = a.w + (opt.uses ? a.wu : 0);
    tip.innerHTML = `<div><b>${name(graph.source(edge))}</b> <span class="muted">dùng</span> <b>${name(graph.target(edge))}</b></div>`
      + `<div class="muted">${n.toLocaleString("vi-VN")} chỗ${kinds.length ? " · " + kinds.join(", ") : ""}</div>`;
    tip.style.left = Math.min(ev.x + 16, container.clientWidth - 320) + "px";
    tip.style.top = ev.y + 14 + "px";
    tip.style.maxWidth = ""; // the focus view may have narrowed the shared card
    tip.hidden = false;
  }
  function hideTip() { tip.hidden = true; }
  function updateStatus() {
    if (!graph) return;
    let nodes = 0, edges = 0;
    graph.forEachNode((k, a) => { if (!isHidden(a)) nodes++; });
    all.forEachEdge((e, a, s, t) => { if (edgeVisible(a) && !isHidden(graph.getNodeAttributes(s)) && !isHidden(graph.getNodeAttributes(t))) edges++; });
    const sel = selected ? ` · đang chọn <b>${esc(graph.getNodeAttribute(selected, "label"))}</b> (${lit.size} nút nối)` : "";
    setStatus(`<span><b>${nodes.toLocaleString("vi-VN")}</b> class / asset</span><span><b>${edges.toLocaleString("vi-VN")}</b> dây</span>`
      + `<span><i class="dot" style="background:${theme.edgeIn}"></i> dùng nó &nbsp; <i class="dot" style="background:${theme.edgeOut}"></i> nó dùng</span><span>${sel}</span>`);
  }

  /* ---------- sidebar ---------- */
  function saveOpt() {
    store("ov.colorBy", opt.colorBy); store("ov.edges", opt.edges); store("ov.edgeStyle", opt.edgeStyle); store("ov.uses", opt.uses); store("ov.hideEditor", opt.hideEditor);
    store("ov.hiddenGroups", [...opt.hiddenGroups]); store("ov.hiddenKinds", [...opt.hiddenKinds]);
  }
  function changed() {
    saveOpt();
    if (selected) lit = neighbours(selected);
    syncEdges();
    renderer.refresh({ skipIndexation: true });
    buildSidebar();
    updateStatus();
  }
  function buildSidebar() {
    const counts = {}, gcounts = {};
    graph.forEachNode((k, a) => { counts[a.k] = (counts[a.k] || 0) + 1; gcounts[a.grp] = (gcounts[a.grp] || 0) + 1; });
    const kl = document.getElementById("kindList");
    kl.innerHTML = KINDS.filter((k) => counts[k]).map((k) => `<button class="li${opt.hiddenKinds.has(k) ? " off" : ""}" data-k="${k}">`
      + `<i class="sw" style="background:${kindColors[k]};color:${kindColors[k]}"></i><span class="nm">${esc(KIND_LABEL[k])}</span><span class="n">${counts[k].toLocaleString("vi-VN")}</span></button>`).join("")
      + `<label class="check"><input type="checkbox" id="ovEditor"${opt.hideEditor ? " checked" : ""}> Ẩn script Editor</label>`;
    kl.querySelectorAll("[data-k]").forEach((b) => b.onclick = () => {
      const k = b.dataset.k;
      opt.hiddenKinds.has(k) ? opt.hiddenKinds.delete(k) : opt.hiddenKinds.add(k);
      changed();
    });
    document.getElementById("ovEditor").onchange = (e) => { opt.hideEditor = e.target.checked; changed(); };
    const gl = document.getElementById("groupList");
    gl.innerHTML = data.groups.map((g, i) => `<div class="li${opt.hiddenGroups.has(i) ? " off" : ""}" data-g="${i}" title="${esc(g.key)}">`
      + `<i class="sw" style="background:${groupColors[i]};color:${groupColors[i]}"></i>${groupHtml(g.key)}`
      + `<button class="only" data-only="${i}" title="Chỉ hiện feature này"><i class="ic ic-eye">chỉ</i><span class="only-t">Chỉ hiện</span></button>`
      + `<span class="n">${(gcounts[i] || 0).toLocaleString("vi-VN")}</span></div>`).join("");
    gl.querySelectorAll("[data-g]").forEach((el) => el.onclick = (e) => {
      const i = +el.dataset.g;
      if (e.target.closest("[data-only]")) {
        opt.hiddenGroups = new Set(data.groups.map((_, j) => j).filter((j) => j !== i));
      } else if (opt.hiddenGroups.has(i)) opt.hiddenGroups.delete(i); else opt.hiddenGroups.add(i);
      changed();
    });
    for (const [sel, val] of [["#colorSeg", opt.colorBy], ["#edgeSeg", opt.edges], ["#edgeStyleSeg", opt.edgeStyle]])
      document.querySelectorAll(`${sel} button`).forEach((b) => b.classList.toggle("on", b.dataset.v === val));
    document.getElementById("ovUses").checked = opt.uses;
    buildBlock(counts, gcounts);
  }

  /* ---------- block look left panel ("kiểu B", 17/12): view tiles, a bag of kinds, a folder bar, tool buttons ---------- */
  // pixel icons, 16 × 16, our own drawings; colours follow the block look's kind colours (code green, data gold, Unity purple)
  const PX16 = (d) => `<svg viewBox="0 0 16 16" shape-rendering="crispEdges">${d}</svg>`;
  const KIND_ICON = {
    class: PX16('<path fill="#1e1e1e" d="M1 3h14v12H1z"/><path fill="#3f9a3a" d="M2 5h12v9H2z"/><path fill="#6dbb44" d="M2 4h12v1H2z"/><path fill="#2f7a2c" d="M11 5h3v9h-3z"/>'),
    interface: PX16('<path fill="#1e1e1e" d="M2 2h12v12H2z"/><path fill="#6dbb44" d="M3 3h10v10H3z"/><path fill="#1e1e1e" d="M6 6h4v4H6z"/>'),
    struct: PX16('<path fill="#1e1e1e" d="M1 3h14v10H1z"/><path fill="#5fa83a" d="M2 4h6v4H2zM9 4h5v4H9zM2 9h3v3H2zM6 9h8v3H6z"/>'),
    enum: PX16('<path fill="#1e1e1e" d="M2 2h12v12H2z"/><path fill="#f2b632" d="M3 3h10v10H3z"/><path fill="#1e1e1e" d="M5 5h6v1H5zM5 8h6v1H5zM5 11h4v1H5z"/>'),
    delegate: PX16('<path fill="#1e1e1e" d="M1 6h8V2l6 6-6 6v-4H1z"/><path fill="#c4bfb2" d="M2 7h8V5l3 3-3 3V9H2z"/>'),
    prefab: PX16('<path fill="#1e1e1e" d="M1 4h14v10H1z"/><path fill="#8a4cc6" d="M2 5h12v8H2z"/><path fill="#b48ae0" d="M2 5h12v2H2z"/><path fill="#1e1e1e" d="M7 5h2v8H7z"/><path fill="#f2b632" d="M7 7h2v2H7z"/>'),
    scene: PX16('<path fill="#1e1e1e" d="M1 2h14v12H1z"/><path fill="#8ccbf2" d="M2 3h12v6H2z"/><path fill="#8a4cc6" d="M2 9l4-4 3 3 2-2 3 3v4H2z"/><path fill="#ffe08a" d="M11 4h2v2h-2z"/>'),
    asset: PX16('<path fill="#1e1e1e" d="M4 2h8l3 4-7 9-7-9z"/><path fill="#b77cf0" d="M5 3h6l2 3-5 7-5-7z"/><path fill="#e2c8ff" d="M5 3h3v3H3z"/>'),
    controller: PX16('<path fill="#1e1e1e" d="M6 1h4v2h2l1 1v2h2v4h-2v2l-1 1h-2v2H6v-2H4l-1-1v-2H1V6h2V4l1-1h2z"/><path fill="#8a4cc6" d="M7 2h2v2h2v2h2v4h-2v2H9v2H7v-2H5v-2H3V6h2V4h2z"/><path fill="#1e1e1e" d="M7 7h2v2H7z"/>'),
    anim: PX16('<path fill="#1e1e1e" d="M1 3h14v10H1z"/><path fill="#8a4cc6" d="M4 4h8v8H4z"/><path fill="#f4f1e8" d="M2 4h1v1H2zM2 7h1v1H2zM2 10h1v1H2zM13 4h1v1h-1zM13 7h1v1h-1zM13 10h1v1h-1z"/><path fill="#f2b632" d="M7 6l3 2-3 2z"/>'),
  };
  const CODE_KINDS = new Set(["class", "interface", "struct", "enum", "delegate"]);
  const SVG = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="square" stroke-linejoin="round">${d}</svg>`;
  const TOOL_CURVE = SVG('<path d="M4 18C8 4 16 4 20 18"/>'), TOOL_LINE = SVG('<path d="M4 18L20 6"/>');
  const BAG_SHOWN = 8;           // folder tags shown before "+ N thư mục"
  let bagMore = false, kindAt = null, grpAt = null;
  const short = (n) => (n >= 1000 ? (Math.round(n / 100) / 10).toLocaleString("vi-VN") + "k" : String(n));
  function grpLabel(key) {       // a folder tag: last folder only ("X · khác" = the smaller folders of X)
    if (key === "Khác") return "Còn lại";
    const k = groupName(key);
    if (k.endsWith("/…")) return k.slice(0, -2).split("/").pop() + " · khác";
    return k.split("/").pop();
  }
  function kindBar(counts) {
    const k = kindAt;
    return k ? `<b>${esc(KIND_LABEL[k])}</b><span>${(counts[k] || 0).toLocaleString("vi-VN")} · ${opt.hiddenKinds.has(k) ? "đang ẩn" : "đang hiện"}</span>`
      : `<span class="bx-hint">Rê chuột vào ô để xem tên · bấm để ẩn / hiện</span>`;
  }
  function grpBar(gcounts) {
    const i = grpAt;
    if (i == null || !data.groups[i]) return `<span class="bx-hint">Khối càng dài = thư mục càng nhiều code · bấm để ẩn / hiện</span>`;
    return `<i class="bx-sq" style="background:${groupColors[i]}"></i><b title="${esc(data.groups[i].key)}">${esc(grpLabel(data.groups[i].key))}</b>`
      + `<span>${(gcounts[i] || 0).toLocaleString("vi-VN")}</span><button class="bx-only" data-only="${i}" title="Ẩn mọi thư mục khác">Chỉ hiện</button>`;
  }
  function buildBlock(counts, gcounts) {
    const kb = document.getElementById("bxKinds"), gb = document.getElementById("bxGroups");
    if (!kb || !gb) return;
    const slot = (k) => `<button class="bx-slot${opt.hiddenKinds.has(k) ? " off" : ""}" data-k="${k}" aria-label="${esc(KIND_LABEL[k])}">`
      + `${KIND_ICON[k] || ""}<small>${short(counts[k])}</small></button>`;
    const present = KINDS.filter((k) => counts[k]);
    const row = (ks) => ks.length ? `<div class="bx-inv">${ks.map(slot).join("")}${"<i></i>".repeat((5 - ks.length % 5) % 5)}</div>` : "";
    kb.innerHTML = `<div class="bx-row">Code</div>${row(present.filter((k) => CODE_KINDS.has(k)))}`
      + `<div class="bx-row">Unity</div>${row(present.filter((k) => !CODE_KINDS.has(k)))}`
      + `<div class="bx-name" id="bxKindName">${kindBar(counts)}</div>`
      + `<button class="bx-switch${opt.hideEditor ? " on" : ""}" id="bxEditor" role="switch" aria-checked="${opt.hideEditor}"><i></i>Ẩn code chỉ dùng trong Editor</button>`;
    kb.querySelectorAll("[data-k]").forEach((b) => {
      b.onclick = () => { const k = b.dataset.k; opt.hiddenKinds.has(k) ? opt.hiddenKinds.delete(k) : opt.hiddenKinds.add(k); kindAt = k; changed(); };
      b.onmouseenter = b.onfocus = () => { kindAt = b.dataset.k; document.getElementById("bxKindName").innerHTML = kindBar(counts); };
    });
    document.getElementById("bxEditor").onclick = () => { opt.hideEditor = !opt.hideEditor; changed(); };
    // the folder bar: one block per folder, as long as its share of the map (at least a sliver)
    const total = data.groups.reduce((a, g, i) => a + (gcounts[i] || 0), 0) || 1;
    const order = data.groups.map((g, i) => i).filter((i) => gcounts[i]);
    const tags = bagMore ? order : order.slice(0, BAG_SHOWN);
    gb.innerHTML = `<div class="bx-bar">${order.map((i) => `<span class="${opt.hiddenGroups.has(i) ? "off" : ""}" data-g="${i}" `
        + `style="flex:${Math.max(gcounts[i] / total, 0.006)};background:${groupColors[i]}"></span>`).join("")}</div>`
      + `<div class="bx-name" id="bxGrpName">${grpBar(gcounts)}</div>`
      + `<div class="bx-tags">${tags.map((i) => `<button class="bx-tag${opt.hiddenGroups.has(i) ? " off" : ""}" data-g="${i}" title="${esc(data.groups[i].key)}">`
        + `<i class="bx-sq" style="background:${groupColors[i]}"></i><span>${esc(grpLabel(data.groups[i].key))}</span><em>${short(gcounts[i])}</em></button>`).join("")}</div>`
      + (order.length > BAG_SHOWN ? `<button class="bx-more" id="bxMore">${bagMore ? "Thu gọn ▴" : `+ ${order.length - BAG_SHOWN} thư mục nữa ▾`}</button>` : "");
    gb.querySelectorAll("[data-g]").forEach((el) => {
      el.onclick = () => { const i = +el.dataset.g; opt.hiddenGroups.has(i) ? opt.hiddenGroups.delete(i) : opt.hiddenGroups.add(i); grpAt = i; changed(); };
      el.onmouseenter = () => { grpAt = +el.dataset.g; document.getElementById("bxGrpName").innerHTML = grpBar(gcounts); gb.querySelectorAll(".bx-bar span").forEach((s) => s.classList.toggle("hl", +s.dataset.g === grpAt)); };
    });
    gb.querySelector("#bxGrpName").onclick = (e) => {
      const b = e.target.closest("[data-only]");
      if (!b) return;
      const i = +b.dataset.only;
      opt.hiddenGroups = new Set(data.groups.map((_, j) => j).filter((j) => j !== i));
      changed();
    };
    const more = document.getElementById("bxMore");
    if (more) more.onclick = () => { bagMore = !bagMore; buildBlock(counts, gcounts); };
    syncBlockControls();
  }
  function syncBlockControls() {    // tiles and tools show the saved options (also before the map has loaded)
    document.querySelectorAll("#bxPanel .bx-tiles").forEach((t) => {
      const val = opt[t.dataset.opt];
      t.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === val));
    });
    const curve = opt.edgeStyle === "curve";
    document.querySelector("#bxCurve b").innerHTML = curve ? TOOL_CURVE : TOOL_LINE;
    document.querySelector("#bxCurve span").textContent = curve ? "Dây cong" : "Dây thẳng";
    document.getElementById("bxUses").classList.toggle("on", opt.uses);
  }
  document.querySelectorAll("#colorSeg button").forEach((b) => b.addEventListener("click", () => { opt.colorBy = b.dataset.v; changed(); }));
  document.querySelectorAll("#edgeSeg button").forEach((b) => b.addEventListener("click", () => { opt.edges = b.dataset.v; changed(); }));
  document.querySelectorAll("#edgeStyleSeg button").forEach((b) => b.addEventListener("click", () => { opt.edgeStyle = b.dataset.v; changed(); renderer?.refresh(); })); // full refresh: edges switch WebGL program
  document.getElementById("ovUses").addEventListener("change", (e) => { opt.uses = e.target.checked; changed(); });
  document.getElementById("grpAll").addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); opt.hiddenGroups.clear(); changed(); });
  function relayoutFresh() {
    const pos = seedPositions();
    graph.forEachNode((k) => graph.mergeNodeAttributes(k, { x: pos[k][0], y: pos[k][1] }));
    relayout();
  }
  document.getElementById("relayoutBtn").addEventListener("click", relayoutFresh);
  // block look panel: the same options
  document.querySelectorAll("#bxPanel .bx-tiles button").forEach((b) => b.addEventListener("click", () => {
    opt[b.closest(".bx-tiles").dataset.opt] = b.dataset.v; changed();
  }));
  const stop = (f) => (e) => { e.stopPropagation(); f(); };      // buttons in a card's title bar: not a fold click
  document.getElementById("bxKindAll").addEventListener("click", stop(() => { opt.hiddenKinds.clear(); changed(); }));
  document.getElementById("bxGrpAll").addEventListener("click", stop(() => { opt.hiddenGroups.clear(); changed(); }));
  document.getElementById("bxCurve").addEventListener("click", () => { opt.edgeStyle = opt.edgeStyle === "curve" ? "straight" : "curve"; changed(); renderer?.refresh(); });
  document.getElementById("bxUses").addEventListener("click", () => { opt.uses = !opt.uses; changed(); });
  document.getElementById("bxRelayout").addEventListener("click", () => { if (graph) relayoutFresh(); });
  syncBlockControls();

  return {
    init,
    ready: () => !!renderer,
    show() { if (renderer) { renderer.resize(); renderer.refresh(stale ? undefined : { skipIndexation: true }); stale = false; updateStatus(); } },
    // cheap redraw while a panel edge is being dragged (show() re-indexes every node and edge)
    resize() { if (renderer) { renderer.resize(); renderer.refresh({ skipIndexation: true }); } },
    has: (id) => keyOf.has(id),
    selectById,
    jumpTo,
    clearSelection() { if (renderer && selected) { selected = null; lit = new Set(); syncEdges(); renderer.refresh({ skipIndexation: true }); updateStatus(); } },
    setTheme() {
      if (!renderer) return;
      readTheme(); buildSidebar();
      if (container.offsetWidth) updateStatus();   // hidden (focus view shown): its own status line stays
      if (container.offsetWidth) renderer.refresh(); else stale = true; // hidden: show() refreshes later
    },
    // left panel legend: light up one kind ("type" = classes, "asset" = Unity assets), null = back to normal
    highlightCat(c) {
      if (!renderer || litCat === (c || null)) return;
      litCat = c === "type" || c === "asset" ? c : null;
      renderer.refresh({ skipIndexation: true });
    },
    zoom(dir) { const c = renderer?.getCamera(); if (c) dir > 0 ? c.animatedZoom({ duration: 250 }) : c.animatedUnzoom({ duration: 250 }); },
    fit() { renderer?.getCamera().animatedReset({ duration: 300 }); },
  };
}
