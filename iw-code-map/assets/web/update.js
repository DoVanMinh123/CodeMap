"use strict";
/* Desktop app only: "Có bản mới" card (bottom right) when GitHub has a newer release, and its install dialog.
   The server answers /api/app-update only inside the app (app.py plugs it in); in the browser nothing shows. */
(function () {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let info = null, timer = 0;

  async function get(force) {
    const r = await fetch("/api/app-update" + (force ? "?force=1" : ""));
    if (!r.ok) return null;          // not the app (404) or the server is busy
    return r.json();
  }
  function card() {
    const c = $("#updCard");
    c.hidden = !(info && info.available);
    if (c.hidden) return;
    c.innerHTML = `<span class="upd-dot"></span><span>Có bản mới <b>${esc(info.latest)}</b></span>
      <button class="btn primary" id="updOpen">Xem</button><button class="icon-btn upd-x" id="updLater" title="Để sau">✕</button>`;
    $("#updOpen").addEventListener("click", dialog);
    $("#updLater").addEventListener("click", () => { c.hidden = true; });
  }
  function dialog() {
    const m = $("#updModal");
    const busy = info.state === "downloading" || info.state === "starting";
    $("#updBody").innerHTML = `
      <p>CodeMap <b>${esc(info.latest)}</b> đã có (bạn đang dùng ${esc(info.current)}).</p>
      ${info.notes ? `<div class="upd-notes">${esc(info.notes)}</div>` : ""}
      ${info.state === "error" ? `<div class="st-err">Cập nhật bị lỗi: ${esc(info.msg)}</div>` : ""}
      ${busy ? `<div class="st-bar"><i style="width:${info.progress || 3}%"></i></div>
        <p class="muted">${info.state === "starting" ? "Đang mở bộ cài. CodeMap sẽ tự đóng rồi mở lại bản mới."
          : `Đang tải ${info.progress || 0}%${info.mb ? ` của ${info.mb} MB` : ""}…`}</p>`
      : `<p class="muted">Bấm Cài đặt: app tải bản mới (${info.mb || "?"} MB), tự đóng, cài đè rồi mở lại. Bản đồ và
          cài đặt giữ nguyên. Đang hỏi AI hoặc đang dựng bản đồ thì chờ xong rồi hãy cài.</p>
        <div class="rebuild-actions">
          <a class="btn" href="${esc(info.page)}">Xem trên GitHub</a>
          <button class="btn primary" id="updGo">Cài đặt</button>
        </div>`}`;
    $("#updGo")?.addEventListener("click", install);
    m.hidden = false;
  }
  async function install() {
    try {
      const r = await fetch("/api/app-update-install", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const j = await r.json();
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
    const j = await get(false).catch(() => null);
    if (j) info = j;
    dialog();
    if (info.state === "downloading" || info.state === "starting") timer = setTimeout(follow, 700);
  }

  (async () => {
    try { info = await get(false); } catch { info = null; }
    if (!info || !info.enabled) return;
    card();
    // a long-running app also finds releases published later
    setInterval(async () => {
      const j = await get(false).catch(() => null);
      if (j && !(info.state === "downloading" || info.state === "starting")) { info = j; card(); }
    }, 3 * 3600 * 1000);
  })();
})();
