/* Pixel effects of the vintage look (pixelfx, MIT: vendor/pixelfx) + the light / dark switch animation.
   A module: the classic scripts call window.cmFx?.… (nothing happens until it has loaded, or when effects are off).
   Effects play only in the vintage look, when "Hiệu ứng" is on (localStorage cm.fx) and Windows does not ask for
   less motion. Each effect draws into its own small canvas, scaled up with crisp pixels, that ignores the mouse. */
import { createFrame, clearFrame, createFx, composite } from "./vendor/pixelfx/src/core/index.js";

const BASE = "./vendor/pixelfx/src/fx/";
// warm vintage ramps (dark → bright): ink, rust, brick, mustard, gold, cream
const GOLD = ["#3b2f22", "#6b4a1f", "#b5523b", "#d9a441", "#f2c94c", "#fff3c4", "#ffffff"];
const PAPER = ["#b5523b", "#d9a441", "#4f7a5a", "#2f5d7c", "#7a5c8e", "#d99a8b", "#efe4cc"];
const LIB = {
  burst:     { path: "pickups/collect-burst", opts: { palette: GOLD }, scale: 1.6 },
  confetti:  { path: "ui/confetti", opts: { palette: PAPER }, scale: 2.4 },
  chest:     { path: "pickups/chest-open", scale: 1.4 },
  rune:      { path: "arcane/rune-circle", opts: { palette: GOLD }, scale: 1.5 },
  fireflies: { path: "weather/fireflies", layer: "front" },
  leaves:    { path: "weather/falling-leaves", layer: "front" },
  stars:     { path: "weather/shooting-stars", layer: "front" },
  sun:       { path: "holy/sunburst", opts: { palette: GOLD }, scale: 2.2 },
};
const mods = new Map();
const load = (name) => {
  if (!mods.has(name)) mods.set(name, import(BASE + LIB[name].path + ".js"));
  return mods.get(name);
};

const reduce = matchMedia("(prefers-reduced-motion: reduce)");
function enabled() {
  return document.documentElement.dataset.style === "vintage" && localStorage.getItem("cm.fx") !== "off" && !reduce.matches;
}

/* ---------- running effects: one animation loop for all ---------- */
const live = new Set();
let last = 0, raf = 0;
function frameLoop(now) {
  const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016);
  last = now;
  for (const e of live) {
    e.fx.update(dt);
    clearFrame(e.frame);
    e.fx.draw(e.frame, e.layer);
    composite(e.frame, e.img.data, null);
    e.ctx.putImageData(e.img, 0, 0);
    if (e.fx.done() || !e.canvas.isConnected) { e.canvas.remove(); live.delete(e); }
  }
  raf = live.size ? requestAnimationFrame(frameLoop) : 0;
  if (!raf) last = 0;
}

/**
 * Play an effect with its origin at (x, y). Viewport pixels, or the parent's pixels when opts.parent is given.
 * opts: { scale, parent, cover (fill the parent's width, sit on its bottom), opacity, z, ...effect options }.
 * Returns a handle { stop() } (loops fade out), or null when effects are off.
 */
async function play(name, x, y, opts = {}) {
  if (!enabled() || !LIB[name]) return null;
  const def = LIB[name];
  let mod;
  try { mod = await load(name); } catch { return null; }
  if (!enabled()) return null;
  const { scale: sc, parent, cover, opacity, z, ...rest } = opts;
  const meta = mod.meta || {};
  const [w, h] = meta.size || [64, 64], [ox, oy] = meta.origin || [w / 2, h / 2];
  const scale = sc || def.scale || 2;
  // cover: side by side copies (other seeds) along the parent's bottom edge, small pixels, as wide as the parent
  const box = parent ? parent.getBoundingClientRect() : null;
  const spots = [];
  if (cover && box) {
    const n = Math.max(1, Math.ceil(box.width / (w * scale)));
    for (let i = 0; i < n; i++) spots.push([(i + 0.5) * w * scale, box.height, i]);
  } else spots.push([x, y, 0]);
  const made = spots.map(([px, py, i]) => {
    const canvas = document.createElement("canvas");
    canvas.width = w; canvas.height = h;
    canvas.className = "fx-canvas";
    Object.assign(canvas.style, {
      position: parent ? "absolute" : "fixed", left: `${Math.round(px - ox * scale)}px`, top: `${Math.round(py - oy * scale)}px`,
      width: `${w * scale}px`, height: `${h * scale}px`, opacity: opacity ?? "", zIndex: z ?? "",
    });
    (parent || document.body).appendChild(canvas);
    const o = { x: 0, y: 0, ...(def.opts || {}), ...rest };
    if (i) o.seed = (o.seed ?? mod.meta?.options?.seed ?? 1) + i * 7;
    const e = { canvas, ctx: canvas.getContext("2d"), img: new ImageData(w, h), frame: createFrame(w, h, -ox, -oy),
      fx: createFx(mod, o), layer: def.layer };
    live.add(e);
    return e;
  });
  if (!raf) raf = requestAnimationFrame(frameLoop);
  return {
    canvas: made[0].canvas,
    stop() { made.forEach((e) => e.fx.stop()); },
    remove() { made.forEach((e) => { e.canvas.remove(); live.delete(e); }); },
  };
}

/** At an element's centre (viewport coordinates). */
function playAt(name, el, opts) {
  if (!el) return Promise.resolve(null);
  const r = el.getBoundingClientRect();
  return play(name, r.left + r.width / 2, r.top + r.height / 2, opts);
}

/**
 * Switch light / dark: apply() changes the page; the new look opens as a circle growing from the button, then
 * shooting stars (to dark) or a sun burst (to light) at the button. Without effects: apply() at once.
 */
function swapTheme(apply, btn, toDark) {
  if (!enabled() || !document.startViewTransition || !btn) { apply(); return; }
  const r = btn.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  const R = Math.hypot(Math.max(cx, innerWidth - cx), Math.max(cy, innerHeight - cy));
  document.documentElement.classList.add("theme-swap");
  // apply() at once: waiting for animation frames here would hang (the page does not paint during the update)
  // and abort the transition. The new look is shown live, so the maps redrawing a frame later still appear.
  const vt = document.startViewTransition(() => { apply(); });
  vt.ready.then(() => {
    document.documentElement.animate(
      { clipPath: [`circle(0px at ${cx}px ${cy}px)`, `circle(${R}px at ${cx}px ${cy}px)`] },
      { duration: 950, easing: "cubic-bezier(.65,0,.25,1)", pseudoElement: "::view-transition-new(root)" });
  }).catch(() => {});
  vt.finished.finally(() => {
    document.documentElement.classList.remove("theme-swap");
    if (toDark) {
      play("stars", innerWidth / 2, 190, { scale: Math.max(2, Math.ceil(innerWidth / 320)), z: 70 }).then((h) => h && setTimeout(() => h.stop(), 2600));
    } else play("sun", cx, cy, { z: 70 }).then((h) => h && setTimeout(() => h.stop(), 1400));
  });
}

window.cmFx = {
  enabled,
  setEnabled(on) {
    localStorage.setItem("cm.fx", on ? "on" : "off");
    if (!on) for (const e of live) { e.canvas.remove(); live.delete(e); }
    document.dispatchEvent(new Event("cm:fx"));
  },
  play, playAt, swapTheme,
};
document.dispatchEvent(new Event("cm:fx"));

// a map built just before this page loaded (start screen or "Dựng lại"): a little celebration
if (sessionStorage.getItem("cm.fx.built")) {
  sessionStorage.removeItem("cm.fx.built");
  setTimeout(() => play("confetti", innerWidth / 2, innerHeight - 40, { z: 70 }), 700);
}
