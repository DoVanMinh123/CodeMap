/* Effects of the block look, all drawn here (no library): crisp pixels on one canvas over the window.
   A module: the classic scripts call window.cmFx?.… (nothing happens until it has loaded, or when effects are off).
   Effects play only in the block look, when "Hiệu ứng" is on (localStorage cm.fx) and Windows does not ask for less
   motion. The light / dark switch is a little scene: an original pixel miner (our own design) pulls a lever, a pulse
   runs up a wire to the switch button, a wave of blocks covers the page, the look changes underneath, the blocks
   draw back; then the miner poofs, the wire reels in and the lever block cracks and breaks.

   cmFx.pop(x, y, r, colour)          a ring + pixel bits from the rim of a clicked dot (viewport px, its radius)
   cmFx.loader(el) → {step(n), stop}  blocks that stack and break in el while a map builds (n = build step 1..3)
   cmFx.ambient(el) → {remove}        drifting block clouds (day) / twinkling stars (night) over el
   cmFx.sparkle(el)                   a short burst of sparkles around an element
   cmFx.swapTheme(apply, btn, toDark)
   cmFx.roll(card, closing)           a left-panel card rolling up into a paper tube / unrolling (its ▾)
   (always) the sky behind the header and life behind the map: scenery() at the end of this file
   cmFx.enabled(), cmFx.setEnabled(on) */

const PX = 3;                                  // one canvas pixel = 3 screen pixels
const reduce = matchMedia("(prefers-reduced-motion: reduce)");
function enabled() {
  return document.documentElement.dataset.style === "block" && localStorage.getItem("cm.fx") !== "off" && !reduce.matches;
}
const clamp = (k) => (k < 0 ? 0 : k > 1 ? 1 : k);
const ease = (k) => 1 - Math.pow(1 - clamp(k), 3);
const inout = (k) => { k = clamp(k); return k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2; };
const back = (k) => { k = clamp(k); const c = 2.2; return 1 + (c + 1) * Math.pow(k - 1, 3) + c * Math.pow(k - 1, 2); };
const rnd = (a, b) => a + Math.random() * (b - a);

// any CSS colour → "#rrggbb" (the canvas normalises it), and lighter / darker versions
const probe = document.createElement("canvas").getContext("2d");
function hex(c) { probe.fillStyle = "#000"; probe.fillStyle = c; return /^#[0-9a-f]{6}$/i.test(probe.fillStyle) ? probe.fillStyle : "#888888"; }
const mixc = (c, to, k) => "#" + [1, 3, 5].map((i) => { const v = parseInt(c.slice(i, i + 2), 16), w = parseInt(to.slice(i, i + 2), 16); return Math.round(v + (w - v) * k).toString(16).padStart(2, "0"); }).join("");

/* ---------- the overlay layer and one animation loop ---------- */
let layer = null, g = null, W = 0, H = 0;
function ensureLayer() {
  if (!layer) {
    layer = document.createElement("canvas");
    layer.className = "fx-layer";
    document.body.appendChild(layer);
    g = layer.getContext("2d");
    addEventListener("resize", sizeLayer);
  }
  sizeLayer();
}
function sizeLayer() {
  if (!layer) return;
  W = Math.ceil(innerWidth / PX); H = Math.ceil(innerHeight / PX);
  if (layer.width !== W || layer.height !== H) { layer.width = W; layer.height = H; }
  layer.style.width = W * PX + "px"; layer.style.height = H * PX + "px";
}
const R = (c, x, y, w, h, col) => { c.fillStyle = col; c.fillRect(Math.round(x), Math.round(y), w, h); };
function line(c, x0, y0, x1, y1, col, w = 1) {
  const n = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0)));
  for (let i = 0; i <= n; i++) R(c, x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n, w, w, col);
}
function ring(c, x, y, r, col, w = 1) {     // a pixel circle outline
  const n = Math.max(12, Math.ceil(r * 7));
  for (let i = 0; i < n; i++) { const a = (i / n) * Math.PI * 2; R(c, x + Math.cos(a) * r - w / 2, y + Math.sin(a) * r - w / 2, w, w, col); }
}

const actors = new Set();      // { step(dt) → alive, draw(ctx) } drawn on the overlay
const locals = new Set();      // effects with their own canvas (loader, ambient): { step(dt) → alive }
let parts = [], raf = 0, last = 0;
function particles(list, x, y, cols, n, o = {}) {
  for (let i = 0; i < n; i++) {
    const a = o.dir != null ? o.dir + (Math.random() - 0.5) * (o.spread ?? 1) : Math.random() * Math.PI * 2, sp = (o.sp ?? 30) * rnd(0.5, 1.5);
    list.push({ x: x + (o.r ? Math.cos(a) * o.r : 0), y: y + (o.r ? Math.sin(a) * o.r : 0), vx: Math.cos(a) * sp, vy: Math.sin(a) * sp - (o.up ?? 0),
      g: o.g ?? 120, t: 0, life: (o.life ?? 0.55) * rnd(0.7, 1.3), c: cols[i % cols.length], s: o.s ?? 1, grow: o.grow ?? 0, floor: o.floor });
  }
}
function stepParts(list, c, dt) {
  for (const p of list) {
    p.t += dt; p.vy += p.g * dt; p.x += p.vx * dt; p.y += p.vy * dt;
    if (p.floor != null && p.y > p.floor && p.vy > 0) { p.y = p.floor; p.vy *= -0.35; p.vx *= 0.6; }
    const k = p.t / p.life, s = Math.max(1, Math.round(p.s + p.grow * k));
    c.globalAlpha = Math.max(0, 1 - k * k); R(c, p.x - s / 2, p.y - s / 2, s, s, p.c);
  }
  c.globalAlpha = 1;
  return list.filter((p) => p.t < p.life);
}
function kick() { if (!raf) { last = 0; raf = requestAnimationFrame(loop); } }
function tick(dt, now) {
  if (layer && (actors.size || parts.length)) {
    g.clearRect(0, 0, W, H);
    for (const a of actors) { if (!a.step(dt, now)) actors.delete(a); else a.draw(g, now); }
    parts = stepParts(parts, g, dt);
    if (!actors.size && !parts.length) g.clearRect(0, 0, W, H);
  }
  for (const l of locals) if (!l.step(dt, now)) locals.delete(l);
}
function loop(now) {
  const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016) * (window.cmFx?.speed || 1); // speed: slow motion when checking by eye
  last = now;
  tick(dt, now);
  raf = actors.size || parts.length || locals.size ? requestAnimationFrame(loop) : 0;
}

/* ---------- click on a dot: a ring and bits from its rim, in its colour ---------- */
function pop(x, y, r, colour) {
  if (!enabled()) return;
  ensureLayer();
  const c = hex(colour), cx = x / PX, cy = y / PX, rr = Math.max(1.5, r / PX);
  const light = mixc(c, "#ffffff", 0.55), dark = mixc(c, "#000000", 0.35);
  let t = 0;
  actors.add({
    step(dt) { t += dt; return t < 0.42; },
    draw(ctx) {
      const k = t / 0.42;
      ctx.globalAlpha = 1 - k;
      ring(ctx, cx, cy, rr + 1 + ease(k) * 7, c, k < 0.45 ? 2 : 1);
      if (k < 0.6) ring(ctx, cx, cy, rr + 1 + ease(k) * 3.5, light, 1);
      ctx.globalAlpha = 1;
      if (t < 0.05) ring(ctx, cx, cy, rr + 0.5, "#ffffff", 1);     // one bright frame on the rim
    },
  });
  particles(parts, cx, cy, [c, light, "#ffffff", dark], 14, { r: rr + 1, sp: 38, up: 14, g: 140, life: 0.6, s: 1 });
  particles(parts, cx, cy, [c, light], 5, { r: rr + 1, sp: 22, up: 8, g: 90, life: 0.7, s: 2 });
  kick();
}

/* ---------- a short burst of sparkles around an element ---------- */
function sparkle(el, cols = ["#f2b632", "#ffffff", "#fff3a0"]) {
  if (!enabled() || !el) return;
  ensureLayer();
  const r = el.getBoundingClientRect();
  for (let i = 0; i < 3; i++) particles(parts, (r.left + rnd(0.15, 0.85) * r.width) / PX, r.top / PX, cols, 6, { sp: 26, up: 22, g: 70, life: 0.7 });
  kick();
}

/* ---------- while a map builds: blocks stack into a cube, flash, break; colour = build step ---------- */
function loader(el) {
  if (!enabled() || !el) return null;
  const cv = document.createElement("canvas"), w = 80, h = 40;
  cv.width = w; cv.height = h;
  el.appendChild(cv);
  const c = cv.getContext("2d");
  const COLS = ["#5fa83a", "#3b6fd8", "#f2b632"], DARK = document.documentElement.dataset.theme === "dark";
  let t = 0, step = 1, bits = [], gone = false, broke = -1;
  const PER = 0.14, FALL = 0.22, BUILD = 9 * PER + FALL, HOLD = 0.35, CYCLE = BUILD + HOLD + 0.45;
  const L = {
    stop() { gone = true; },
    step(dt) {
      if (gone || !cv.isConnected) { cv.remove(); return false; }
      t += dt;
      c.clearRect(0, 0, w, h);
      const cyc = t % CYCLE, n = Math.floor(t / CYCLE), col = COLS[Math.min(2, step - 1)];
      const ox = w / 2 - 13, oy = h - 30, S = 9;
      R(c, ox - 8, oy + 27, 42, 2, DARK ? "#343947" : "#cfc6b0");           // the ground
      if (cyc < BUILD + HOLD) {
        for (let i = 0; i < 9; i++) {
          // fill order: bottom row first, left to right
          const gx = i % 3, gy = 2 - Math.floor(i / 3), tt = cyc - i * PER;
          if (tt < 0) continue;
          const k = ease(tt / FALL), y = oy + gy * S - (1 - k) * 26;
          const flash = cyc > BUILD && cyc < BUILD + 0.08;
          R(c, ox + gx * S, y, S, S, "#1e1e1e");
          R(c, ox + gx * S + 1, y + 1, S - 2, S - 2, flash ? "#ffffff" : col);
          R(c, ox + gx * S + 1, y + 1, 3, 1, "rgba(255,255,255,.6)");
          R(c, ox + gx * S + 1, y + S - 2, S - 2, 1, "rgba(0,0,0,.25)");
          if (tt >= FALL && tt - dt < FALL) particles(bits, ox + gx * S + 4, y + S, ["#bdbdbd", "#8a8a8a"], 2, { sp: 10, up: 4, g: 40, life: 0.3 });
        }
      } else if (broke !== n) {
        broke = n;
        for (let i = 0; i < 9; i++) {
          const gx = i % 3, gy = Math.floor(i / 3);
          particles(bits, ox + gx * S + 4, oy + gy * S + 4, [col, "#1e1e1e", "#ffffff"], 4, { sp: 30, up: 18, g: 110, life: 0.55, s: 2, floor: oy + 27 });
        }
      }
      bits = stepParts(bits, c, dt);
      return true;
    },
  };
  locals.add(L);
  kick();
  return { canvas: cv, step(n) { step = Math.max(1, Math.min(3, n || 1)); }, stop() { gone = true; } };
}

/* ---------- start screen: drifting block clouds (day) / twinkling stars and a shooting star (night) ---------- */
function ambient(el) {
  if (!enabled() || !el) return null;
  const cv = document.createElement("canvas");
  cv.style.cssText = "position:absolute;left:0;top:0;pointer-events:none;image-rendering:pixelated;z-index:0";
  el.appendChild(cv);
  const c = cv.getContext("2d"), night = document.documentElement.dataset.theme === "dark";
  let w = 0, h = 0, gone = false, shoot = null, nextShoot = 2.5;
  const fit = () => { const r = el.getBoundingClientRect(); w = Math.ceil(r.width / PX); h = Math.ceil(r.height / PX); cv.width = w; cv.height = h; cv.style.width = w * PX + "px"; cv.style.height = h * PX + "px"; };
  fit();
  const clouds = Array.from({ length: 6 }, (_, i) => ({ x: rnd(0, w), y: rnd(4, h * 0.45), v: rnd(1.2, 3.2), parts: Array.from({ length: 3 + (i % 3) }, () => [rnd(0, 22), rnd(0, 4), rnd(10, 18), rnd(4, 7)]) }));
  const stars = Array.from({ length: Math.round(w * h / 260) }, () => ({ x: rnd(0, w) | 0, y: rnd(0, h) | 0, p: rnd(0, 6), big: Math.random() < 0.12 }));
  const A = {
    stop() { gone = true; },
    step(dt, now) {
      if (gone || !cv.isConnected) { cv.remove(); return false; }
      if (cv.width !== Math.ceil(el.getBoundingClientRect().width / PX)) fit();
      c.clearRect(0, 0, w, h);
      if (!night) {
        for (const cl of clouds) {
          cl.x += cl.v * dt; if (cl.x > w + 30) { cl.x = -40; cl.y = rnd(4, h * 0.45); }
          c.globalAlpha = 0.75;
          for (const [dx, dy, cw, ch] of cl.parts) { R(c, cl.x + dx, cl.y + dy, cw, ch, "#ffffff"); R(c, cl.x + dx, cl.y + dy + ch - 1, cw, 1, "#e1ddd2"); }
          c.globalAlpha = 1;
        }
      } else {
        for (const s of stars) {
          const a = 0.25 + 0.55 * Math.abs(Math.sin(s.p + now / 900));
          c.globalAlpha = a; R(c, s.x, s.y, 1, 1, "#cfe4ff");
          if (s.big && a > 0.6) { R(c, s.x - 1, s.y, 3, 1, "#cfe4ff"); R(c, s.x, s.y - 1, 1, 3, "#cfe4ff"); }
        }
        c.globalAlpha = 1;
        nextShoot -= dt;
        if (!shoot && nextShoot < 0) { shoot = { x: rnd(w * 0.3, w), y: rnd(0, h * 0.3), t: 0 }; nextShoot = rnd(5, 9); }
        if (shoot) {
          shoot.t += dt; const k = shoot.t / 0.9;
          for (let i = 0; i < 9; i++) { c.globalAlpha = (1 - i / 9) * (1 - k); R(c, shoot.x - shoot.t * 90 + i * 2, shoot.y + shoot.t * 45 - i, 1, 1, i ? "#9fd8ff" : "#ffffff"); }
          c.globalAlpha = 1; if (k >= 1) shoot = null;
        }
      }
      return true;
    },
  };
  locals.add(A);
  kick();
  return { remove() { gone = true; } };
}

/* ---------- light / dark: the miner and the lever ---------- */
const LOOK = {
  light: { ink: "#1e1e1e", cell: "#e6dfc9", gem: "#f2b632", glow: "255,214,90", smoke: ["#ffffff", "#e2e2e2", "#bdbdbd"] },
  dark: { ink: "#0c0d11", cell: "#262a35", gem: "#4fd6d0", glow: "90,230,220", smoke: ["#8a93a8", "#5f677a", "#ffd34d"] },
};
const STONE = Array.from({ length: 40 }, () => [Math.random() * 14 | 0, Math.random() * 9 | 0, Math.random() < 0.5]);
const CRACK = [[[6, 2], [7, 3], [7, 4], [6, 5]], [[3, 2], [4, 3], [4, 4], [9, 5], [10, 6], [3, 5]], [[2, 4], [11, 2], [12, 3], [5, 6], [8, 1], [11, 6]]];

// the lever: a cobblestone block with an iron plate and a status lamp, a wooden stick with grain, a gem knob.
// a = angle from vertical (+ = away from the miner). Returns the knob and pivot positions.
function drawLever(c, px, gy, a, rise, lamp, gem, glow, glowRgb, crack, now) {
  const off = (1 - rise) * 16, by = gy - 9 + off, L = 13, pvx = px, pvy = by + 1;
  const kx = pvx + Math.sin(a) * L, ky = pvy - Math.cos(a) * L;
  c.save(); c.beginPath(); c.rect(px - 16, 0, 32, gy); c.clip();
  const n = Math.ceil(L) + 1;
  for (let i = 0; i <= n; i++) { const x = pvx + Math.sin(a) * i, y = pvy - Math.cos(a) * i; R(c, x - 1, y, 3, 1, "#3b2414"); R(c, x, y, 1, 1, i % 4 < 2 ? "#b07a44" : "#9a663a"); }
  for (let i = 0; i <= n; i += 3) R(c, pvx + Math.sin(a) * i - 1, pvy - Math.cos(a) * i, 1, 1, "#d1a26a");
  if (glow > 0) for (let i = 0; i < Math.round(10 * glow); i++) { const q = Math.random() * 6.28, d = 3 + Math.random() * (6 + Math.sin(now / 110) * 1.2); R(c, kx + Math.cos(q) * d, ky + Math.sin(q) * d, 1, 1, `rgba(${glowRgb},${0.7 * glow})`); }
  R(c, kx - 3, ky - 3, 6, 6, "#1e1e1e"); R(c, kx - 2, ky - 2, 4, 4, gem); R(c, kx - 2, ky - 2, 2, 1, "rgba(255,255,255,.85)"); R(c, kx + 1, ky + 1, 1, 1, "rgba(0,0,0,.35)");
  R(c, px - 7, by, 14, 9, "#1e1e1e"); R(c, px - 6, by + 1, 12, 7, "#8f8f8f");
  for (const [sx, sy, lt] of STONE) if (sx > 0 && sx < 13 && sy > 0 && sy < 8) R(c, px - 7 + sx, by + sy, 1, 1, lt ? "#a9a9a9" : "#727272");
  R(c, px - 6, by + 1, 12, 1, "#b8b8b8"); R(c, px - 6, by + 7, 12, 1, "#5e5e5e");
  R(c, px - 3, by + 3, 6, 3, "#5b6470"); R(c, px - 3, by + 3, 6, 1, "#8a95a3"); R(c, px - 2, by + 4, 1, 1, "#2b2f36"); R(c, px + 1, by + 4, 1, 1, "#2b2f36");
  R(c, px - 6, by + 3, 2, 2, lamp ? gem : "#5a2a2a"); if (lamp) R(c, px - 6, by + 3, 1, 1, "#ffffff");
  for (let s = 0; s < crack; s++) for (const [cx, cy] of CRACK[s]) R(c, px - 7 + cx, by + cy, 1, 1, "#1e1e1e");
  c.restore();
  return { kx, ky, pvx, pvy };
}
// the miner (original design): yellow helmet with a lamp, red scarf, brown overalls over a grey shirt; feet at fy
function drawMiner(c, x, fy, o, now) {
  const y = fy - 19 + (o.crouch || 0), lean = o.lean || 0;
  const p = (dx, dy, w, h, col) => R(c, x + dx + (dy < 14 ? lean : 0), y + dy, w, h, col);
  p(1, 0, 8, 3, "#1e1e1e"); p(2, 0, 6, 2, "#f2b632"); p(1, 2, 8, 1, "#c98f12"); p(4, -1, 2, 2, o.lamp ? "#fff3a0" : "#9a8a50");
  p(2, 3, 6, 5, "#1e1e1e"); p(3, 3, 4, 4, "#e8b68a"); p(3, 4, 1, 1, "#1e1e1e"); p(6, 4, 1, 1, "#1e1e1e"); p(4, 6, 2, 1, "#b5785a");
  p(1, 8, 8, 2, "#c4352a"); p(2, 10, 6, 5, "#1e1e1e"); p(3, 10, 4, 4, "#8a5a36"); p(3, 10, 1, 2, "#9aa0a8"); p(6, 10, 1, 2, "#9aa0a8");
  const lg = o.air ? -1 : 0;
  R(c, x + 2, fy - 4 + lg, 2, 4, "#1e1e1e"); R(c, x + 6, fy - 4, 2, 4, "#1e1e1e"); R(c, x + 2, fy - 1 + lg, 2, 1, "#4a3020"); R(c, x + 6, fy - 1, 2, 1, "#4a3020");
  R(c, x + lean, y + 10, 2, 3, "#e8b68a");
  if (o.hand) { line(c, x + 8 + lean, y + 10, o.hand.x, o.hand.y, "#e8b68a", 2); R(c, o.hand.x - 1, o.hand.y - 1, 3, 3, "#e8b68a"); }
  else if (o.wave) { const up = Math.floor(now / 110) % 2; R(c, x + 8 + lean, y + (up ? 6 : 8), 2, 3, "#e8b68a"); }
  else R(c, x + 8 + lean, y + 10, 2, 3, "#e8b68a");
  if (o.lamp) {
    const r = 11 + Math.sin(now / 120) * 1.5;
    for (let i = 0; i < 14; i++) { const a = Math.random() * 6.28, d = Math.random() * r; R(c, x + 5 + Math.cos(a) * d, y + Math.sin(a) * d * 0.8, 1, 1, "rgba(255,225,130,.6)"); }
    if (!o.hand) { R(c, x - 3 + lean, y + 11, 3, 4, "#1e1e1e"); R(c, x - 2 + lean, y + 12, 1, 2, "#ffd34d"); }
  }
}

let swapping = false;
/** Light / dark: apply() runs while the blocks cover the page. Without effects: apply() at once. */
function swapTheme(apply, btn, toDark) {
  if (swapping) return;
  if (!enabled() || !btn) { apply(); return; }
  swapping = true;
  ensureLayer();
  const from = LOOK[toDark ? "light" : "dark"], to = LOOK[toDark ? "dark" : "light"];
  const br = btn.getBoundingClientRect(), head = document.querySelector(".top")?.getBoundingClientRect();
  const bx = (br.left + br.width / 2) / PX, by = (br.top + br.height / 2) / PX, bBottom = br.bottom / PX;
  const FY = Math.round(((head ? head.bottom : br.bottom) + 84) / PX);       // the ground under the miner
  const MX = Math.round(bx - 50), LX = Math.round(bx - 28);
  // the shake moves the header and the page body by whole pixels. Not with a transform: on <main> that would make it
  // the frame of its fixed / page-anchored children for a moment (hover card, tooltips jump). A positioned box moves by
  // left / top, an unpositioned one by equal and opposite margins (its size stays the same)
  const shakeEls = [document.querySelector(".top"), document.querySelector("main")].filter(Boolean)
    .map((el) => ({ el, rel: getComputedStyle(el).position === "relative" }));
  const shake = ({ el, rel }, dx, dy) => {
    const x = dx ? dx + "px" : "", y = dy ? dy + "px" : "", s = el.style;
    if (rel) { s.left = x; s.top = y; }
    else { s.marginLeft = x; s.marginRight = dx ? -dx + "px" : ""; s.marginTop = y; s.marginBottom = dy ? -dy + "px" : ""; }
  };
  const done = {}, once = (k) => (done[k] ? false : (done[k] = true));
  let t = 0, swapped = false;
  const smoke = () => (swapped ? to : from).smoke;
  const A0 = 0.8, A1 = -1.0;
  // timeline (s): lever rises .00–.25 · miner jumps in .00–.28 · reach .28–.40 · pull .40–.60 · CLUNK .60 (sparks,
  // shake, lamp) · pulse up the wire .60–.74 · button flash .74 · blocks cover .74–1.10 · swap · uncover –1.53 ·
  // let go 1.55 (lever springs back) · wire reels in 1.62–1.98 · gem dims · miner hops + poofs 2.18 ·
  // block cracks 2.22 / 2.32 / 2.42 · shatters 2.52 · end 3.0
  const W0 = 0.74, COV = 0.36, HOLD = 0.07, SW = W0 + COV;
  actors.add({
    step(dt) {
      t += dt;
      if (t >= SW && !swapped) { swapped = true; try { apply(); } catch (e) { console.error(e); } }
      const sh = t > 0.6 && t < 0.74 ? Math.round(rnd(-1.5, 1.5) * (1 - (t - 0.6) / 0.14)) : 0;
      for (const s of shakeEls) if (sh) shake(s, sh * 2, Math.round(rnd(-1, 1)) * 2); else if (s.on) shake(s, 0, 0);
      for (const s of shakeEls) s.on = !!sh;
      if (t > 3.0) { swapping = false; for (const s of shakeEls) shake(s, 0, 0); return false; }
      return true;
    },
    draw(c, now) {
      const a = t < 0.4 ? A0 : t < 1.55 ? A0 + (A1 - A0) * inout((t - 0.4) / 0.2) : A1 + (A0 - A1) * back((t - 1.55) / 0.22);
      const rise = ease(t / 0.25), crack = t < 2.22 ? 0 : t < 2.32 ? 1 : t < 2.42 ? 2 : 3, gone = t >= 2.52;
      const dim = t < 1.75 ? 1 : 1 - clamp((t - 1.75) / 0.4), lamp = t >= 0.6 && t < 2.15;
      const gem = t < 0.6 ? "#e0453a" : dim > 0.05 ? to.gem : "#4a4f5a";
      if (once("rise")) particles(parts, LX, FY, ["#b8b8b8", "#8f8f8f", smoke()[1]], 10, { sp: 20, up: 15, g: 60, life: 0.45 });
      // the wave of blocks from the button (drawn first: the miner, lever and wire stay on top)
      if (t > W0 && t < W0 + COV * 2 + HOLD + 0.3) {
        const tt = t - W0, C = 10, maxd = Math.hypot(W, H);
        for (let y = 0; y < H; y += C) for (let x = 0; x < W; x += C) {
          const d = Math.hypot(x + C / 2 - bx, y + C / 2 - by) / maxd;
          const s = tt < COV ? clamp((tt - d * COV * 0.7) / (COV * 0.3)) : tt < COV + HOLD ? 1 : 1 - clamp((tt - COV - HOLD - d * COV * 0.7) / (COV * 0.3));
          if (s <= 0) continue;
          const sz = Math.ceil(C * s), qx = x + ((C - sz) >> 1), qy = y + ((C - sz) >> 1);
          R(c, qx, qy, sz, sz, to.ink);
          if (sz > 2) { R(c, qx + 1, qy + 1, sz - 2, sz - 2, to.cell); if (sz > 5) R(c, qx + 1, qy + 1, sz - 3, 1, "rgba(255,255,255,.12)"); }
        }
      }
      // the wire: lights up, carries the pulse, then reels back into the block with sparks at its tip
      const wx0 = LX + 7, wy = FY - 3, wx1 = Math.round(bx), wy1 = Math.round(bBottom) + 1, seg0 = Math.max(1, wx1 - wx0), tot = seg0 + Math.max(1, wy - wy1);
      const at = (d) => (d < seg0 ? [wx0 + d, wy] : [wx1, wy - (d - seg0)]);
      if (t > 0.55 && t < 2.0) {
        const len = t > 1.62 ? tot * (1 - inout((t - 1.62) / 0.36)) : tot;
        c.globalAlpha = t < 0.6 ? clamp((t - 0.55) / 0.05) : 1;
        for (let d = 0; d <= len; d++) { const [x, y] = at(d); R(c, x, y, 1, 1, "#3b2414"); }
        c.globalAlpha = 1;
        const litTo = t < 0.6 ? 0 : clamp((t - 0.6) / 0.14) * tot, drain = t > 1.62 ? 1 - clamp((t - 1.62) / 0.3) : 1;
        c.globalAlpha = drain;
        for (let d = 0; d < Math.min(litTo, len); d += 4) { const [x, y] = at(d); R(c, x, y, 1, 1, to.gem); }
        c.globalAlpha = 1;
        if (t >= 0.6 && t < 0.78) {
          const k = clamp((t - 0.6) / 0.14) * tot;
          for (let j = 0; j < 6; j++) { const d = k - j; if (d < 0 || d > tot) continue; const [x, y] = at(d); R(c, x - 1, y - 1, 3, 3, j ? `rgba(${to.glow},${0.8 - j * 0.12})` : "#ffffff"); }
        }
        if (t > 1.62 && len > 1) { const [x, y] = at(len); R(c, x - 1, y - 1, 3, 3, "#ffffff"); if (Math.random() < 0.6) particles(parts, x, y, ["#fff3a0", to.gem], 1, { sp: 25, up: 15, life: 0.3 }); }
      }
      if (t >= 1.98 && once("plug")) particles(parts, wx0, wy, ["#fff3a0", to.gem, "#ffffff"], 6, { sp: 22, up: 12, life: 0.35 });
      // the switch button lights up when the pulse reaches it
      if (t > 0.72 && t < 0.95) {
        c.globalAlpha = 1 - (t - 0.72) / 0.23; c.strokeStyle = "#fff3a0"; c.lineWidth = 1;
        const x0 = Math.round(br.left / PX), y0 = Math.round(br.top / PX), w0 = Math.round(br.width / PX), h0 = Math.round(br.height / PX);
        c.strokeRect(x0 - 0.5, y0 - 0.5, w0 + 1, h0 + 1); c.strokeRect(x0 - 2.5, y0 - 2.5, w0 + 5, h0 + 5); c.globalAlpha = 1;
      }
      if (t >= 0.74 && once("btn")) particles(parts, bx, by, [to.gem, "#ffffff", "#fff3a0"], 12, { sp: 40, g: 40, life: 0.4 });
      // the lever
      let lev = null;
      if (!gone) {
        const sb = crack ? Math.round(Math.sin(t * 90)) : 0;
        lev = drawLever(c, LX + sb, FY, a, rise, lamp, gem, lamp ? dim : 0, to.glow, crack, now);
        if (crack && once("crack" + crack)) particles(parts, LX, FY - 6, ["#727272", "#a9a9a9"], 3, { sp: 14, up: 8, life: 0.3, floor: FY + 2 });
      }
      if (t >= 0.6 && once("clunk") && lev) {
        particles(parts, lev.pvx, lev.pvy, ["#fff3a0", "#ffd34d", "#ffffff", to.gem], 14, { sp: 45, up: 20, life: 0.45 });
        particles(parts, lev.kx, lev.ky, [to.gem, "#ffffff"], 8, { sp: 30, life: 0.4 });
      }
      if (t >= 1.55 && once("spring")) particles(parts, LX, FY - 12, ["#d1a26a", "#ffffff"], 4, { sp: 20, up: 10, life: 0.3 });
      if (gone && once("shatter")) {
        const sy = FY - 9;
        for (let i = 0; i < 16; i++) {
          const cx = LX - 6 + (i % 4) * 3 + 1, cy = sy + 1 + Math.floor(i / 4) * 2, an = Math.atan2(cy - (sy + 4), cx - LX) + rnd(-0.3, 0.3);
          parts.push({ x: cx, y: cy, vx: Math.cos(an) * rnd(25, 50), vy: rnd(-55, -30), g: 220, t: 0, life: rnd(0.7, 1), c: ["#8f8f8f", "#727272", "#a9a9a9", "#5e5e5e"][i % 4], s: 2, grow: 0, floor: FY + 2 });
        }
        for (let i = 0; i < 5; i++) parts.push({ x: LX - 2 + i, y: FY - 14, vx: rnd(-10, 10), vy: rnd(-55, -35), g: 200, t: 0, life: 0.6, c: ["#b07a44", "#3b2414"][i % 2], s: 1, grow: 0, floor: FY + 2 });
        particles(parts, LX, FY - 16, ["#ffffff", to.gem], 6, { sp: 18, up: 10, g: -5, life: 0.5 });
        particles(parts, LX, FY - 2, [smoke()[1], smoke()[2]], 8, { sp: 14, up: 5, g: -3, life: 0.55, s: 2, grow: 4 });
      }
      // the miner
      if (!done.poof) {
        let fy = FY; const o = {};
        if (t < 0.28) { const k = t / 0.28; fy = FY - Math.sin(k * Math.PI) * 12 - (1 - k) * 30; o.air = true; }
        else if (t < 0.34) o.crouch = 2;
        if (t >= 0.28 && once("land")) particles(parts, MX + 5, FY, [smoke()[1], smoke()[2]], 8, { sp: 16, up: 6, g: -4, life: 0.5, s: 2, grow: 3 });
        if (lev && t >= 0.28 && t < 0.4) { const k = ease((t - 0.28) / 0.12), sx = MX + 8, sy = FY - 9; o.hand = { x: sx + (lev.kx - sx) * k, y: sy + (lev.ky - sy) * k }; }
        if (lev && t >= 0.4 && t < 1.55) { o.hand = { x: lev.kx, y: lev.ky }; const k = inout((t - 0.4) / 0.2); o.lean = -Math.round(k * 2); o.crouch = Math.round(k); if (t > 0.6 && t < 0.7) o.crouch = 2; }
        o.lamp = toDark ? swapped : !swapped;
        o.wave = !toDark && swapped && t > 1.6 && t < 1.98;
        if (t > 1.98 && t < 2.06) o.crouch = 2;
        if (t >= 2.06) { fy = FY - Math.sin(clamp((t - 2.06) / 0.12) * Math.PI * 0.5) * 7; o.air = true; }
        if (t < 2.18) drawMiner(c, MX, fy, o, now);
        else if (once("poof")) {
          const cx = MX + 5, cy = FY - 16;
          particles(parts, cx, cy, smoke(), 12, { sp: 16, up: 8, g: -6, life: 0.6, s: 2, grow: 5 });
          particles(parts, cx, cy, ["#f2b632", "#c4352a", "#8a5a36", "#e8b68a"], 14, { sp: 35, floor: FY + 2 });
          if (toDark) particles(parts, cx, cy - 4, ["#ffd34d", "#fff3a0"], 8, { sp: 12, up: 25, g: -10, life: 0.8 });
        }
      }
    },
  });
  kick();
}

/* ---------- the scenery (block look): a sky behind the header, life behind the map ----------
   Header: sky bands with drifting clouds (day) / twinkling stars and now and then a shooting star (night), a row of
   grass-on-dirt (day) / stone with ore (night) along the bottom edge, and a small miner who sometimes strolls along it.
   Map: a few falling leaves and a butterfly (day) / fireflies (night), only where there is no graph (cloud
   shadows were tried: cut around the graph they looked like grey glitches). Both canvases sit UNDER
   the header controls and under the graph, never over text. Effects off / less motion = one still frame, no loop. */
// day = late afternoon at sunset, night = evening (user, 17/12)
const SKY = {
  light: { bands: ["#d9788a", "#ec9473", "#f6b36a", "#fbd27a"], cloud: "#ffe6cf", cloudLow: "#f2b597", sun: "#ffe08a", sunCore: "#fff4c4" },
  dark: { bands: ["#11162e", "#171d3d", "#1f2449", "#2a2752"], star: "#dfe9ff", moon: "#f3efd6", moonDark: "#11162e" },
};
const D_Z = "#dfe9ff";
const hash = (i) => { const x = Math.sin(i * 12.9898 + 7.13) * 43758.5453; return x - Math.floor(x); };
function miniMiner(c, x, fy, frame, left, lamp) {     // 7 × 9 px, feet on fy; faces right unless left
  const p = (dx, dy, w, h, col) => R(c, left ? x + 6 - dx - w + 1 : x + dx, fy - 9 + dy, w, h, col);
  p(1, 0, 5, 1, "#f2b632"); p(5, 0, 1, 1, lamp ? "#fff3a0" : "#f2b632"); p(0, 1, 7, 1, "#c98f12");
  p(1, 2, 5, 2, "#e8b68a"); p(4, 2, 1, 1, "#1e1e1e");
  p(1, 4, 5, 1, "#c4352a");
  p(1, 5, 5, 2, "#8a5a36"); p(1, 5, 1, 1, "#9aa0a8"); p(5, 5, 1, 1, "#9aa0a8");
  p(frame ? 6 : 0, 5, 1, 2, "#e8b68a");
  if (frame) { p(1, 7, 2, 2, "#4a3020"); p(4, 7, 2, 2, "#4a3020"); } else { p(2, 7, 2, 2, "#4a3020"); p(4, 7, 1, 1, "#4a3020"); p(5, 8, 1, 1, "#4a3020"); }
  if (lamp) for (let i = 0; i < 3; i++) R(c, (left ? x - 1 - i * 2 : x + 7 + i * 2), fy - 9 + rnd(-1, 2), 1, 1, "rgba(255,225,130,.55)");
}
function disc(c, cx, cy, r, col) {     // a filled pixel circle
  for (let dy = -r; dy <= r; dy++) { const hw = Math.round(Math.sqrt(r * r - dy * dy) - 0.2); R(c, cx - hw, cy + dy, hw * 2 + 1, 1, col); }
}
function sleepingMiner(c, x, fy) {    // lying under a blanket, helmet and lantern beside him; x = his head
  R(c, x - 7, fy - 2, 1, 2, "#3b2414"); R(c, x - 7, fy - 3, 1, 1, "#ffd34d");              // lantern
  R(c, x - 5, fy - 2, 3, 2, "#f2b632"); R(c, x - 5, fy - 1, 3, 1, "#c98f12");            // helmet on the ground
  R(c, x - 1, fy - 2, 3, 2, "#e8e2d2");                                                    // pillow
  R(c, x, fy - 4, 2, 2, "#e8b68a"); R(c, x, fy - 4, 2, 1, "#6b4426");                       // face, hair
  R(c, x + 2, fy - 3, 7, 3, "#c4352a"); R(c, x + 2, fy - 2, 7, 1, "#a52a20"); R(c, x + 2, fy - 3, 7, 1, "#d9574a");
  R(c, x + 9, fy - 3, 1, 2, "#4a3020");                                                    // boots
}
// the scenery is not on the shared loop: it ticks on its own clock (schedule() in scenery), slower than the screen.
// cmFx.advance() steps it too (sceneAdvance), so a hidden tab can still be checked by eye.
let sceneAdvance = null;
function scenery() {
  const top = document.querySelector(".top"), stage = document.querySelector(".stage");
  if (!top || !stage) return;
  const mk = (el, cls) => { const cv = document.createElement("canvas"); cv.className = cls; cv.setAttribute("aria-hidden", "true"); el.prepend(cv); return { cv, c: cv.getContext("2d"), w: 0, h: 0 }; };
  const sky = mk(top, "sky"), amb = mk(stage, "amb");
  // where the graph is (user, 17/12: no effect may go inside the diagram): every visible dot plus a wide margin,
  // painted on a mask at the canvas' size and cut out of the map effects. Painting it is dear (~15 ms for 5,000 dots),
  // so it is painted again only when the view has changed (hook() below listens to the overview's camera / renders and
  // the focus graph's viewport / renders): once the camera has come to rest, at most 4 times a second for other redraws
  // (layout running, hover), and once a second during a long camera move. While the camera moves, the last mask is moved
  // and scaled with it (from the graph → screen mapping then and now), so the bits never sit on the graph meanwhile.
  // Without those events (no graph yet): 4 times a second, as before.
  const mask = document.createElement("canvas"), mc = mask.getContext("2d");
  let maskAt = -1, maskDirty = true, viewMoved = false, movedAt = -1e9, maskKind = null, maskOx = 0, maskOy = 0, maskView = null;
  function buildMask() {
    const { w, h } = amb;
    if (mask.width !== w || mask.height !== h) { mask.width = w; mask.height = h; }
    mc.clearRect(0, 0, w, h); mc.fillStyle = "#000";
    const st = stage.getBoundingClientRect(), M = 30;                       // margin around each dot, screen px
    const sig = document.getElementById("sigma"), ov = window.__cmOverview, fc = window.__cmFocus;
    maskKind = null;
    if (sig && !sig.hidden && sig.offsetWidth && ov?.renderer) {
      const { renderer, graph } = ov, sr = sig.getBoundingClientRect(), ox = sr.left - st.left, oy = sr.top - st.top;
      graph.forEachNode((k) => {
        const d = renderer.getNodeDisplayData(k);
        if (!d || d.hidden) return;
        const p = renderer.framedGraphToViewport(d), r = (renderer.scaleSize(d.size) + M) / PX, x = (ox + p.x) / PX, y = (oy + p.y) / PX;
        if (x + r < -1 || y + r < -1 || x - r > w + 1 || y - r > h + 1) return;   // wholly off the canvas: paints nothing
        mc.beginPath(); mc.arc(x, y, r, 0, Math.PI * 2); mc.fill();
      });
      maskKind = renderer; maskOx = ox; maskOy = oy;
    } else if (fc && fc.container()?.offsetWidth && fc.elements().length) {
      const cr = fc.container().getBoundingClientRect(), ox = cr.left - st.left, oy = cr.top - st.top;
      fc.nodes(":visible").forEach((n) => {
        const b = n.renderedBoundingBox({ includeLabels: true });
        mc.fillRect((ox + b.x1 - M) / PX, (oy + b.y1 - M) / PX, (b.w + 2 * M) / PX, (b.h + 2 * M) / PX);
      });
      maskKind = fc; maskOx = ox; maskOy = oy;
    }
    maskView = view();
    maskAt = t; maskDirty = viewMoved = false;
  }
  // graph coordinates → mask px of the graph the mask was made from, as it is now: [a, b, c, d, e, f] (canvas transform
  // order). No layout read: the graph's place in the stage is the one measured when the mask was made.
  function view() {
    try {
      if (maskKind && maskKind === hookedR) {
        const f = (x, y) => maskKind.framedGraphToViewport({ x, y }), o = f(0, 0), i = f(1, 0), j = f(0, 1);
        return [(i.x - o.x) / PX, (i.y - o.y) / PX, (j.x - o.x) / PX, (j.y - o.y) / PX, (maskOx + o.x) / PX, (maskOy + o.y) / PX];
      }
      if (maskKind && maskKind === hookedC) {
        const z = maskKind.zoom(), p = maskKind.pan();
        return [z / PX, 0, 0, z / PX, (maskOx + p.x) / PX, (maskOy + p.y) / PX];
      }
    } catch { /* gone */ }
    return null;
  }
  // the old mask carried over to the view now: now ∘ then⁻¹, or null when it cannot be worked out
  function carry() {
    const v = view(), m = maskView;
    if (!v || !m) return null;
    const det = m[0] * m[3] - m[1] * m[2];
    if (!det) return null;
    const ia = m[3] / det, ib = -m[1] / det, ic = -m[2] / det, id = m[0] / det, ie = -(ia * m[4] + ic * m[5]), iff = -(ib * m[4] + id * m[5]);
    return [v[0] * ia + v[2] * ib, v[1] * ia + v[3] * ib, v[0] * ic + v[2] * id, v[1] * ic + v[3] * id, v[0] * ie + v[2] * iff + v[4], v[1] * ie + v[3] * iff + v[5]];
  }
  // listen to the graph views (both can be created or replaced later: checked on every tick, cheap)
  let hookedR = null, hookedC = null;
  const onMove = () => { maskDirty = viewMoved = true; movedAt = performance.now(); wake(); };
  const onDraw = () => { maskDirty = true; };
  function hook() {
    const r = window.__cmOverview?.renderer || null;
    if (r !== hookedR) {
      try { hookedR?.getCamera().off("updated", onMove); hookedR?.off("afterRender", onDraw); } catch { /* killed */ }
      hookedR = r; maskDirty = viewMoved = true;
      try { r?.getCamera().on("updated", onMove); r?.on("afterRender", onDraw); } catch { hookedR = null; }
    }
    const cy = window.__cmFocus || null;
    if (cy !== hookedC) {
      try { hookedC?.off("viewport", onMove); hookedC?.off("render", onDraw); } catch { /* destroyed */ }
      hookedC = cy; maskDirty = viewMoved = true;
      try { cy?.on("viewport", onMove); cy?.on("render", onDraw); } catch { hookedC = null; }
    }
  }
  const moving = () => performance.now() - movedAt < 150;
  const fit = (s) => {
    const r = s.cv.parentElement.getBoundingClientRect(), w = Math.max(1, Math.ceil(r.width / PX)), h = Math.max(1, Math.ceil(r.height / PX));
    if (s.w !== w || s.h !== h) { s.w = s.cv.width = w; s.h = s.cv.height = h; return true; }
    return false;
  };
  const block = () => document.documentElement.dataset.style === "block";
  const night = () => document.documentElement.dataset.theme === "dark";
  // what moves (positions in canvas px; spread over the width when the canvas is sized)
  const clouds = Array.from({ length: 7 }, (_, i) => ({ f: hash(i), y: 1 + Math.floor(hash(i + 9) * 6), u: hash(i + 3) < 0.4 ? 2 : 1, v: 1.4 + hash(i + 5) * 1.8, x: null }));
  const stars = Array.from({ length: 60 }, (_, i) => ({ f: hash(i + 20), y: hash(i + 70), p: hash(i + 120) * 6, big: hash(i + 170) < 0.12 }));
  const leaves = Array.from({ length: 4 }, (_, i) => ({ x: hash(i + 500), y: hash(i + 520), v: 3 + hash(i + 540) * 3, p: hash(i + 560) * 6, c: ["#6dbb44", "#e8a612", "#d63f2e", "#5fa83a"][i] }));
  const flies = Array.from({ length: 9 }, (_, i) => ({ x: hash(i + 700), y: hash(i + 720), a: hash(i + 740) * 6, p: hash(i + 760) * 6 }));
  let shoot = null, nextShoot = 6, fly = null, nextFly = 12, t = 0, gapAt = -1, gap = 0;
  const zz = [];
  // the middle of the widest stretch of header with no button over it (sun / moon and the sleeping miner go there)
  function findGap() {
    const hr = top.getBoundingClientRect(), xs = [];
    for (const el of top.children) { if (el === sky.cv) continue; const r = el.getBoundingClientRect(); if (r.width) xs.push([r.left - hr.left, r.right - hr.left]); }
    xs.sort((a, b) => a[0] - b[0]);
    let best = [0, 0], from = 0;
    for (const [l, r] of [...xs, [hr.width, hr.width]]) { if (l - from > best[1] - best[0]) best = [from, l]; from = Math.max(from, r); }
    gap = (best[0] + best[1]) / 2 / PX; gapAt = t;
  }
  // the parts of the sky that never move, painted once per size / theme / gap: behind the clouds and stars (sky bands,
  // sun / moon) and in front of them (the ground row, the sleeping miner); every frame just copies them
  const back = document.createElement("canvas"), bk = back.getContext("2d");
  const front = document.createElement("canvas"), fr = front.getContext("2d");
  let baked = "";
  function bake(w, h, gy, dark) {
    const key = `${w}x${h}${dark ? "n" : "d"}${Math.round(gap)}`;
    if (key === baked) return;
    baked = key;
    back.width = front.width = w; back.height = front.height = h;
    if (!dark) {
      const L = SKY.light, n = L.bands.length;
      L.bands.forEach((col, i) => R(bk, 0, Math.round(i * gy / n), w, gy, col));
      const sx = Math.round(gap), sr = 5;                                                   // the sun, half set
      for (let dy = -sr; dy <= 0; dy++) { const hw = Math.round(Math.sqrt(sr * sr - dy * dy)); R(bk, sx - hw, gy + dy, hw * 2 + 1, 1, L.sun); }
      for (let dy = -sr + 2; dy <= 0; dy++) { const hw = Math.round(Math.sqrt((sr - 2) * (sr - 2) - dy * dy)); R(bk, sx - hw, gy + dy, hw * 2 + 1, 1, L.sunCore); }
      for (let x = 0; x < w; x++) {
        R(fr, x, gy, 1, 1, hash(x) < 0.5 ? "#5fa83a" : "#55a034");
        R(fr, x, gy + 1, 1, 2, "#7a5234");
        if (hash(x + 3) < 0.35) R(fr, x, gy + 1, 1, 1, "#4f9130");
        else if (hash(x + 5) < 0.1) R(fr, x, gy + 2, 1, 1, "#5e3d24");
      }
    } else {
      const D = SKY.dark, n = D.bands.length;
      D.bands.forEach((col, i) => R(bk, 0, Math.round(i * gy / n), w, gy, col));
      const mx = Math.round(gap) + 10, my = 6;                                             // a crescent moon: a disc minus a shifted one
      disc(bk, mx, my, 4, D.moon); disc(bk, mx + 2, my - 1, 4, D.bands[0]);
      for (let x = 0; x < w; x++) {
        R(fr, x, gy, 1, 1, "#2b2f3a"); R(fr, x, gy + 1, 1, 2, "#3a3f4d");
        const r = hash(x + 1);
        if (r < 0.04) R(fr, x, gy + 1, 1, 1, "#4fd6d0"); else if (r < 0.07) R(fr, x, gy + 2, 1, 1, "#f2b632"); else if (r < 0.25) R(fr, x, gy + 1, 1, 1, "#454b5a");
      }
      sleepingMiner(fr, Math.round(gap) - 4, gy);                                          // evening: he sleeps there
    }
  }
  const walker = { x: -10, wait: 8, stop: 0, left: false };
  function drawSky(dt) {
    const { c, w, h } = sky, gy = h - 3;                // ground = the last 3 rows
    if (gapAt < 0 || t - gapAt > 1 || !dt) findGap();
    const dark = night();
    bake(w, h, gy, dark);
    c.drawImage(back, 0, 0);
    if (!dark) {
      const L = SKY.light;
      for (const k of clouds) {
        if (k.x == null) k.x = k.f * w;
        k.x += k.v * dt; if (k.x > w + 2) k.x = -9 * k.u;
        const u = k.u, x = k.x, y = k.y;
        R(c, x + 2 * u, y, 3 * u, u, L.cloud); R(c, x + u, y + u, 6 * u, u, L.cloud); R(c, x, y + 2 * u, 8 * u, u, L.cloud); R(c, x + u, y + 3 * u, 6 * u, u, L.cloudLow);
      }
      c.drawImage(front, 0, 0);
    } else {
      const D = SKY.dark;
      for (const s of stars) {
        const x = Math.floor(s.f * w), y = Math.floor(s.y * (gy - 1));
        c.globalAlpha = 0.3 + 0.6 * Math.abs(Math.sin(s.p + t * 0.9)); R(c, x, y, 1, 1, D.star);
        if (s.big && c.globalAlpha > 0.75) { R(c, x - 1, y, 3, 1, D.star); R(c, x, y - 1, 1, 3, D.star); }
      }
      c.globalAlpha = 1;
      if (dt) {
        nextShoot -= dt;
        if (!shoot && nextShoot < 0) { shoot = { x: rnd(w * 0.2, w * 0.9), y: rnd(0, 3), t: 0 }; nextShoot = rnd(9, 18); }
        if (shoot) {
          shoot.t += dt; const k = shoot.t / 0.8;
          for (let i = 0; i < 8; i++) { c.globalAlpha = (1 - i / 8) * (1 - k); R(c, shoot.x + shoot.t * 60 - i * 2, shoot.y + shoot.t * 22 - i * 0.7, 1, 1, i ? "#9fd8ff" : "#ffffff"); }
          c.globalAlpha = 1; if (k >= 1) shoot = null;
        }
      }
      c.drawImage(front, 0, 0);                         // the ground and the sleeping miner; a z drifts up now and then
      const hx = Math.round(gap) - 4;
      if (dt) {
        if (Math.random() < dt * 0.8) zz.push({ x: hx + 1, y: gy - 5, t: 0 });
        for (const z of zz) {
          z.t += dt; const zx = z.x + z.t * 3 + Math.sin(z.t * 3) * 1.5, zy = z.y - z.t * 4;
          c.globalAlpha = Math.max(0, 1 - z.t / 2.2);
          R(c, zx, zy, 3, 1, D_Z); R(c, zx + 1, zy + 1, 1, 1, D_Z); R(c, zx, zy + 2, 3, 1, D_Z);
        }
        c.globalAlpha = 1;
        while (zz.length && zz[0].t > 2.2) zz.shift();
      }
      walker.x = -10; walker.wait = rnd(6, 14); walker.left = false;    // morning: a new stroll soon
      return;
    }
    // the miner strolls along the ground now and then, stops to look around, walks on
    if (dt) {
      if (walker.wait > 0) walker.wait -= dt;
      else if (walker.stop > 0) walker.stop -= dt;
      else {
        walker.x += (walker.left ? -1 : 1) * 7 * dt;
        if (Math.random() < dt * 0.06) walker.stop = rnd(1.2, 2.5);      // about once every 15 s of walking
        if (walker.x > w + 8 || walker.x < -16) { walker.left = Math.random() < 0.5; walker.x = walker.left ? w + 6 : -10; walker.wait = rnd(25, 50); }
      }
    }
    if (dt && walker.wait <= 0) miniMiner(c, walker.x, gy, walker.stop > 0 ? 1 : Math.floor(t * 5) % 2, walker.left, night());
  }
  function drawMap(dt) {
    const { c, w, h } = amb;
    c.clearRect(0, 0, w, h);
    if (!dt) return;                                     // a still frame: the map ground stays plain
    const rest = !moving(), age = t - maskAt;
    if (maskAt < 0 || (rest && (viewMoved || (maskDirty && age > 0.25))) || (!rest && age > 1) || (!hookedR && !hookedC && age > 0.25)) buildMask();
    drawLife(c, w, h, dt);
    const m = viewMoved ? carry() : null;                // the camera moved since the mask was made: move it along
    c.globalCompositeOperation = "destination-out";
    if (m) { c.setTransform(m[0], m[1], m[2], m[3], m[4], m[5]); c.drawImage(mask, 0, 0); c.setTransform(1, 0, 0, 1, 0, 0); }
    else c.drawImage(mask, 0, 0);
    c.globalCompositeOperation = "source-over";
  }
  function drawLife(c, w, h, dt) {
    if (!night()) {
      for (const l of leaves) {
        l.y += (l.v / h) * dt; if (l.y > 1.02) { l.y = -0.02; l.x = Math.random(); }
        const x = l.x * w + Math.sin(t * 1.2 + l.p) * 5, y = l.y * h, f = Math.floor(t * 3 + l.p) % 2;
        R(c, x, y, f ? 2 : 1, f ? 1 : 2, l.c);
      }
      nextFly -= dt;
      if (!fly && nextFly < 0) { const left = Math.random() < 0.5; fly = { x: left ? w + 4 : -4, y: rnd(0.15, 0.8) * h, ph: rnd(0, 6), left }; }
      if (fly) {
        fly.x += (fly.left ? -9 : 9) * dt;
        const y = fly.y + Math.sin(t * 2.2 + fly.ph) * 6, wing = Math.floor(t * 8) % 2;
        R(c, fly.x, y, 1, 3, "#3a2a14");
        R(c, fly.x - 2, y + (wing ? 0 : 1), 2, wing ? 2 : 1, "#ec7a1c"); R(c, fly.x + 1, y + (wing ? 0 : 1), 2, wing ? 2 : 1, "#ec7a1c");
        if (fly.x > w + 6 || fly.x < -8) { fly = null; nextFly = rnd(20, 40); }
      }
    } else {
      for (const f of flies) {
        f.a += dt * 0.35;
        f.x = (f.x + Math.cos(f.a) * 3 * dt / w + 1) % 1; f.y = (f.y + Math.sin(f.a * 1.3) * 2 * dt / h + 1) % 1;
        const b = Math.max(0, Math.sin(t * 1.4 + f.p)), x = f.x * w, y = f.y * h;
        if (b <= 0.05) continue;
        c.globalAlpha = b * 0.3; R(c, x - 1, y - 1, 3, 3, "#d9f27a");
        c.globalAlpha = b; R(c, x, y, 1, 1, "#f4ffb0");
      }
      c.globalAlpha = 1;
    }
  }
  let dark = false;                                     // night(), read once a tick
  function step(dt) {
    t += dt;
    dark = night();
    hook();
    drawSky(dt); drawMap(dt);
  }

  /* the clock. Everything here moves 1–9 canvas px (3 screen px each) a second, so 12 frames a second shows the same
     pixels at the same moments give or take a frame; faster only while something quick is on screen: the walking miner or
     the butterfly (30 a second: their legs / wings flap 5–8 times a second), a shooting star or a moving graph camera
     (every frame: the star flies 60 px/s, and the mask has to follow the graph). Nothing runs while the page is hidden,
     the start screen covers it, effects are off or the look is not "block". */
  let running = false, timer = 0, req = 0, lastNow = 0, refit = false;
  const covered = () => document.hidden || document.body.classList.contains("starting");
  function interval() {
    if (shoot || moving()) return 0;
    if (fly || (!dark && walker.wait <= 0 && walker.stop <= 0)) return 1000 / 30;
    return 1000 / 12;
  }
  function schedule() {
    if (!running || timer || req || covered()) return;
    const wait = lastNow ? lastNow + interval() - performance.now() - 8 : 0;   // the frame after `wait` lands on time
    if (wait > 1) timer = setTimeout(() => { timer = 0; req = requestAnimationFrame(frame); }, wait);
    else req = requestAnimationFrame(frame);
  }
  function frame(now) {
    req = 0;
    if (!running || covered()) { lastNow = 0; return; }
    const dt = Math.min(0.25, lastNow ? Math.max(0.001, (now - lastNow) / 1000) : 0.016) * (window.cmFx?.speed || 1);
    lastNow = now;
    if (refit) { refit = false; if (fit(sky) | fit(amb)) maskAt = -1; }   // sized and drawn in one go: no blank frame
    step(dt);
    schedule();
  }
  function wake() {                                      // draw on the next frame (camera moved, theme changed, resized)
    if (!running || req || covered()) return;
    clearTimeout(timer); timer = 0;
    req = requestAnimationFrame(frame);
  }
  function halt() { clearTimeout(timer); cancelAnimationFrame(req); timer = req = 0; lastNow = 0; }
  sceneAdvance = (dt) => { if (running) step(dt); };
  function still() { if (!block()) return; fit(sky); fit(amb); drawSky(0); drawMap(0); }
  function update() {
    const move = block() && enabled();
    if (move && !running) { running = true; fit(sky); fit(amb); maskAt = -1; schedule(); }
    else if (!move && running) { running = false; halt(); }
    if (!move) still();
    else wake();
  }
  // the canvases follow their boxes, re-sized once the size has settled (not on every frame of a panel drag)
  let roT = 0;
  const resized = () => { roT = 0; if (running) { refit = true; wake(); } else if (fit(sky) | fit(amb)) still(); };
  new ResizeObserver(() => { clearTimeout(roT); roT = setTimeout(resized, 120); }).observe(top);
  new ResizeObserver(() => { clearTimeout(roT); roT = setTimeout(resized, 120); }).observe(stage);
  document.addEventListener("visibilitychange", () => { if (document.hidden) halt(); else schedule(); });
  new MutationObserver(() => { if (covered()) halt(); else schedule(); }).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  new MutationObserver(update).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-style"] });
  document.addEventListener("cm:fx", update);
  reduce.addEventListener?.("change", update);
  update();
}

/* A left-panel card folding like an old paper scroll (its ▾, "mẫu 4" 18/12): the body rolls up from its bottom edge
   into a solid paper tube that climbs to the title bar — the writing rolls inside, so the tube shows the plain back of
   the paper, lit round its curve (bands of the card's own colour), with a soft shadow on the sheet just above it. The
   tube grows with the paper wound into it. Folded, the tube stays under the title bar; opening unrolls it down.
   The caller has already set .closed; .rolling keeps the body shown meanwhile, .tubed while it rests folded.
   A second click mid-roll turns the roll round from where it is. */
const TUBE_BANDS = 10;
function tubeOf(sec) {
  if (!sec._tube) {
    const tube = document.createElement("div"), cast = document.createElement("div");
    tube.className = "fx-tube";
    cast.className = "fx-tube-cast";
    cast.innerHTML = "<i></i><i></i><i></i>";
    const bands = [];
    for (let j = 0; j < TUBE_BANDS; j++) { const b = document.createElement("i"); tube.appendChild(b); bands.push(b); }
    const shine = document.createElement("i");
    shine.className = "shine";
    tube.appendChild(shine);
    sec.append(cast, tube);
    sec._tube = { tube, cast, bands, shine };
  }
  return sec._tube;
}
// the size of the card's body at rest (open), measured with every inline style taken off
function bodyHeight(sec, body) {
  const was = sec.classList.contains("rolling");
  sec.classList.add("rolling");
  body.style.height = body.style.paddingTop = body.style.paddingBottom = body.style.overflow = body.style.boxSizing = "";
  const H = body.getBoundingClientRect().height;
  if (!was) sec.classList.remove("rolling");
  return H;
}
// a style on a tube part, written only when it changes (only drawTube / untube / tubePaint write these parts)
function put(el, k, v) { const c = el._put || (el._put = {}); if (c[k] !== v) { c[k] = v; el.style[k] = v; } }
// the tube's colours follow the card's colour: worked out when the card's colour can have changed (a new roll, a
// resting tube redrawn, the look / theme switched mid-roll), not on every frame (no getComputedStyle per frame)
const lookKey = () => document.documentElement.dataset.theme + "|" + document.documentElement.dataset.style;
function tubePaint(sec, t) {
  const card = hex(getComputedStyle(sec).backgroundColor);
  t.look = lookKey();
  if (t.card === card) return;
  t.card = card;
  put(t.tube, "background", mixc(card, "#000000", 0.3));
  t.bands.forEach((b, j) => {
    const a0 = Math.PI * j / TUBE_BANDS, a1 = Math.PI * (j + 1) / TUBE_BANDS;
    const lit = (0.45 + 0.55 * Math.sin((a0 + a1) / 2)) * (j < TUBE_BANDS / 2 ? 1 : 0.92);   // lit from the front, a little from above
    put(b, "background", mixc(card, "#000000", (1 - lit) * 0.55));
  });
  put(t.shine, "background", mixc(card, "#ffffff", 0.6));
}
// bodyTop = body.offsetTop, read once per roll by the caller (a layout read every frame would force a layout)
function drawTube(sec, body, H, at, bodyTop) {
  const t = tubeOf(sec);
  const R = Math.sqrt(16 + 1.4 * at * H / Math.PI) * clamp(at * 7);   // paper wound in so far → the tube's radius
  const F = H * (1 - at);                                               // flat paper still showing
  const pad = sec._pad ?? (sec._pad = parseFloat(getComputedStyle(body).paddingTop) || 0);
  const bodyH = Math.max(0, F + R * 1.85 - 3);
  // the tube's bottom edge lies on the card's bottom border (3 px under the body), so the card ends in the tube
  const top = bodyTop + bodyH + 3 - 2 * R;
  const bs = body.style;
  if (bs.boxSizing !== "border-box") bs.boxSizing = "border-box";
  if (bs.overflow !== "hidden") bs.overflow = "hidden";
  bs.height = bodyH.toFixed(1) + "px";
  bs.paddingTop = Math.min(pad, F).toFixed(1) + "px";
  if (bs.paddingBottom !== "0px") bs.paddingBottom = "0";
  const show = R > 0.5;
  put(t.tube, "display", show ? "block" : "none"); put(t.cast, "display", show ? "block" : "none");
  if (!show) return;
  if (t.card == null || t.look !== lookKey()) tubePaint(sec, t);
  const D = 2 * R, inner = Math.max(0, D - 6);
  put(t.tube, "top", top.toFixed(1) + "px"); put(t.tube, "height", D.toFixed(1) + "px"); put(t.tube, "borderRadius", R.toFixed(1) + "px");
  put(t.cast, "top", (top - 7).toFixed(1) + "px");
  t.bands.forEach((b, j) => {
    const a0 = Math.PI * j / TUBE_BANDS, a1 = Math.PI * (j + 1) / TUBE_BANDS;
    const y0 = inner * (1 - Math.cos(a0)) / 2, y1 = inner * (1 - Math.cos(a1)) / 2;
    put(b, "top", y0.toFixed(1) + "px"); put(b, "height", (y1 - y0 + 0.6).toFixed(1) + "px");
  });
  put(t.shine, "top", (inner * 0.22).toFixed(1) + "px"); put(t.shine, "height", Math.max(1, inner * 0.1).toFixed(1) + "px");
}
function untube(sec, body) {
  if (sec._tube) { put(sec._tube.tube, "display", "none"); put(sec._tube.cast, "display", "none"); }
  body.style.height = body.style.paddingTop = body.style.paddingBottom = body.style.overflow = body.style.boxSizing = "";
  sec.classList.remove("tubed");
}
function roll(sec, closing) {
  const body = sec.querySelector(".v-body");
  if (!body) return;
  const was = sec._roll;
  if (was) cancelAnimationFrame(was.raf);
  const H = was ? was.H : bodyHeight(sec, body);
  sec.classList.add("rolling");
  sec.classList.remove("tubed");
  const from = was ? was.at : closing ? 0 : 1, to = closing ? 1 : 0;   // how far rolled up (0 open … 1 folded)
  const ms = 900 * Math.abs(to - from) || 1, start = performance.now();
  const state = { at: from, raf: 0, H };
  sec._roll = state;
  const bodyTop = body.offsetTop;                    // the title bar above the body keeps its size while it rolls
  tubePaint(sec, tubeOf(sec));
  function step(now) {
    const k = clamp((now - start) / ms);
    state.at = from + (to - from) * (-(Math.cos(Math.PI * k) - 1) / 2);   // ease in-out (sine): even, no jerk
    drawTube(sec, body, H, state.at, bodyTop);
    if (k < 1) { state.raf = requestAnimationFrame(step); return; }
    sec._roll = null;
    sec.classList.remove("rolling");
    if (closing) sec.classList.add("tubed"); else untube(sec, body);
  }
  drawTube(sec, body, H, from, bodyTop);
  state.raf = requestAnimationFrame(step);
}
// folded cards at load, or after the effects / look / theme change: the resting tube (effects on) or none
function syncTubes() {
  for (const sec of document.querySelectorAll(".v-sec[data-sec]")) {
    if (sec._roll) continue;
    const body = sec.querySelector(".v-body");
    if (!body) continue;
    if (enabled() && sec.classList.contains("closed")) {
      const H = bodyHeight(sec, body);
      sec.classList.add("tubed");                 // positioned first: drawTube measures from the card
      tubePaint(sec, tubeOf(sec));
      drawTube(sec, body, H, 1, body.offsetTop);
    }
    else if (sec.classList.contains("tubed")) untube(sec, body);
  }
}
document.addEventListener("cm:fx", () => syncTubes());
new MutationObserver(() => syncTubes()).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-style"] });
reduce.addEventListener?.("change", () => syncTubes());

window.cmFx = {
  enabled,
  setEnabled(on) {
    localStorage.setItem("cm.fx", on ? "on" : "off");
    if (!on) { actors.clear(); parts = []; for (const l of locals) l.stop(); if (g) g.clearRect(0, 0, W, H); swapping = false; kick(); }
    document.dispatchEvent(new Event("cm:fx"));
  },
  pop, sparkle, loader, ambient, swapTheme, roll,
  // checking by eye in a hidden tab (no animation frames there): run the effects forward by `sec` seconds
  advance(sec) { for (let i = 0; i < Math.round(sec / 0.016); i++) { tick(0.016, performance.now() + i * 16); sceneAdvance?.(0.016); } },
};
document.dispatchEvent(new Event("cm:fx"));
scenery();


// a map built just before this page loaded (start screen or "Dựng lại"): blocks burst from the bottom
if (sessionStorage.getItem("cm.fx.built")) {
  sessionStorage.removeItem("cm.fx.built");
  setTimeout(() => {
    if (!enabled()) return;
    ensureLayer();
    const cols = ["#5fa83a", "#3b6fd8", "#f2b632", "#d63f2e", "#8a4cc6", "#4fd6d0", "#ffffff"];
    for (let i = 0; i < 5; i++) particles(parts, W * (0.3 + i * 0.1), H - 4, cols, 10, { dir: -Math.PI / 2, spread: 1.1, sp: 70, g: 90, life: 1.3, s: 2 });
    kick();
  }, 600);
}
