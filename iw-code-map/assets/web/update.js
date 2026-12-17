"use strict";
/* Desktop app only: "Có bản mới" card (bottom right) when GitHub has a newer release, its install dialog, and the
   "Phiên bản" part of the help dialog (check now, auto check on/off).
   The server answers /api/app-update only inside the app (app.py plugs it in); in the browser nothing shows.
   localStorage: cm.upd.auto ("off" = no automatic check), cm.upd.skip (version the card no longer offers). */
(function () {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const EVERY = 6 * 3600 * 1000;
  let info = null, timer = 0, loop = 0;

  const auto = () => localStorage.getItem("cm.upd.auto") !== "off";
  const skipped = () => info && localStorage.getItem("cm.upd.skip") === info.latest;
  const working = () => info && (info.state === "downloading" || info.state === "starting");
  const day = (iso) => { const d = iso && new Date(iso); return d && !isNaN(d) ? d.toLocaleDateString("vi-VN") : ""; };

  async function get(q) {
    const r = await fetch("/api/app-update" + (q ? "?" + q : ""));
    if (!r.ok) return null;          // not the app (404) or the server is busy
    return r.json();
  }
  function card() {
    const c = $("#updCard");
    c.hidden = !(info && info.available && !skipped());
    if (c.hidden) return;
    c.innerHTML = `<span class="upd-dot"></span><span>Có bản mới <b>${esc(info.latest)}</b></span>
      <button class="btn primary" id="updOpen">Xem</button><button class="icon-btn upd-x" id="updLater" title="Để sau">✕</button>`;
    $("#updOpen").addEventListener("click", () => dialog());
    $("#updLater").addEventListener("click", () => { c.hidden = true; });
    // vintage: a little chest opens above the card, once per new version
    if (sessionStorage.getItem("cm.upd.fx") !== info.latest) {
      sessionStorage.setItem("cm.upd.fx", info.latest);
      setTimeout(() => { const r = c.getBoundingClientRect(); window.cmFx?.play("chest", r.left + 40, r.top - 6, { z: 46 }); }, 900);
    }
  }
  function dialog(busy) {
    const m = $("#updModal");
    const date = day(info.published);
    const main = info.kind === "installer"
      ? `<button class="btn primary" id="updGo">Cài đặt (${info.mb} MB)</button>`
      : `<a class="btn primary" href="${esc(info.page)}">Tải từ GitHub</a>`;
    $("#updBody").innerHTML = `
      <p>CodeMap <b>${esc(info.latest)}</b>${date ? ` (phát hành ${esc(date)})` : ""} đã có. Bạn đang dùng ${esc(info.current)}.</p>
      ${info.notes ? `<div class="upd-notes">${esc(info.notes)}</div>` : ""}
      ${info.state === "error" ? `<div class="st-err">Cập nhật bị lỗi: ${esc(info.msg)}</div>` : ""}
      ${working() ? `<div class="st-bar"><i style="width:${info.progress || 3}%"></i></div>
        <p class="muted">${info.state === "starting" ? "Đang mở bộ cài. CodeMap sẽ tự đóng rồi mở lại bản mới."
          : `Đang tải ${info.progress || 0}% của ${info.mb} MB…`}</p>`
      : busy ? `<div class="st-err">${esc(busy)} Cài bây giờ thì việc đó bị dừng giữa chừng.</div>
        <div class="rebuild-actions">
          <button class="btn" data-close>Chờ xong đã</button>
          <button class="btn primary" id="updForce">Vẫn cài</button>
        </div>`
      : `<p class="muted">${info.kind === "installer"
          ? "Bấm Cài đặt: app tải bản mới, kiểm tra file, tự đóng, cài đè rồi mở lại. Bản đồ và cài đặt giữ nguyên."
          : "Bản này chưa có bộ cài tự cập nhật được. Tải bộ cài trên GitHub rồi chạy nó."}</p>
        <div class="rebuild-actions">
          <button class="btn" id="updSkip" title="Không nhắc bản này nữa (vẫn thấy khi bấm Kiểm tra cập nhật)">Bỏ qua bản này</button>
          ${info.kind === "installer" ? `<a class="btn" href="${esc(info.page)}">Xem trên GitHub</a>` : ""}
          ${main}
        </div>`}`;
    $("#updGo")?.addEventListener("click", () => install(false));
    $("#updForce")?.addEventListener("click", () => install(true));
    $("#updSkip")?.addEventListener("click", () => {
      localStorage.setItem("cm.upd.skip", info.latest);
      m.hidden = true;
      card();
    });
    m.hidden = false;
  }
  async function install(force) {
    try {
      const r = await fetch("/api/app-update-install", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ force }) });
      const j = await r.json();
      if (j.busy) return dialog(j.busy);
      if (!r.ok) throw new Error(j.error || r.statusText);
    } catch (e) {
      info = { ...info, state: "error", msg: e.message };
      dialog();
      return;
    }
    follow();
  }
  async function follow() {
    clearTimeout(timer);
    const j = await get("").catch(() => null);
    if (j) info = j;
    dialog();
    if (working()) timer = setTimeout(follow, 700);
  }

  /* ---------- help dialog: version, check now, auto check ---------- */
  function helpLine(text) { $("#updResult").textContent = text || ""; }
  async function checkNow() {
    const b = $("#updCheck");
    b.disabled = true;
    helpLine("Đang hỏi GitHub…");
    try {
      const j = await get("force=1");
      if (!j) throw new Error("Server không trả lời.");
      info = j;
      if (j.checkError) helpLine(j.checkError);
      else if (j.available) { helpLine(`Có bản mới ${j.latest}.`); $("#helpModal").hidden = true; dialog(); }
      else helpLine(`Đã là bản mới nhất (${j.current}).`);
      card();
    } catch (e) {
      helpLine(e.message);
    } finally {
      b.disabled = false;
    }
  }
  function schedule() {
    clearInterval(loop);
    if (!auto()) return;
    // a long-running app also finds releases published later
    loop = setInterval(async () => {
      const j = await get("").catch(() => null);
      if (j && !working()) { info = j; card(); }
    }, EVERY);
  }

  (async () => {
    try { info = await get(auto() ? "" : "peek=1"); } catch { info = null; }
    if (!info || !info.enabled) return;
    $("#updHelp").hidden = false;
    $("#updVer").innerHTML = `Bạn đang dùng CodeMap <b>${esc(info.current)}</b>`;
    $("#updAuto").checked = auto();
    $("#updAuto").addEventListener("change", (e) => {
      localStorage.setItem("cm.upd.auto", e.target.checked ? "on" : "off");
      schedule();
    });
    $("#updCheck").addEventListener("click", checkNow);
    card();
    schedule();
  })();
})();
