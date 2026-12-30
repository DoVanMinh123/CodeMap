"use strict";
/* Mực — the app's helper (block look only; our own pixel character: a coral ink pot with a quill).
   Sleeps in a free corner of the page (never over dots, buttons or text). Click → wakes up, asks what you need in a
   game-style dialog box. The question is matched against what the app knows (assistant-kb.js); only when that is
   unsure the machine's AI picks the feature (/api/assist). Then Mực says a natural line, walks to the thing, clicks
   it for real (or points at it), explains, asks if there is anything else; "no" → walks home and sleeps again.
   Questions about the code itself go to the Hỏi AI tab (filled in, sent on your OK).
   Effects off / reduced motion: no walking (Mực hops straight there), text shows at once. Off in Hướng dẫn. */
(function () {
  const $ = (s) => document.querySelector(s);
  const KB = window.CM_KB || [];
  const BY = Object.fromEntries(KB.map((e) => [e.id, e]));
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const isBlock = () => document.documentElement.dataset.style === "block";
  const wanted = () => isBlock() && localStorage.getItem("cm.buddy") !== "off";
  const moving = () => (window.cmFx ? window.cmFx.enabled() : localStorage.getItem("cm.fx") !== "off" && !reduce.matches);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const pick = (a) => a[Math.floor(Math.random() * a.length)];
  const vis = (el) => !!el && el.isConnected && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";

  /* ---------- the sprite: 24×24 cells, 3 px each ---------- */
  const S = 3, G = 24, SIZE = G * S, OUT = "#1e1e1e", W = "#ffffff";
  const C = { hi: "#ff8a73", body: "#f2553f", dark: "#b8352a", glass: "#ffe1d6", label: "#fff3c9", l1: "#1fa39b", l2: "#b8352a",
    q1: "#3cc4b6", q2: "#c8f3ec", cheek: "#ffc0b0" };
  function drawSprite(ctx, o) {   // o: { mode: sleep|wake|idle|walk|think|talk, t, step, blink, talk, arm, wave, face }
    ctx.save();
    if (o.face < 0) { ctx.translate(SIZE, 0); ctx.scale(-1, 1); }
    const p = (x, y, c) => { ctx.fillStyle = c; ctx.fillRect(Math.round(x) * S, Math.round(y) * S, S, S); };
    const rect = (x, y, w, h, c) => { for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) p(x + i, y + j, c); };
    const sl = o.mode === "sleep", t = o.t;
    const b = sl ? 1 + Math.round((Math.sin(t * 2.2) + 1) / 2) : o.mode === "walk" ? o.step % 2
      : o.mode === "wake" ? -Math.round(Math.max(0, Math.sin(t * 9)) * 2) : 0;
    const y0 = 4 + b;
    // glass neck, cork rim
    rect(7, y0 + 2, 8, 1, OUT); rect(8, y0 + 3, 6, 3, C.glass);
    for (let y = 3; y <= 5; y++) { p(7, y0 + y, OUT); p(14, y0 + y, OUT); }
    p(9, y0 + 3, W); p(9, y0 + 4, W);
    // body
    for (let y = 0; y < 11; y++) for (let x = 0; x < 14; x++) {
      if ((x < 2 || x > 11) && (y === 0 || y === 10)) continue;
      if ((x === 0 || x === 13) && (y < 2 || y > 8)) continue;
      const e = x === 0 || x === 13 || y === 10 || y === 0 || ((x === 1 || x === 12) && (y === 1 || y === 9));
      p(4 + x, y0 + 6 + y, e ? OUT : y < 2 ? C.hi : y < 8 ? C.body : C.dark);
    }
    p(6, y0 + 8, W); p(6, y0 + 9, W); p(7, y0 + 8, C.hi);
    // label </>
    rect(5, y0 + 12, 12, 3, C.label); rect(5, y0 + 11, 12, 1, OUT); rect(5, y0 + 15, 12, 1, OUT);
    p(8, y0 + 13, C.l1); p(9, y0 + 12, C.l1); p(9, y0 + 14, C.l1); p(10, y0 + 14, C.l2); p(11, y0 + 13, C.l2); p(12, y0 + 12, C.l2);
    p(13, y0 + 12, C.l1); p(14, y0 + 13, C.l1); p(13, y0 + 14, C.l1);
    // quill (sways; droops asleep)
    const sw = sl ? -1 : Math.round(Math.sin(t * 2.5));
    for (let i = 0; i < 7; i++) {
      const x = 13 + i * 0.7 + sw * (i / 7), y = y0 + 2 - i;
      p(x, y, i < 1 ? OUT : C.q1); p(x + 1, y, i < 1 ? OUT : C.q2); if (i > 1 && i < 6) p(x - 1, y, C.q1);
    }
    // eyes
    const up = o.mode === "think" ? -1 : 0;
    if (sl || o.blink) { p(7, y0 + 9, OUT); p(8, y0 + 9, OUT); p(13, y0 + 9, OUT); p(14, y0 + 9, OUT); }
    else for (const x of [7, 13]) { p(x, y0 + 8 + up, OUT); p(x + 1, y0 + 8 + up, OUT); p(x, y0 + 9 + up, OUT); p(x + 1, y0 + 9 + up, OUT); p(x, y0 + 8 + up, W); }
    if (!sl) {
      if (o.talk > 0 && Math.floor(t * 9) % 2) { p(10, y0 + 10, OUT); p(11, y0 + 10, OUT); p(10, y0 + 11, "#d63f2e"); p(11, y0 + 11, OUT); }
      else { p(10, y0 + 10, OUT); p(11, y0 + 10, OUT); }
      p(6, y0 + 10, C.cheek); p(16, y0 + 10, C.cheek);
      // legs
      [[7, 0], [14, 1]].forEach(([x, ph]) => {
        const u = o.mode === "walk" && o.step % 2 === ph ? 1 : 0;
        p(x, y0 + 17 - u, OUT); p(x, y0 + 18 - u, OUT); if (!u) p(x + 1, y0 + 18, OUT);
      });
      // arms: left always down; right reaches up to press / waves goodbye
      p(3, y0 + 11, OUT); p(2, y0 + 12, OUT);
      const a = o.wave ? (Math.floor(t * 6) % 2 ? 2 : 1) : o.arm;
      if (a > 0) { p(18, y0 + 10, OUT); p(19, y0 + 10 - a, OUT); p(20, y0 + 9 - a, OUT); p(20, y0 + 8 - a, C.body); }
      else { p(18, y0 + 11, OUT); p(19, y0 + 12, OUT); }
    }
    if (o.mode === "wake" && t < 0.9) { ctx.fillStyle = "#d63f2e"; ctx.fillRect(20 * S, (y0 - 5) * S, S, S * 3); ctx.fillRect(20 * S, (y0 - 1) * S, S, S); }
    if (o.mode === "think") {
      ctx.fillStyle = OUT;
      for (let i = 0; i < 3; i++) if (Math.floor(t * 3) % 4 > i) ctx.fillRect((17 + i * 2) * S, (y0 - 3) * S, S, S);
    }
    if (sl) {
      const k = (t * 0.6) % 1;
      ctx.globalAlpha = 1 - k; ctx.fillStyle = OUT;
      const zx = (19 + k * 2) * S, zy = (y0 + 3 - k * 5) * S;
      ctx.fillRect(zx, zy, 7, 2); ctx.fillRect(zx + 4, zy + 2, 2, 2); ctx.fillRect(zx + 2, zy + 4, 2, 2); ctx.fillRect(zx, zy + 6, 7, 2);
      ctx.globalAlpha = 1;
    }
    ctx.restore();
  }

  /* ---------- page pieces ---------- */
  const cv = document.createElement("canvas");
  cv.id = "buddy"; cv.width = cv.height = SIZE;
  cv.title = "Mực, trợ lý của CodeMap: bấm để hỏi";
  cv.setAttribute("role", "button"); cv.setAttribute("aria-label", "Mực, trợ lý của CodeMap: bấm để hỏi"); cv.tabIndex = 0;
  document.body.appendChild(cv);
  const g = cv.getContext("2d");
  const st = { mode: "sleep", t: 0, step: 0, blink: 0, talk: 0, arm: 0, wave: false, face: 1 };
  const pos = { x: -999, y: -999 };
  let home = null, busy = false, dlg = null, ptx = null;
  const place = () => { cv.style.left = Math.round(pos.x) + "px"; cv.style.top = Math.round(pos.y) + "px"; };
  // The conversation running now. Esc / ✕ / Mực switched off set run.stop: every step checks it after each wait and
  // stops (STOP), then that conversation's own finally walks Mực home — so two conversations never run at once.
  const STOP = new Error("Mực: dừng");
  let run = null;
  const pending = new Set();        // ends the open waits (choices, the question box, pauses) when stopping
  const chk = () => { if (run && run.stop && !run.ending) throw STOP; };
  async function pause(ms) { await wait(ms); chk(); }
  function cancel(talk) {
    if (!run || run.stop) return;
    run.stop = true; run.byeTalk = talk; skip = null;
    for (const f of [...pending]) f();
    pending.clear();
  }
  // keys belong to Mực's box only while the focus is not in one of the page's own fields
  let mine = null;                   // a page field Mực focused itself to show it (the search box): its keys stay Mực's
  const ownKeys = () => { const a = document.activeElement; return !a || a === document.body || a === cv || !!dlg?.contains(a); };
  const listKeys = () => ownKeys() || (!!mine && document.activeElement === mine);   // ↑ ↓ Enter of Mực's own list

  /* ---------- where to sleep: a free corner, nothing under it ---------- */
  function dots() {          // screen circles of the map's dots / boxes of the focus graph's nodes
    const out = [];
    const sig = document.getElementById("sigma"), ov = window.__cmOverview, fc = window.__cmFocus;
    if (sig && !sig.hidden && sig.offsetWidth && ov?.renderer) {
      const sr = sig.getBoundingClientRect();
      ov.graph.forEachNode((k) => {
        const d = ov.renderer.getNodeDisplayData(k);
        if (!d || d.hidden) return;
        const q = ov.renderer.framedGraphToViewport(d), r = ov.renderer.scaleSize(d.size) + 6;
        out.push({ x: sr.left + q.x - r, y: sr.top + q.y - r, w: 2 * r, h: 2 * r });
      });
    } else if (fc && fc.container()?.offsetWidth && fc.elements().length) {
      const cr = fc.container().getBoundingClientRect();
      fc.nodes(":visible").forEach((n) => { const bb = n.renderedBoundingBox({ includeLabels: true }); out.push({ x: cr.left + bb.x1, y: cr.top + bb.y1, w: bb.w, h: bb.h }); });
    }
    return out;
  }
  const hit = (a, b) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
  function textRect(el) {     // the part of an element that actually has text (status line, notice…)
    if (!vis(el) || !el.textContent.trim()) return null;
    const r = document.createRange(); r.selectNodeContents(el);
    const b = r.getBoundingClientRect();
    return b.width ? { x: b.left - 4, y: b.top - 4, w: b.width + 8, h: b.height + 8 } : null;
  }
  function boxOf(el) { if (!vis(el)) return null; const b = el.getBoundingClientRect(); return { x: b.left - 6, y: b.top - 6, w: b.width + 12, h: b.height + 12 }; }
  function findHome() {
    const vw = innerWidth, vh = innerHeight, cands = [];
    const start = $("#start");
    if (start && !start.hidden) {           // start screen: beside its box, bottom of the window
      const bx = start.querySelector(".st-box")?.getBoundingClientRect();
      const y = vh - SIZE - 18;
      if (bx) { cands.push({ x: bx.right + 28, y }, { x: bx.left - SIZE - 28, y }); }
      cands.push({ x: vw - SIZE - 24, y }, { x: 18, y });
      const block = [bx && { x: bx.left - 4, y: bx.top - 4, w: bx.width + 8, h: bx.height + 8 }, boxOf($("#updCard"))].filter(Boolean);
      return best(cands, block, [], null);
    }
    const stage = $(".stage")?.getBoundingClientRect();
    if (!stage || !stage.width) return { x: vw - SIZE - 20, y: vh - SIZE - 20 };
    const stat = $("#status")?.getBoundingClientRect();
    const bottom = (stat && stat.height ? stat.top : stage.bottom) - SIZE + 6;
    cands.push({ x: stage.left + 12, y: bottom }, { x: stage.left + 12, y: stage.top + 8 },
      { x: stage.right - SIZE - 14, y: stage.top + 34 }, { x: stage.right - SIZE - 58, y: stage.bottom - SIZE - 34 },
      { x: stage.left + stage.width / 2 - SIZE / 2, y: bottom });
    const block = [boxOf($(".zoom")), textRect($("#status")), boxOf($("#notice")), boxOf($("#loading")), boxOf($("#hover")), boxOf($("#updCard")), boxOf($("#results")), boxOf($("#aiToast")),
      boxOf(document.querySelector(".modal:not([hidden]) .modal-box"))].filter(Boolean);
    return best(cands, block, dots(), stage);
  }
  // the candidate with the least under it (in order of preference); .busy = what lies under the current spot
  function best(cands, block, ds, area) {
    const cost = (c) => {
      const r = { x: c.x + 8, y: c.y + 10, w: SIZE - 16, h: SIZE - 12 };   // the drawn part of the canvas
      let s = 0;
      if (area && (r.x < area.left || r.x + r.w > area.right || r.y < area.top || r.y + r.h > area.bottom)) s += 500;
      for (const b of block) if (hit(r, b)) s += 1000;
      for (const d of ds) if (hit(r, d)) s += 30;
      return s;
    };
    let win = null, ws = Infinity;
    cands.forEach((c, i) => {
      c.x = Math.max(4, Math.min(innerWidth - SIZE - 4, c.x)); c.y = Math.max(4, Math.min(innerHeight - SIZE - 4, c.y));
      const s = cost(c) + i * 0.5;
      if (s < ws) { ws = s; win = c; }
    });
    if (win) win.here = pos.x > -900 ? cost(pos) : Infinity;
    return win;
  }
  function settle(force) {        // asleep: move to the best free corner (hop, no walk) when the current one got busy
    if (busy || !wanted()) return;
    cv.classList.toggle("on-start", !mainOpen());
    const h = findHome();
    if (!h) return;
    // forced (window / page / look changed): take the best spot; otherwise move only when something now lies under Mực
    if (!force && h.here < 30) return;
    const far = Math.hypot(h.x - pos.x, h.y - pos.y) > 24;
    home = h;
    if (far) {
      if (pos.x < -900 || !moving()) { pos.x = h.x; pos.y = h.y; place(); return; }
      cv.classList.add("bd-fade");
      setTimeout(() => { pos.x = home.x; pos.y = home.y; place(); cv.classList.remove("bd-fade"); }, 260);
    }
  }

  /* ---------- the loop: one small canvas ---------- */
  let last = performance.now(), raf = 0, slow = 0;
  function frame(now) {
    raf = 0;
    const dt = Math.min(0.1, (now - last) / 1000); last = now;
    if (!wanted()) { cv.hidden = true; if (run) cancel(false); closeBox(); return; }
    cv.hidden = false;
    const anim = moving() && !document.hidden;
    if (anim) st.t += dt;
    if (st.blink > 0) st.blink -= dt; else if (anim && st.mode !== "sleep" && Math.random() < dt * 0.45) st.blink = 0.12;
    if (st.talk > 0) st.talk -= dt;
    g.clearRect(0, 0, SIZE, SIZE);
    drawSprite(g, st);
    if (ptx) { ptx.clearRect(0, 0, 60, 60); ptx.save(); ptx.translate(-12, -6); drawSprite(ptx, { ...st, mode: st.mode === "walk" ? "idle" : st.mode, face: 1, arm: 0, wave: false }); ptx.restore(); }
    if (busy || (anim && st.mode !== "sleep")) raf = requestAnimationFrame(frame);
    else if (anim) slow = setTimeout(() => { slow = 0; if (!raf) raf = requestAnimationFrame(frame); }, 80);   // asleep: ~12 fps
  }
  const kick = () => { if (slow) { clearTimeout(slow); slow = 0; } if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); } };

  /* ---------- the dialog box (game style) ---------- */
  let skip = null;
  function box() {
    if (dlg) return dlg;
    dlg = document.createElement("div");
    dlg.className = "bd-dlg";
    dlg.setAttribute("role", "dialog"); dlg.setAttribute("aria-label", "Mực, trợ lý của CodeMap");
    dlg.innerHTML = `<div class="bd-in"><span class="bd-nm">Mực · trợ lý</span><button class="bd-x" title="Đóng (Esc)" aria-label="Đóng">✕</button>
      <canvas class="bd-pt" width="60" height="60" aria-hidden="true"></canvas><div class="bd-tx" aria-live="polite"></div><span class="bd-more" hidden>▼</span></div>`;
    document.body.appendChild(dlg);
    ptx = dlg.querySelector(".bd-pt").getContext("2d");
    dlg.addEventListener("click", (e) => { if (e.target.closest(".bd-x")) { e.stopPropagation(); cancel(true); return; } if (skip && !e.target.closest("input, li, button")) skip(); });
    return dlg;
  }
  function closeBox() { if (dlg) { dlg.remove(); dlg = null; ptx = null; } }
  let shown = null;                 // the thing Mực just showed: the box keeps off it
  function placeBox() {
    if (!dlg) return;
    const w = dlg.offsetWidth, h = dlg.offsetHeight, vw = innerWidth, vh = innerHeight;
    const fit = (x, y) => ({ x: Math.max(8, Math.min(vw - w - 8, x)), y: Math.max(8, Math.min(vh - h - 8, y)) });
    const cx = pos.x + SIZE / 2 - w / 2, cy = pos.y + SIZE / 2 - h / 2;
    const cands = [fit(cx, pos.y - h - 10), fit(cx, pos.y + SIZE + 8), fit(pos.x - w - 10, cy), fit(pos.x + SIZE + 10, cy)];
    const avoid = shown && shown.isConnected ? shown.getBoundingClientRect() : null;
    const me = { x: pos.x + 6, y: pos.y + 8, w: SIZE - 12, h: SIZE - 10 };
    const cost = (c) => {
      const r = { x: c.x, y: c.y, w, h };
      let s = hit(r, me) ? 5 : 0;
      if (avoid) { const ox = Math.max(0, Math.min(r.x + w, avoid.right) - Math.max(r.x, avoid.left)), oy = Math.max(0, Math.min(r.y + h, avoid.bottom) - Math.max(r.y, avoid.top)); s += (ox * oy) / 400; }
      return s;
    };
    const c = cands.reduce((a, b) => (cost(b) < cost(a) - 0.01 ? b : a));
    dlg.style.left = c.x + "px";
    dlg.style.top = c.y + "px";
  }
  async function say(html) {      // types the line out (click = show all); returns the text element
    chk();
    box();
    const tx = dlg.querySelector(".bd-tx"), more = dlg.querySelector(".bd-more");
    more.hidden = true;
    const plain = html.replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">");
    let done = !moving();
    skip = () => { done = true; };
    st.talk = 30; kick();
    tx.textContent = "";
    tx.setAttribute("aria-busy", "true");          // screen readers read the whole line once, not letter by letter
    placeBox();
    for (let i = 1; i <= plain.length && !done; i++) {
      tx.textContent = plain.slice(0, i);
      if (i % 4 === 0) placeBox();
      await wait(/[.,!?…:]/.test(plain[i - 1]) ? (plain.length > 160 ? 45 : 85) : plain.length > 160 ? 9 : 20);
      chk();
    }
    tx.innerHTML = html;
    tx.setAttribute("aria-busy", "false");
    st.talk = 0; skip = null;
    placeBox();
    return tx;
  }
  async function line(html, ms) {   // a line, then ▼ and a pause (click = go on)
    await say(html);
    const more = dlg.querySelector(".bd-more");
    more.hidden = false;
    await new Promise((r) => {
      const end = () => { clearTimeout(to); pending.delete(end); r(); };
      const to = setTimeout(end, ms ?? Math.min(6500, 1400 + html.length * 22));
      pending.add(end); skip = end;
    });
    skip = null;
    if (dlg) more.hidden = true;
    chk();
  }
  async function choose(opts) {    // [[value, label], …] → the chosen value (↑ ↓ Enter, mouse)
    const v = await chooseOnce(opts);
    chk();
    return v;
  }
  function chooseOnce(opts) {
    return new Promise((res) => {
      const tx = dlg.querySelector(".bd-tx");
      const ul = document.createElement("ul");
      ul.className = "bd-ch";
      tx.appendChild(ul);
      let k = 0;
      const draw = () => { ul.innerHTML = opts.map((o, i) => `<li class="${i === k ? "on" : ""}" data-i="${i}">${o[1]}</li>`).join(""); };
      draw(); placeBox();
      const key = (e) => {
        if (!ul.isConnected) return stopIt();                    // the box was closed meanwhile
        if (!listKeys() || e.isComposing) return;                // typing in the chat box, the search box…: not ours
        if (e.key === "ArrowDown" || e.key === "ArrowUp") { k = (k + (e.key === "ArrowDown" ? 1 : opts.length - 1)) % opts.length; draw(); e.preventDefault(); e.stopPropagation(); }
        else if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); fin(k); }
      };
      const done = () => { removeEventListener("keydown", key, true); pending.delete(stopIt); };
      const fin = (i) => { done(); res(opts[i][0]); };
      const stopIt = () => { done(); res(null); };
      pending.add(stopIt);
      addEventListener("keydown", key, true);
      ul.addEventListener("mousemove", (e) => { const li = e.target.closest("li"); if (li && +li.dataset.i !== k) { k = +li.dataset.i; draw(); } });
      ul.addEventListener("click", (e) => { const li = e.target.closest("li"); if (li) fin(+li.dataset.i); });
    });
  }
  async function input(placeholder) {   // a text field in the box → the typed text (null = closed / timed out)
    const v = await inputOnce(placeholder);
    chk();
    return v;
  }
  function inputOnce(placeholder) {
    return new Promise((res) => {
      const tx = dlg.querySelector(".bd-tx");
      const w = document.createElement("div");
      w.className = "bd-inp";
      w.innerHTML = `<span>›</span><input type="text" autocomplete="off" spellcheck="false" maxlength="300">`;
      tx.appendChild(w);
      const i = w.querySelector("input");
      i.placeholder = placeholder;
      placeBox(); i.focus();
      const fin = (v) => { clearTimeout(idle); pending.delete(stopIt); res(v); };
      const stopIt = () => fin(null);
      pending.add(stopIt);
      let idle = setTimeout(stopIt, 90000);                     // nobody typing for 90 s: back to sleep
      i.addEventListener("input", () => { clearTimeout(idle); idle = setTimeout(stopIt, 90000); });
      i.addEventListener("keydown", (e) => {
        e.stopPropagation();                                    // "/" and Esc of the page stay out of it
        if (e.key === "Escape") return fin(null);
        if (e.key !== "Enter" || e.isComposing) return;         // a Vietnamese IME still composing a word
        e.preventDefault();
        const q = i.value.trim();
        if (!q) { i.placeholder = "Gõ câu hỏi trước đã nhé"; return; }
        fin(q);
      });
    });
  }

  /* ---------- moving and pressing ---------- */
  function standBy(el) {           // where to stand next to an element: under it, else above, else beside
    const r = el.getBoundingClientRect(), vw = innerWidth, vh = innerHeight;
    // in the left / right panel: stand on the map's edge beside it, so the panel's content stays visible
    const side = el.closest(".panel, .side");
    if (side && side.getBoundingClientRect().width < vw * 0.6) {
      const sr = side.getBoundingClientRect(), y = Math.max(4, Math.min(vh - SIZE - 4, r.top + Math.min(r.height, 60) / 2 - SIZE / 2));
      return { x: side.classList.contains("panel") ? sr.left - SIZE + 4 : sr.right - 4, y };
    }
    let x = r.left + Math.min(r.width, 160) / 2 - SIZE / 2, y = r.bottom + 2;
    if (y + SIZE > vh - 4) y = r.top - SIZE - 2;
    if (y < 4) { y = Math.max(4, Math.min(vh - SIZE - 4, r.top + r.height / 2 - SIZE / 2)); x = r.right + SIZE + 6 < vw ? r.right + 4 : r.left - SIZE - 4; }
    if (r.height > 220 && r.width > 220) { x = r.left + 24; y = Math.min(vh - SIZE - 6, r.top + 40); }   // a big area: stand inside it
    return { x: Math.max(4, Math.min(vw - SIZE - 4, x)), y: Math.max(4, Math.min(vh - SIZE - 4, y)) };
  }
  /* ---------- running dust: small soft pixel puffs behind the feet, a little puff on landing ---------- */
  const dust = { cv: null, g: null, list: [], raf: 0, last: 0 };
  const CELL = 3;
  // [core, shade, outline]: a cream puff with a darker underside and a 1-cell outline, so it stands out on paper,
  // on the coloured dots and at night
  function dustColors() {
    return document.documentElement.dataset.theme === "dark" ? ["#e6e8ef", "#b3b8c6", "#4a5061"] : ["#f7f1e3", "#d9ccb0", "#6e604a"];
  }
  // one puff at (x, y) screen px; dir = which way Mực runs (the puff drifts the other way)
  function puff(x, y, dir, kind = "puff", big = false) {
    if (!moving()) return;
    if (!dust.cv) {
      dust.cv = document.createElement("canvas");
      dust.cv.className = "bd-dust";
      document.body.appendChild(dust.cv);
      dust.g = dust.cv.getContext("2d");
    }
    const c = dustColors();
    // short-lived and slow: the trail stays about one body long
    dust.list.push({ kind, x: x + (Math.random() - 0.5) * 6, y: y + (Math.random() - 0.5) * 3, vx: -dir * (12 + Math.random() * 16), vy: -(6 + Math.random() * 9),
      t: 0, life: 0.22 + Math.random() * 0.1, r: big ? 2.4 : 1.7 + Math.random() * 0.7, col: c[0], shade: c[1], line: c[2] });
    if (!dust.raf) { dust.last = performance.now(); dust.raf = requestAnimationFrame(dustFrame); }
  }
  function burst(x, y, n = 3) { for (let i = 0; i < n; i++) { puff(x, y, 1, "puff", i === 0); puff(x, y, -1, "puff", false); } }
  function dustFrame(now) {
    const dt = Math.min(0.05, (now - dust.last) / 1000); dust.last = now;
    const c = dust.cv, w = innerWidth, h = innerHeight;
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    dust.g.clearRect(0, 0, w, h);
    dust.list = dust.list.filter((d) => (d.t += dt) < d.life);
    for (const d of dust.list) {
      const k = d.t / d.life;
      d.x += d.vx * dt; d.y += d.vy * dt; d.vx *= 1 - 3.2 * dt; d.vy *= 1 - 2 * dt;
      const sx = Math.round(d.x / CELL) * CELL, sy = Math.round(d.y / CELL) * CELL;
      const r = d.r + k * 1.1, R = Math.ceil(r) + 1;          // grows a little while it fades
      dust.g.globalAlpha = k < 0.45 ? 0.95 : 0.95 * (1 - (k - 0.45) / 0.55);   // solid first, then fades out
      const inside = (i, j) => i * i + j * j <= r * r + 0.3;
      for (let j = -R; j <= R; j++) for (let i = -R; i <= R; i++) {
        let col;
        if (inside(i, j)) col = j > r * 0.35 ? d.shade : d.col;                  // cream, darker underneath
        else if (inside(i + 1, j) || inside(i - 1, j) || inside(i, j + 1) || inside(i, j - 1)) col = d.line;   // 1-cell outline
        else continue;
        dust.g.fillStyle = col;
        dust.g.fillRect(sx + i * CELL, sy + j * CELL, CELL, CELL);
      }
    }
    dust.g.globalAlpha = 1;
    dust.raf = dust.list.length ? requestAnimationFrame(dustFrame) : 0;
    if (!dust.raf) dust.g.clearRect(0, 0, w, h);
  }
  const feet = () => ({ x: pos.x + SIZE / 2 - st.face * 12, y: pos.y + SIZE - 8 });

  async function walkTo(to) {
    closeBox();
    const sx = pos.x, sy = pos.y, d = Math.hypot(to.x - sx, to.y - sy);
    st.face = to.x >= sx ? 1 : -1;
    if (d < 3) return;
    if (!moving()) {                                   // no walking: a quick hop
      cv.classList.add("bd-fade"); await wait(140);
      pos.x = to.x; pos.y = to.y; place(); cv.classList.remove("bd-fade"); await wait(140);
      return chk();
    }
    st.mode = "walk"; kick();
    const dur = Math.max(450, Math.min(2600, d * 3.2)), t0 = performance.now();
    let lastStep = -1;
    await new Promise((res) => {
      (function f(now) {
        const k = Math.min(1, (now - t0) / dur), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        pos.x = sx + (to.x - sx) * e; pos.y = sy + (to.y - sy) * e;
        st.step = Math.floor((e * d) / 11);
        place();
        if (st.step !== lastStep) {                    // every other footfall kicks up a little dust
          lastStep = st.step;
          if (st.step % 2 === 0) { const f0 = feet(); puff(f0.x, f0.y, st.face); }
        }
        if (k < 1 && !(run && run.stop && !run.ending)) requestAnimationFrame(f); else res();   // stopped: halt here
      })(t0);
    });
    if (d > 40) { const f0 = feet(); burst(f0.x + st.face * 10, f0.y, 1); }   // a small puff as it stops
    st.mode = "idle";
    chk();
  }
  // waits until an element stops moving (smooth scroll, a card unrolling, a dialog opening), at most `max` ms
  async function still(el, max = 1200) {
    let last = null;
    const t0 = performance.now();
    while (performance.now() - t0 < max) {
      await new Promise((r) => requestAnimationFrame(r));
      const r = el.getBoundingClientRect();
      if (last && Math.abs(r.left - last.left) < 0.5 && Math.abs(r.top - last.top) < 0.5 && Math.abs(r.width - last.width) < 0.5 && Math.abs(r.height - last.height) < 0.5) return;
      last = r;
    }
  }
  const GAP = 4;                  // px between the thing and its gold frame, on every side
  function mark(el) {             // a dashed gold frame hugging the thing, following it while it moves, then fading
    const m = document.createElement("div");
    m.className = "bd-mark";
    const rad = parseFloat(getComputedStyle(el).borderTopLeftRadius) || 0;
    if (rad) m.style.borderRadius = rad + GAP + "px";
    document.body.appendChild(m);
    (function follow() {
      if (!m.isConnected) return;
      if (vis(el)) {
        const r = el.getBoundingClientRect();
        Object.assign(m.style, { left: r.left - GAP + "px", top: r.top - GAP + "px", width: r.width + 2 * GAP + "px", height: r.height + 2 * GAP + "px", visibility: "" });
      } else m.style.visibility = "hidden";
      requestAnimationFrame(follow);
    })();
    setTimeout(() => m.classList.add("out"), 2400);
    setTimeout(() => m.remove(), 2900);
  }
  async function press(el, act) {
    const r = el.getBoundingClientRect();
    st.face = r.left + r.width / 2 >= pos.x + SIZE / 2 ? 1 : -1;
    if (moving()) { st.arm = 1; await pause(120); st.arm = 2; await pause(150); st.arm = 1; await pause(80); }
    st.arm = 0;
    const now = el.getBoundingClientRect(), cx = now.left + now.width / 2, cy = now.top + now.height / 2;   // its centre
    if (moving()) for (let n = 0; n < 2; n++) {
      const ring = document.createElement("div");
      ring.className = "bd-ring";
      document.body.appendChild(ring);
      const t0 = performance.now() + n * 120;
      (function f(now) {
        const k = Math.max(0, Math.min(1, (now - t0) / 460)), s = 8 + k * 44;
        Object.assign(ring.style, { left: cx - s / 2 + "px", top: cy - s / 2 + "px", width: s + "px", height: s + "px", opacity: String(1 - k) });
        if (k < 1) requestAnimationFrame(f); else ring.remove();
      })(performance.now());
    }
    mark(el);
    shown = el.closest("details, .v-sec") || el;   // an opened section / card: keep the whole of it clear
    if (act === "click") el.click();
    else if (act === "focus") { el.focus(); mine = el; el.addEventListener("input", () => { if (mine === el) mine = null; }, { once: true }); }   // typing in it = the user's again
    else if (typeof act === "function") await act(el);
    await pause(moving() ? 420 : 120);
  }
  async function goTo(el, act) {   // into view, walk over, press
    const sc = el.closest(".side, .panel, .help-body, .modal-box, .tab-body, #start");
    const r = el.getBoundingClientRect();
    if (sc && (r.top < 50 || r.bottom > innerHeight - 20)) el.scrollIntoView({ block: r.height > innerHeight * 0.6 ? "start" : "center", behavior: moving() ? "smooth" : "auto" });
    await still(el); chk();
    await walkTo(standBy(el));
    await still(el, 600); chk();
    await press(el, act);
  }

  /* ---------- what is open now, and the steps before a feature ---------- */
  const mainOpen = () => $("#start").hidden;
  const curMode = () => document.querySelector("#modeSeg button.on")?.dataset.v || "overview";
  const curTab = () => document.querySelector("#panelTabs button.on")?.dataset.v || "info";
  const selected = () => (typeof state !== "undefined" ? state.selected : null);   // app.js
  // the first thing still in the way of a feature (looked at again after each step: one step changes the next)
  function nextStep(e) {
    const need = e.need || [], t = e.el ? target(e) : null;
    // a dialog left open (Hướng dẫn, code, Dựng lại…) that the thing is not in: close it first
    const m = document.querySelector(".modal:not([hidden])");
    if (m && !(t && m.contains(t)) && !(need.includes("help") && m.id === "helpModal")) {
      const x = m.querySelector("[data-close]");
      if (x) return { el: x, say: "Mình đóng hộp này lại trước nhé." };
    }
    // everything but the start screen sits on the map page (also features with no step of their own)
    if (!need.includes("start") && !mainOpen() && e.el && !(t && t.closest && t.closest("#start"))) {
      const x = $("#stClose");
      return x ? { el: x, say: "Mình đóng màn chọn project để về bản đồ trước nhé." }
        : { blocked: "Bạn chưa mở project nào nên chưa có bản đồ. Mở một project ở màn này trước, xong mình chỉ tiếp!" };
    }
    for (const n of need) {
      const [k, v] = n.split(":");
      if (k === "start" && mainOpen()) return { el: $("#projBtn"), say: "Chỗ này ở <b>màn chọn project</b>, mình mở nó ra nhé.", after: 300 };
      if (k === "mode" && curMode() !== v) return { el: $(`#modeSeg [data-v='${v}']`), say: `Trước tiên chuyển sang <b>${v === "focus" ? "Quanh một nút" : "Toàn cảnh"}</b> đã.`, after: 500 };
      if (k === "tab" && curTab() !== v) return { el: $(`#panelTabs [data-v='${v}']`), say: `Mở tab <b>${{ info: "Chi tiết", code: "Code", chat: "Hỏi AI" }[v]}</b> trước nhé.`, after: 200 };
      if (k === "card") {
        const sec = document.querySelector(`.v-sec[data-sec='${v}']`);
        if (sec && sec.classList.contains("closed") && vis(sec)) return { el: sec.querySelector(".v-head"), say: "Thẻ này đang cuộn lại, để mình mở ra.", after: 1000 };
      }
      if (k === "help" && $("#helpModal").hidden) return { el: $("#helpBtn"), say: "Cái này nằm trong <b>Hướng dẫn</b>, mình mở ra nhé.", after: 250 };
    }
    return null;
  }
  const target = (e) => (!e.el ? null : typeof e.el === "function" ? e.el() : document.querySelector(e.el));

  /* ---------- understanding a question ---------- */
  // Measured on 538 real-style questions (accents / none, chat short forms, typos, English, long sentences, code
  // names, off-topic): see the CodeMap PROGRESS notes. Words are compared WITH their accents when the user typed
  // accents (tím ≠ tìm, sáng ≠ sang, tối ≠ tôi), loosely when they typed without; English and chat short forms are
  // first turned into the app's words (CM_SYN in assistant-kb.js); each feature counts its best way to ask, so a
  // feature with many ways to ask does not win by numbers.
  const norm = (s) => " " + s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d")
    .replace(/[^a-z0-9/]+/g, " ").replace(/\s+/g, " ").trim() + " ";
  const TONES = /[\u0300\u0301\u0303\u0309\u0323]/g;                     // grave, acute, tilde, hook, dot below
  const TONE_CH = { "\u0300": "`", "\u0301": "'", "\u0303": "~", "\u0309": "?", "\u0323": "." };
  // a word with its marks kept (â ă ê ô ơ ư đ) and its tone moved to the end: "xoá" = "xóa", "hoà" = "hòa"
  const canonWord = (w) => { const d = w.normalize("NFD"); return d.replace(TONES, "").normalize("NFC") + (d.match(TONES) || []).map((c) => TONE_CH[c]).join(""); };
  const loose = (w) => w.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d");
  function tokens(s) {           // [{ a: with marks, l: without, acc: typed with marks }]
    const t = s.toLowerCase().normalize("NFC").replace(/[^\p{L}\p{N}/]+/gu, " ").trim();
    return t ? t.split(" ").map((w) => { const l = loose(w); return { a: canonWord(w), l, acc: l !== w }; }) : [];
  }
  // small words that mean nothing on their own; judged with marks when the user typed marks, so "tối" (dark),
  // "đỏ" (red), "thẻ" (card), "bản" (map), "chỗ", "ô" are kept
  const STOP_LOOSE = new Set("la gi nay do cua o va thi co khong ko cho de mot cac nhung voi minh ban toi em anh to the nao sao di nhe a ha vay roi duoc can muon xem".split(" "));
  const STOP_ACC = new Set("là gì này đó của ở và thì có không ko cho để một các những với mình bạn tôi em anh tớ thế nào sao đi nhé à hả vậy rồi được cần muốn xem".split(" ").map(canonWord));
  const isStop = (t, acc) => (acc ? STOP_ACC.has(t.a) : STOP_LOOSE.has(t.l));
  function near1(a, b) {         // one letter added, dropped, changed or two neighbours swapped
    if (a === b) return true;
    const la = a.length, lb = b.length;
    if (Math.abs(la - lb) > 1) return false;
    let i = 0; while (i < la && i < lb && a[i] === b[i]) i++;
    if (la === lb) return a.slice(i + 1) === b.slice(i + 1) || (a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2));
    return la > lb ? a.slice(i + 1) === b.slice(i) : a.slice(i) === b.slice(i + 1);
  }
  const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const SYN = (window.CM_SYN || []).flatMap(([from, to]) => from.split("|").map((f) => [f, to]))
    .sort((a, b) => b[0].length - a[0].length)                          // longest phrase first
    .map(([f, to]) => [new RegExp("(^|\\s)" + reEsc(f) + "(?=\\s|$)", "gu"), to]);
  function applySyn(q, depth = 0) {         // a part already replaced is not replaced again by a shorter rule
    q = q.toLowerCase().normalize("NFC").replace(/^\s*(mực|muc|bạn|ban)\s+(ơi|oi)[\s,!.]+(?=\S)/u, "$1 ")   // "Mực ơi, …": drop the "ơi"
      .replace(/(nút|nut|dấu)\s*\?/gu, "$1 dấu hỏi");    // "nút ?" = the help button ("dau ?" without accents is "đâu?")
    let s = " " + q.replace(/[^\p{L}\p{N}/]+/gu, " ") + " ";
    const done = [];
    for (const [re, to] of SYN) s = s.replace(re, (m, pre) => { done.push(to); return pre + "\u0001" + (done.length - 1) + "\u0002"; });
    s = s.replace(/\u0001(\d+)\u0002/g, (m, i) => done[+i]).replace(/\s+/g, " ").trim();
    return !done.length || depth > 2 ? s : applySyn(s, depth + 1);   // a replacement may itself have one ("display" → "hiển thị" → "hiện")
  }
  // the ways to ask, prepared the first time someone asks Mực (~100 ms: not while the page is loading)
  let KEYS = null, VOCAB = null, VOCAB_L = null;
  function ready() {
    if (KEYS) return;
    KEYS = KB.map((e) => {   // each way to ask once
      const seen = new Set();
      return { e, keys: [e.t, ...(e.k || [])].map((k) => tokens(applySyn(k))).filter((k) => { const s = k.map((t) => t.a).join(" "); if (!k.length || seen.has(s)) return false; seen.add(s); return true; }) };
    });
    VOCAB = new Set([...KEYS.flatMap(({ keys }) => keys.flatMap((k) => k.map((t) => t.a))), ...STOP_ACC]);
    VOCAB_L = new Set([...VOCAB].map((w) => loose(w.replace(/[`'~?.]+$/, ""))));
  }
  function fixes(t) {            // what a short unknown word may have been meant as (loose forms), cached on the token
    if (t.fx) return t.fx;
    const l = t.l, out = new Set();
    if (l.length >= 3 && !VOCAB.has(t.a) && !VOCAB_L.has(l)) {
      if (/[sfrxj]$/.test(l)) out.add(l.slice(0, -1));
      for (let i = 1; i < l.length; i++) if (l[i] === l[i - 1]) out.add(l.slice(0, i) + l.slice(i + 1));
      if (l.length <= 4) for (let i = 0; i + 1 < l.length; i++) out.add(l.slice(0, i) + l[i + 1] + l[i] + l.slice(i + 2));
    }
    return (t.fx = out);
  }
  // how well a question word stands for a word of a way to ask: 1 same, below 1 nearly, 0 not
  function eq(qt, kt, acc) {
    if (qt.a === kt.a) return 1;
    if (qt.l === kt.l) {
      if (!qt.acc) return acc ? 0.6 : 1;                                // typed without marks
      if (qt.a.replace(/đ/g, "d") === kt.a.replace(/đ/g, "d")) return 0.8;   // only d / đ differ
      if (!VOCAB.has(qt.a)) return 0.6;                                 // marks making no word the app knows: a typo
      return 0;                                                         // other marks on purpose: another word
    }
    if (qt.l.length >= 5 && kt.l.length >= 5 && near1(qt.l, kt.l)) return 0.7;
    return fixes(qt).has(kt.l) ? 0.6 : 0;
  }
  function prep(q) {
    const qs = applySyn(q), toks = tokens(qs), vi = toks.filter((t) => /[a-z]/.test(t.l));
    return { qs, toks, acc: vi.length > 0 && vi.filter((t) => t.acc).length / vi.length >= 0.3 };   // typed with marks?
  }
  function score(q, P = prep(q)) {
    ready();
    const { toks, acc } = P;
    return KEYS.map(({ e, keys }) => {
      const parts = [], cov = new Set();                                // cov: question words this feature explains
      for (const kw of keys) {
        const klen = kw.map((t) => t.l).join(" ").length + 2;
        let best = 0, at = -1;                                          // the way to ask, word for word, in the question
        for (let i = 0; i + kw.length <= toks.length; i++) {
          let m = 1;
          for (let j = 0; j < kw.length && m > 0; j++) m = Math.min(m, eq(toks[i + j], kw[j], acc));
          if (m > best) { best = m; at = i; }
        }
        if (best > 0) { parts.push((kw.length * 2 + klen * 0.05) * best); for (let j = 0; j < kw.length; j++) cov.add(at + j); continue; }
        // every meaningful word of it somewhere in the question, any order ("code này chạy khi nào")
        const mw = kw.filter((t) => !isStop(t, acc));
        if (mw.length >= 2) {
          let m = 1; const hit = [];
          for (const w of mw) { let b = 0, bi = -1; toks.forEach((t, i) => { const v = eq(t, w, acc); if (v > b) { b = v; bi = i; } }); m = Math.min(m, b); hit.push(bi); if (!m) break; }
          if (m > 0) { parts.push((mw.length * 1.5 + klen * 0.03) * m); hit.forEach((i) => cov.add(i)); }
        }
      }
      parts.sort((a, b) => b - a);
      const s = parts.length ? parts[0] + 1e-9 * parts.slice(1).reduce((a, b) => a + b, 0) : 0;   // best way; the rest only breaks ties
      return { e, s, cov };
    }).filter((x) => x.s > 0).sort((a, b) => b.s - a.s);
  }
  const meaningful = (P) => P.toks.map((t, i) => [t, i]).filter(([t]) => t.l.length > 1 && !isStop(t, P.acc));
  // how much of the question the best match explains: its meaningful words covered (0..1)
  function coverage(q, hit, P = prep(q)) {
    const qw = meaningful(P);
    return qw.length ? qw.filter(([, i]) => hit.cov.has(i)).length / qw.length : 1;
  }
  // words in many features ("màn hình", "bản đồ"…): no use for a guess
  const COMMON = new Set("man hinh ban do code app nut cai chon mo xem khung tab".split(" "));
  // nearly there: ways to ask with at least 2 of their meaningful words in the question (for "did you mean…")
  function partial(q) {
    ready();
    const P = prep(q), words = new Set(P.toks.map((t) => t.l));
    return KEYS.map(({ e, keys }) => {
      let m = 0;
      for (const k of keys) m = Math.max(m, k.filter((t) => !isStop(t, P.acc) && !COMMON.has(t.l) && t.l.length > 1 && words.has(t.l)).length);
      return { e, s: m };
    }).filter((x) => x.s >= 2).sort((a, b) => b.s - a.s).slice(0, 3);
  }
  // code names: CamelCase (ScoreManager), acronym first (UIManager, IDamageable), lowerCamel, a.b, f()
  const IDENT = /(?:^|[^\w.])((?:[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|[A-Z]{2,}[a-z][A-Za-z0-9]*)(?:\.[A-Za-z_]\w*)*|[a-z]+[A-Z][A-Za-z0-9]*|[A-Za-z_]\w+\.[A-Za-z_]\w+(?:\.\w+)*|[A-Za-z_]\w+\(\))/g;
  // names of products, systems and file types: never a class of the project
  const NOT_CODE = /^(codemap(\.py)?|vscode|vs\.code|visualstudio|github|gitlab|youtube|windows|macos|ios|ipad|iphone|android|unity|claude|codex|chatgpt|openai|anthropic|smartscreen|webview2?|javascript|typescript|nodejs|node\.js|webgl|opengl|directx|powershell|playstation|xbox)$/i;
  // capitalised words of the app's own names (Quanh một nút, Chi tiết, Toàn cảnh…): never a class name
  const UI_WORDS = new Set(KB.flatMap((e) => [e.t, ...((e.say || "").match(/<b>[^<]+<\/b>/g) || [])]).join(" ").replace(/<\/?b>/g, " ")
    .split(/\s+/).filter((w) => /^[A-ZÀ-Ỹ]/.test(w)).map((w) => w.replace(/[^\p{L}\p{N}_]/gu, "").toLowerCase()));
  function nameIn(q) {             // a code name in the question ("quoted" only when it looks like one), not app names
    const qm = q.match(/["“'`]([^"”'`]{2,60})["”'`]/);
    if (qm && /^[A-Za-z_][\w.]*(\(\))?$/.test(qm[1].trim()) && !NOT_CODE.test(qm[1].trim())) return qm[1].trim().replace(/\(\)$/, "").replace(/\.cs$/i, "");
    for (const m of q.matchAll(IDENT)) if (!NOT_CODE.test(m[1])) return m[1].replace(/\(\)$/, "").replace(/\.cs$/i, "");   // "GameManager.cs" = GameManager
    const one = q.match(/(?:^|\s)(?:class|lớp|trong|của|cua|field|hàm|ham|script|prefab|component)\s+([A-Z][A-Za-z0-9_]{2,})(?![\p{L}\p{N}_])/u);
    if (one && !NOT_CODE.test(one[1]) && !UI_WORDS.has(one[1].toLowerCase())) return one[1];
    return null;
  }
  // a question about what code does / why it misbehaves: for the AI, not for a walk
  const CODE_Q = /\b((?:ham|class|script|bien|code|component|event)\b.*\blam gi|tai sao|vi sao|(?<!tra )loi|bug|crash|exception|null|sai|co van de|hoat dong the nao|chay the nao|goi o dau|duoc goi|logic|y nghia cua ham|giai thich|khong an|ko an|k an|khong chay|ko chay|khong hoat dong|ko hoat dong|khong duoc|luong|flow|why|how does|what does|toi uu|optimi[sz]e|chiu trach nhiem|xu ly|duoc cong|duoc tru|duoc ghi|duoc tinh|duoc phat|duoc load|o ham nao|ham nao|script nao|doan code|viet o dau|save game|luu game|moi frame|leak|ro ri|bo nho|hieu nang|performance|dung chuan|chuan unity|tom tat project|tom tat code|khi nao .*\b(hien|chay|goi)|khong (nhay|load|luu|di chuyen|phat)|commit|blame|so voi main|so voi nhanh|chua commit|review thay doi|review code|diff|code nao chay|viet lai|refactor|cho gon|tinh the nao|tinh nhu the nao)\b/;
  // about the user's own change or rewriting code: always the AI's job (Mực only shows places in the app)
  const CODE_ALWAYS = /\b(chua commit|review thay doi|thay doi chua commit|viet lai|refactor)\b/;
  function understand(q) {
    ready();
    const P = prep(q), n = norm(P.qs), name = nameIn(q), hits = score(q, P);
    // the whole question is one known way to ask
    const exact = P.toks.length ? KEYS.find(({ keys }) => keys.some((k) => k.length === P.toks.length && k.every((t, i) => eq(P.toks[i], t, P.acc) === 1))) : null;
    if (exact && !name) return { kind: "app", e: exact.e };
    const codeWords = CODE_Q.test(n.replace(/ (dung )?de lam gi /g, " ")) || (!!name && /\b(lam gi|lam j|do what)\b/.test(n));
    if (CODE_ALWAYS.test(n)) return { kind: "code" };
    if (name) {
      // a feature of the picked node wins over any other feature ("ai dùng X", "sửa X có an toàn không")
      const sel = hits.find((h) => (h.e.sel || h.e.named) && h.s >= 3);
      if (sel && !(codeWords && sel.s < 6)) return { kind: "searchThen", name, e: sel.e };
      // "tìm X", "X ở đâu", "mở X": type it in the search box for them
      if (/\b(tim|o dau|nam dau|nam o|file nao|mo|kiem|nhay toi|di toi|xem|find|search|where|open|locate|go to)\b/.test(n) && !/\b(lam gi|tai sao|vi sao|loi|bug|why|what does)\b/.test(n)) return { kind: "search", name };
      if (codeWords) return { kind: "code" };
      if (hits.length && hits[0].s >= 8) return { kind: "app", e: hits[0].e };
      const rest = meaningful(P).filter(([t]) => !name.toLowerCase().includes(t.l)).length;
      return rest <= 2 ? { kind: "search", name } : { kind: "code" };     // little more than a name: find it
    }
    if (!hits.length) return codeWords ? { kind: "code" } : { kind: "unknown" };
    const view = { overview: "mode:overview", focus: "mode:focus" }[hits[0].e.id];
    if (view) {
      const ctl = hits.find((h) => (h.e.need || []).includes(view) && h.s >= hits[0].s * 0.6);
      if (ctl) { hits.splice(hits.indexOf(ctl), 1); hits.unshift(ctl); }
    }
    if (codeWords && hits[0].s < 6 && coverage(q, hits[0], P) <= 0.5) return { kind: "code" };
    if (hits[0].s < 2.2) return { kind: "unknown", hits };
    // a long question where the best match explains little of it: not sure enough to walk off, offer the best
    // 2–3 places (the AI is still one click away there)
    if (meaningful(P).length >= 6 && coverage(q, hits[0], P) < 0.4 && hits[0].s < 8) return { kind: "choose", hits: hits.slice(0, 3), weak: true };
    if (hits[1] && hits[1].s > hits[0].s - 0.6 && hits[1].e.id !== hits[0].e.id) return { kind: "choose", hits: hits.slice(0, 3) };
    return { kind: "app", e: hits[0].e };
  }
  function intro(q) {
    const n = norm(q);
    if (/\b(khong biet|bi roi|roi qua|kho qua|chang hieu|khong hieu|ko hieu|bi lac|lac mat|mat roi|dau roi|sao minh|hong biet|bo tay)\b/.test(n))
      return pick(["Ồ, nghe có vẻ bạn đang hơi rối. Đừng lo, để mình chỉ cho!", "Bị lạc hả? Có mình đây rồi, đi theo mình nhé!", "Không sao đâu, chỗ này ai mới dùng cũng hay lúng túng. Để mình dẫn bạn tới!"]);
    if (/\b(lam sao|cach|the nao|nhu nao|nhu the nao|huong dan)\b/.test(n))
      return pick(["Dễ thôi, để mình làm mẫu cho bạn xem!", "Câu hay đó! Bạn xem mình làm nha.", "À, để mình bấm thử cho bạn xem luôn!"]);
    if (/\b(la gi|de lam gi|nghia la gi|dung de|co tac dung|cong dung)\b/.test(n))
      return pick(["Để mình giới thiệu cho bạn nhé!", "À, cái này hữu ích lắm đó, xem nè!", "Mình kể bạn nghe, đi theo mình!"]);
    if (/\b(o dau|cho nao|nam dau|dau)\b/.test(n))
      return pick(["À, chỗ này đơn giản thôi, đi theo mình nhé!", "Mình biết chỗ này! Theo mình một đoạn nha.", "Ở gần đây thôi, đi nào!"]);
    return pick(["Có ngay! Bạn theo mình nha.", "Được luôn, để mình dẫn bạn tới!", "Câu này mình biết, đi theo mình nhé!"]);
  }
  async function askAI(q) {        // the machine's AI picks a feature; null when it cannot
    const engine = (localStorage.getItem("cm.chat.model") || "claude|").split("|")[0];
    const ctl = new AbortController(), to = setTimeout(() => ctl.abort(), 45000);   // the server gives up at ~40 s
    try {
      const r = await fetch("/api/assist", { method: "POST", headers: { "Content-Type": "application/json" }, signal: ctl.signal,
        body: JSON.stringify({ q, engine, items: KB.map((e) => [e.id, e.t,
          (e.k || []).slice(0, 5).join(", ") + " — " + (e.say || "").replace(/<[^>]+>/g, "").slice(0, 150)]) }) });
      const j = await r.json();
      return r.ok ? j : null;
    } catch { return null; } finally { clearTimeout(to); }
  }

  /* ---------- a conversation ---------- */
  const HELLO = ["Chào bạn! Mình là <b>Mực</b>. Bạn cần mình giúp gì nào?", "Ơ, có mình đây! Bạn đang tìm gì thế?", "Mực đây! Hôm nay bạn muốn xem chỗ nào trong app?"];
  let again = false;                // clicked again while saying bye / walking home
  async function start() {
    if (!wanted()) return;
    if (run) { if (run.ending) again = true; return; }
    const me = run = { stop: false, ending: false, byeTalk: false };
    busy = true;
    cv.classList.add("busy");
    try {
      st.mode = "wake"; st.t = 0; kick();
      setTimeout(() => { const f0 = feet(); burst(f0.x + 12, f0.y, 1); }, 330);   // lands from the wake-up hop
      await pause(moving() ? 950 : 0);
      st.mode = "idle";
      await ask(pick(HELLO));
    } catch (e) {
      if (e !== STOP) console.error("Mực:", e);
    } finally {
      me.ending = true;
      await goHome(me.byeTalk);
      if (run === me) run = null;
      if (again) { again = false; start(); }
    }
  }
  async function ask(hello) {
    await say(hello);
    const q = await input("Ví dụ: đổi giao diện tối ở đâu");
    if (q === null) return;                                  // Esc / nobody typing: back to sleep
    await handle(q);
  }
  async function handle(q) {
    let r = understand(q);
    if (r.kind === "unknown" && !r.hits?.length && !r.weak) { // a close guess first; the AI only if that is not it
      const near = partial(q);
      if (near.length) {
        await say("Hmm, mình đoán bạn đang hỏi một trong mấy chỗ này?");
        const id = await choose([...near.map((h) => [h.e.id, h.e.t]), ["__ai", "Không phải, nghĩ kỹ hơn giúp mình"], ["__no", "Thôi, để mình hỏi lại"]]);
        if (id === "__no") return ask("Bạn hỏi lại giúp mình theo cách khác nhé?");
        if (id !== "__ai") return guide(BY[id], "Được, đi nào!");
      }
    }
    if (r.kind === "unknown") r = await think(q, r);
    if (r.kind === "search") return searchFor(r.name);
    if (r.kind === "searchThen") {
      if (!(await searchFor(r.name, true))) return;
      return guide(r.e, "Giờ tới phần bạn hỏi nè!");
    }
    if (r.kind === "code") return toChat(q);
    if (r.kind === "choose") {
      // a long question only partly matched (weak): its best places, and the AI one click away
      await say(r.weak ? "Câu này dài, mình đoán bạn cần một trong mấy chỗ này?" : "Ý bạn là chỗ nào trong mấy chỗ này?");
      const extra = r.weak ? [["__ai", "Không phải, nghĩ kỹ hơn giúp mình"], ["__chat", "Hỏi bạn AI ở tab Hỏi AI"]] : [];
      const id = await choose([...r.hits.map((h) => [h.e.id, h.e.t]), ...extra, ["__no", "Không phải, để mình hỏi lại"]]);
      if (id === "__no") return ask("Bạn hỏi lại giúp mình theo cách khác nhé?");
      if (id === "__chat") return toChat(q);
      if (id === "__ai") {
        const a = await think(q, { kind: "unknown", hits: [] });
        if (a.kind === "app") return guide(a.e, "À, ra là chỗ này! Đi nào!");
        if (a.kind === "code") return toChat(q);
        return ask("Mình vẫn chưa đoán ra. Bạn hỏi lại theo cách khác giúp mình nhé?");
      }
      return guide(BY[id], "Được, đi nào!");
    }
    if (r.kind === "unknown") {
      await say("Hmm… mình chưa chắc bạn muốn tìm chỗ nào. Có phải một trong mấy chỗ này không?");
      const opts = (r.hits?.length ? r.hits.slice(0, 3).map((h) => h.e) : [BY.search, BY.tabChat, BY.help]).map((e) => [e.id, e.t]);
      const id = await choose([...opts, ["__chat", "Hỏi bạn AI ở tab Hỏi AI"], ["__no", "Thôi, để mình hỏi lại"]]);
      if (id === "__no") return ask("Bạn hỏi lại giúp mình theo cách khác nhé?");
      if (id === "__chat") return toChat(q);
      return guide(BY[id], "Được, đi nào!");
    }
    return guide(r.e, intro(q));
  }
  // the machine's AI picks the feature (or says it is about code); r unchanged when it cannot
  async function think(q, r) {
    st.mode = "think"; kick();
    await say("Hmm… để mình nghĩ một chút…");
    const slowMsg = setTimeout(() => { if (dlg && run && !run.stop) dlg.querySelector(".bd-tx").innerHTML = "Câu này hơi khó, mình đang nhờ bạn AI của máy đoán giúp. Chờ mình xíu nha…"; }, 7000);
    const ai = await askAI(q);
    clearTimeout(slowMsg);
    chk();
    st.mode = "idle";
    if (ai && ai.id && BY[ai.id]) return { kind: "app", e: BY[ai.id] };
    if (ai && ai.code) return { kind: "code" };
    return r;
  }
  async function guide(e, first) {
    await line(first, 1300);
    if (!e.el) return more(e.say);                           // nothing to walk to (Mực itself)
    for (let i = 0, s; i < 6 && (s = nextStep(e)); i++) {
      if (s.blocked) return more(s.blocked);
      if (!vis(s.el)) break;
      await line(s.say, 1200);
      await goTo(s.el, "click");
      await pause((s.after || 0) + 200);
      for (let t = 0; t < 20; t++) { const n = nextStep(e); if (!n || n.el !== s.el) break; await pause(100); }   // opened yet?
    }
    if (e.sel && selected()) for (let t = 0; t < 30 && !vis($("#panel .p-name")); t++) await pause(100);
    if (e.sel && !selected()) {
      await line("Mục này nằm trong khung <b>Chi tiết</b>, chỉ hiện khi bạn đã <b>chọn một chấm</b> trên bản đồ.", 2200);
      const stage = $(".stage");
      if (vis(stage)) await goTo(stage, "point");
      return more("Bạn bấm một chấm bất kỳ trên bản đồ trước, rồi gọi mình chỉ tiếp nhé!");
    }
    let el = target(e), text = e.say;
    if (!vis(el)) {
      if (e.alt) { text = typeof e.alt === "function" ? e.alt() : e.alt; el = !e.altEl ? null : typeof e.altEl === "function" ? e.altEl() : $(e.altEl); }
      else return more("Hình như chỗ đó đang không hiện trên màn hình này. " + e.say);
    }
    // "open" = a section to open (never close it if it is open already); "click" on a toggle only via the KB's own act
    const act = el !== target(e) ? "point"                        // the fallback (alt) element: only shown
      : e.act === "open" ? (x) => { const d = x.closest("details"); if (d && !d.open) x.click(); } : e.act || "point";
    if (vis(el)) await goTo(el, act);
    return more(text);
  }
  async function searchFor(name, thenMore) {   // thenMore: found → true (the caller goes on); not found → answers
    await line(pick([`Tìm <b>${esc(name)}</b> hả? Để mình gõ vào ô tìm cho!`, `Ok, mình đi tìm <b>${esc(name)}</b> nhé!`]), 1300);
    if (!mainOpen()) {
      const x = $("#stClose");
      if (!x) { await more("Bạn mở một project trước đã, rồi mình tìm cho nhé!"); return false; }
      await goTo(x, "click"); await pause(300);
    }
    const q = $("#q");
    await goTo(q, async (el) => {
      el.focus(); el.value = "";
      for (const ch of name) { el.value += ch; await pause(moving() ? 45 : 0); }
      el.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const r = await (async () => { for (let i = 0; i < 20; i++) { await pause(100); const it = document.querySelector("#results:not([hidden]) .result"); if (it) return it; if (!$("#results").hidden && $("#results .result-more")) return null; } return null; })();
    if (!r) { await more(`Mình không thấy <b>${esc(name)}</b> trên bản đồ. Bạn thử gõ tên khác (một phần tên cũng được) nhé.`); return false; }
    // the result named exactly so ("Player.Die" = member Die of Player), else the first one, said as a near match
    const low = name.toLowerCase(), tail = low.split(".").pop();
    const nm = (el) => (el.querySelector(".name")?.textContent || "").trim().toLowerCase(), full = (el) => (el.querySelector(".name")?.title || "").toLowerCase();
    const all = [...document.querySelectorAll("#results .result")];
    const exact = all.find((el) => nm(el) === low || full(el) === low || full(el).endsWith("." + low))
      || (tail !== low ? all.find((el) => nm(el) === tail && full(el).includes(low.split(".")[0])) : null);
    const hitEl = exact || r, near = exact ? null : (hitEl.querySelector(".name")?.textContent || "").trim();
    await goTo(hitEl, (el) => el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true })));
    await pause(500);
    if (curTab() !== "info") { await goTo($("#panelTabs [data-v='info']"), "click"); await pause(300); }   // its details
    if (near) await line(`Không có đúng tên <b>${esc(name)}</b>, mình mở cái gần nhất: <b>${esc(near)}</b>. Không phải thì bạn chọn cái khác trong ô tìm nhé.`, 2200);
    if (thenMore) return true;
    return more(`Đây rồi! Bản đồ đã bay tới <b>${esc(near || name)}</b>, khung phải là chi tiết của nó: ai dùng nó, nó dùng gì, sửa thì ảnh hưởng tới đâu.`);
  }
  async function toChat(q) {
    await line(pick(["Câu này là chuyện bên trong code rồi. Phần đó bạn AI ở tab <b>Hỏi AI</b> rành hơn mình, để mình đưa bạn qua!",
      "À, cái này cần đọc code mới trả lời chắc được. Mình chuyển câu hỏi cho bạn AI nhé!"]), 1500);
    if (!mainOpen()) {
      const x = $("#stClose");
      if (!x) return more("Bạn mở một project trước đã, rồi hỏi AI được nhé!");
      await goTo(x, "click"); await pause(300);
    }
    const m = document.querySelector(".modal:not([hidden]) [data-close]");
    if (m) { await goTo(m, "click"); await pause(200); }
    if (curTab() !== "chat") { await goTo($("#panelTabs [data-v='chat']"), "click"); await pause(300); }
    const ta = $("#chatText");
    if (!vis(ta) || ta.disabled) return more("Bạn AI đang bận trả lời câu trước, chờ xong rồi hỏi tiếp nhé!");
    await goTo(ta, (el) => { el.value = q; el.dispatchEvent(new Event("input", { bubbles: true })); el.focus(); });
    await say("Mình điền sẵn câu của bạn vào ô hỏi rồi. Gửi luôn cho bạn AI nhé?");
    const c = await choose([["send", "Gửi luôn"], ["edit", "Để mình sửa câu đã"]]);
    if (c === "send") { $("#chatSend").click(); return more("Gửi rồi! Bạn AI đang đọc code và trả lời ở khung bên phải, mất vài giây tới vài chục giây."); }
    ta.focus();
    return more("Ok, bạn sửa xong bấm <b>Enter</b> là gửi nhé.");
  }
  // the answer stays in the box (read it at your pace), the "anything else?" question under it
  async function more(answer) {
    const q = pick(["Bạn còn thắc mắc gì nữa không?", "Còn chỗ nào bạn muốn mình chỉ nữa không?"]);
    await say(answer ? `${answer}<div class="bd-q">${q}</div>` : q);
    const c = await choose([["y", "Có, mình hỏi tiếp"], ["n", "Không, cảm ơn Mực"]]);
    if (c === "y") return ask(pick(["Bạn hỏi tiếp đi, mình nghe nè!", "Ok, câu tiếp theo là gì nào?"]));
    if (run) run.byeTalk = true;                             // start()'s finally says goodbye and walks home
  }
  // back to the sleeping spot (the end of every conversation: done, Esc, ✕, switched off)
  async function goHome(talk) {
    const focusIn = !!dlg?.contains(document.activeElement);
    try {
      if (talk && dlg && wanted()) { st.wave = true; await line(pick(["Ok! Cần thì cứ gọi mình nhé.", "Chúc bạn đọc code vui! Mình đi ngủ tiếp đây.", "Hẹn gặp lại nha!"]), 1300); }
    } catch { /* stopped again while saying bye */ }
    st.wave = false; st.arm = 0;
    closeBox(); shown = null; skip = null; mine = null;
    home = findHome() || home;
    if (home) {
      if (wanted()) { try { await walkTo(home); } catch { /* nothing to stop now */ } }
      pos.x = home.x; pos.y = home.y; place();
    }
    st.face = 1; st.mode = "sleep"; st.t = 0;
    busy = false;
    cv.classList.toggle("on-start", !mainOpen());
    cv.classList.remove("busy");
    if (focusIn && wanted()) cv.focus({ preventScroll: true });   // keyboard users land back on Mực
    kick();
    setTimeout(() => settle(false), 600);
  }
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* ---------- wiring ---------- */
  cv.addEventListener("click", () => start());
  cv.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); start(); } });
  document.addEventListener("keydown", (e) => {
    if (!run) return;
    if (e.key === "Escape" && !dlg?.querySelector("input")) { e.stopPropagation(); return cancel(false); }   // at any moment, walking too
    if (!dlg) return;
    if (skip && (e.key === "Enter" || e.key === " ") && ownKeys() && !dlg.querySelector("input, .bd-ch")) { e.preventDefault(); skip(); }
  }, true);
  addEventListener("resize", () => { if (busy) placeBox(); else settle(true); });
  new MutationObserver(() => { kick(); setTimeout(() => settle(true), 50); }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-style", "data-theme"] });
  new MutationObserver(() => setTimeout(() => settle(true), 120)).observe($("#start"), { attributes: true, attributeFilter: ["hidden"] });
  document.querySelectorAll("#modeSeg button").forEach((b) => b.addEventListener("click", () => setTimeout(() => settle(false), 900)));
  document.addEventListener("cm:fx", kick);
  document.addEventListener("visibilitychange", kick);
  document.querySelectorAll(".modal").forEach((m) => new MutationObserver(() => setTimeout(() => settle(true), 80)).observe(m, { attributes: true, attributeFilter: ["hidden"] }));
  let view = "";                    // the map moved / zoomed under a sleeping Mực (checked every 4 s, cheap when nothing moved)
  setInterval(() => {
    const c = window.__cmOverview?.renderer?.getCamera().getState(), f = window.__cmFocus;
    const v = (c ? `${c.x.toFixed(4)},${c.y.toFixed(4)},${c.ratio.toFixed(4)}` : "") + (f ? `|${f.zoom().toFixed(3)},${Math.round(f.pan().x)},${Math.round(f.pan().y)}` : "")
      + `|${innerWidth}x${innerHeight}|${$("#sigma")?.hidden}`;
    if (v !== view) { view = v; settle(false); }
  }, 4000);
  const box2 = $("#buddyOn");
  if (box2) {
    box2.checked = localStorage.getItem("cm.buddy") !== "off";
    box2.addEventListener("change", () => { localStorage.setItem("cm.buddy", box2.checked ? "on" : "off"); if (!box2.checked) cancel(false); kick(); settle(true); });
  }
  setTimeout(() => { settle(true); kick(); }, 1200);              // after the page and the map have laid out
  window.__cmBuddy = { understand, score, coverage };                       // checking the matching from the browser console
})();
