"use strict";
/* An AI outside CodeMap (Claude Code / Codex through MCP, scripts/mcp_server.py) and this page:
   - the page keeps one request waiting on /api/ui-next and does what comes back: show a node / a file, say what is shown
   - "Kết nối AI" in the help dialog: connect / disconnect Claude Code and Codex
   localStorage cm.ai.show = "off": the user does not want an AI to touch this window. Uses app.js's functions. */
(function () {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const page = Math.random().toString(36).slice(2) + Date.now().toString(36);
  const allowed = () => localStorage.getItem("cm.ai.show") !== "off";
  const post = (path, body, signal) => fetch("/api/" + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  const until = async (ok, ms) => { for (const end = Date.now() + ms; Date.now() < end; await wait(60)) if (ok()) return true; return ok(); };
  const OFF = { ok: false, text: "Người dùng đã tắt 'Cho AI điều khiển cửa sổ này' trong CodeMap (nút ? → Kết nối AI)." };

  /* ---------- what an AI may do here ---------- */
  function toast(who, what, how = "vừa mở") {        // the user must see who moved their screen
    $("#aiToast")?.remove();
    const t = document.createElement("div");
    t.id = "aiToast"; t.className = "ai-toast"; t.setAttribute("role", "status");
    t.innerHTML = `<span><b>${esc(who || "AI")}</b> ${how} <b>${esc(what)}</b> cho bạn xem</span><button class="icon-btn" title="Đóng">✕</button>`;
    t.querySelector("button").addEventListener("click", () => t.remove());
    ($(".stage") || document.body).appendChild(t);
    setTimeout(() => t.remove(), 7000);
  }
  const actions = {
    state: () => ({ ok: true, mode: state.mode, tab: state.tab, selected: state.selected || (state.mode === "focus" ? state.center : null),
      start: !$("#start").hidden, file: $("#codeModal").hidden ? null : $("#codeFile").textContent }),
    may_open: () => ({ ok: true }),
    async show(a) {
      if (!$("#start").hidden) {     // the start screen covers the map
        const x = $("#stClose");
        if (!x) return { ok: false, text: "CodeMap đang ở màn chọn project, chưa có bản đồ để xem (vừa dựng xong thì chờ vài giây để cửa sổ nạp)." };
        x.click();
      }
      if (!(await until(() => state.meta && ov, 6000))) return { ok: false, text: "Bản đồ trong CodeMap chưa tải xong. Thử lại sau vài giây." };
      $(".bd-dlg .bd-x")?.click();   // Mực is in the middle of something: it steps aside
      for (const m of ["#codeModal", "#helpModal", "#rebuildModal"]) $(m).hidden = true;
      if (a.file) {
        const s = await api("file", { f: a.file }).catch(() => null);
        if (!s || s.missing) return { ok: false, text: `Không có file ${a.file} trong project (đường dẫn tính từ gốc repo).` };
        await openFile(a.file, a.line || 0);
        toast(a.who, a.file.split("/").pop() + (a.line ? ":" + a.line : ""));
        return { ok: true, text: `Đã mở ${a.file}${a.line ? ":" + a.line : ""} trong CodeMap.` };
      }
      let n;
      try { n = (await api("node", { id: a.id })).node; } catch { return { ok: false, text: `Bản đồ đang hiện trong CodeMap chưa có ${a.id} (bản đồ mới dựng thì vài giây nữa cửa sổ tự nạp).` }; }
      let where = "Quanh một nút";
      // code / usages: stay in the mode the user is in
      if (a.view === "around" || (a.view !== "overview" && state.mode === "focus")) await loadCenter(n.id, true);
      else {
        if (state.mode !== "overview") await setMode("overview", null);
        await until(() => ov.ready(), 6000);
        if (ov.ready() && ov.jumpTo(n.id, n.c)) { where = "Toàn cảnh"; selectNode(n); writeHash(true); }
        else await loadCenter(n.id, true);     // not on the whole-project map
      }
      if (a.view === "usages") { setTab("code"); where += ", tab Code (các chỗ dùng)"; }
      else if (state.tab === "chat") setTab("info");
      if (a.view === "code") { await openCode(n.id, a.line || 0); where = "hộp code"; }
      toast(a.who, label(n));
      return { ok: true, text: `Đã mở ${label(n)} (${fileLine(n)}) trong CodeMap: ${where}.` };
    },
  };
  const got = [];          // ids of the last commands received: told to the server, which sends the others again
  async function run(c) {
    if (c.id && got.includes(c.id)) return;
    if (c.id && got.push(c.id) > 50) got.shift();
    if (c.action === "reload") {     // an AI opened another project
      if (leaving) return;
      leaving = true;
      const a = c.args || {};
      if (a.project) window.cmStart.remember(a.project);   // now: chat.js reads the chat before the project is known
      sessionStorage.setItem("cm.ai.opened", JSON.stringify([a.who, a.name]));
      history.replaceState(null, "", location.pathname);
      location.reload();
      return;
    }
    let r;
    try { r = !allowed() ? OFF : actions[c.action] ? await actions[c.action](c.args || {}) : { ok: false, text: "Cửa sổ CodeMap này không có chức năng đó." }; }
    catch (e) { r = { ok: false, text: "CodeMap gặp lỗi: " + e.message }; }
    post("ui-done", { ...r, id: c.id }).catch(() => {});
  }

  /* ---------- waiting for commands ---------- */
  // Only one tab of this address waits, the one looked at last (a Web Lock it takes over): a browser allows 6
  // connections per address, and every waiting tab would keep one of them busy.
  let focus = Date.now(), ctl = null, turn = 0, leaving = false;
  const shown = () => (state.meta ? `${state.meta.root}/${state.meta.project}` : "");
  async function loop(me) {
    while (!state.meta && $("#start").hidden) await wait(200);
    for (let miss = 0; me === turn && !leaving;) {
      ctl = new AbortController();
      try {
        const r = await post("ui-next", { page, focus, shown: shown(), got }, ctl.signal);
        if (r.status === 404) return;      // an older server
        if (!r.ok) throw new Error(r.statusText);
        for (const c of (await r.json()).cmds || []) run(c);
        miss = 0;
      } catch (e) {
        if (e.name !== "AbortError") await wait(Math.min(15000, 2000 * ++miss));   // the server is gone or restarting
      }
    }
  }
  async function lead(steal) {
    const me = ++turn;
    ctl?.abort();
    if (!navigator.locks) return loop(me);
    try { await navigator.locks.request("cm.ai", { steal }, () => (me === turn ? loop(me) : null)); }
    catch {
      if (me !== turn || leaving) return;
      ctl?.abort();                  // another tab took over: wait in line until it closes
      post("ui-bye", { page }).catch(() => {});
      lead(false);
    }
  }
  lead(!document.hidden);
  const looked = () => { focus = Date.now(); lead(true); };
  addEventListener("focus", looked);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) looked(); });
  try {
    const [who, name] = JSON.parse(sessionStorage.getItem("cm.ai.opened") || "[]");
    sessionStorage.removeItem("cm.ai.opened");
    if (name) toast(who, "project " + name, "vừa chuyển sang");
  } catch { /* not ours */ }
  addEventListener("pagehide", () => navigator.sendBeacon("/api/ui-bye", new Blob([JSON.stringify({ page })], { type: "application/json" })));

  /* ---------- "Kết nối AI" in the help dialog ---------- */
  const TEXT = {
    none: ["Chưa có trên máy", ""], off: ["Chưa nối", "Kết nối"], on: ["Đã nối", "Gỡ"], half: ["Chưa nối với app Claude", "Nối nốt"],
    moved: ["Đang nối tới bản CodeMap khác", "Nối bản này"], taken: ["Tên codemap đang do MCP khác dùng", ""],
  };
  const box = $("#aiList"), msg = $("#aiMsg");
  function draw(engines) {
    box.innerHTML = engines.map((e) => {
      const [st, btn] = TEXT[e.state] || TEXT.none;
      return `<div class="ai-row"><b>${esc(e.label)}</b><span class="ai-st ${e.state}">${st}</span>`
        + (btn ? `<button class="btn${e.state === "on" ? "" : " primary"}" data-ai="${esc(e.id)}" data-on="${e.state === "on" ? "" : "1"}">${btn}</button>` : "") + `</div>`;
    }).join("");
  }
  async function load() {
    try { draw((await api("connect")).engines); } catch (e) { box.textContent = "Không đọc được: " + e.message; }
  }
  box.addEventListener("click", async (ev) => {
    const b = ev.target.closest("button[data-ai]");
    if (!b) return;
    box.querySelectorAll("button").forEach((x) => (x.disabled = true));
    msg.textContent = b.dataset.on ? "Đang nối…" : "Đang gỡ…";
    try {
      const j = await (await post("connect", { engine: b.dataset.ai, on: !!b.dataset.on })).json();
      msg.textContent = j.text || j.error || "";
      if (j.engines) draw(j.engines); else load();
    } catch (e) { msg.textContent = "Không gửi được: " + e.message; load(); }
  });
  const sw = $("#aiShow");
  sw.checked = allowed();
  sw.addEventListener("change", () => localStorage.setItem("cm.ai.show", sw.checked ? "on" : "off"));
  new MutationObserver(() => { if (!$("#helpModal").hidden) load(); }).observe($("#helpModal"), { attributes: true, attributeFilter: ["hidden"] });
})();
