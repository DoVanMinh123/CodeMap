"use strict";
/* Start screen: pick a Unity project, build its map (with progress), see / delete maps, change where maps live.
   Shown when no map is open, or from the header's project button. Works in the app window (native folder picker
   through pywebview) and in a browser (type the path). After a project opens with a map, the page reloads. */
(function () {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = $("#start");
  let info = null, poll = 0, pollGen = 0, warn = [];

  async function call(path, body) {
    const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const r = await fetch("/api/" + path, opt);
    let j = {};
    try { j = await r.json(); } catch { /* not JSON */ }
    if (!r.ok) throw new Error(j.error || r.statusText);
    return j;
  }
  const when = (g) => {
    const m = /^(\d{4})-(\d\d)-(\d\d)[T ](\d\d:\d\d)/.exec(g || "");
    return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}` : "";
  };
  // the app window injects window.pywebview a moment after the page loads
  function appApi() {
    if (window.pywebview?.api) return Promise.resolve(window.pywebview.api);
    if (!info?.app) return Promise.resolve(null);
    return new Promise((res) => {
      const t = setTimeout(() => res(window.pywebview?.api || null), 3000);
      window.addEventListener("pywebviewready", () => { clearTimeout(t); res(window.pywebview.api); }, { once: true });
    });
  }
  // a different project than last time: the chat of the old one must not show here; it is put aside and comes back
  // with its project (the last 3)
  function rememberProject(p) {
    const old = localStorage.getItem("cm.project"), aside = "cm.chat@";
    if (!p || old === p) return;
    const chat = localStorage.getItem("cm.chat");
    let back = null;
    try { back = JSON.parse(localStorage.getItem(aside + p) || "null")?.v || null; } catch { /* not ours */ }
    localStorage.removeItem("cm.chat");
    localStorage.removeItem(aside + p);
    const time = (k) => { try { return JSON.parse(localStorage.getItem(k)).t || 0; } catch { return 0; } };
    Object.keys(localStorage).filter((k) => k.startsWith(aside)).sort((a, b) => time(b) - time(a)).slice(2).forEach((k) => localStorage.removeItem(k));
    try {
      if (back) localStorage.setItem("cm.chat", back);
      if (chat && old) localStorage.setItem(aside + old, JSON.stringify({ t: Date.now(), v: chat }));
    } catch { /* storage full: the old chat is not kept */ }
    localStorage.setItem("cm.project", p);
  }

  /* ---------- screens ---------- */
  // block-look effects on this screen: drifting clouds (day) / stars (night), blocks stacking while a map builds
  let ambient = null, loader = null;
  function startAmbient() {
    stopAmbient();
    if (!el.hidden) ambient = window.cmFx?.ambient(el) || null;
  }
  function stopAmbient() { ambient?.remove(); ambient = null; }
  function show(view) {
    el.hidden = false;
    document.body.classList.add("starting");
    render(view);
    startAmbient();
  }
  function hide() {
    el.hidden = true;
    document.body.classList.remove("starting");
    stopAmbient(); loader?.stop(); loader = null;
  }
  document.addEventListener("cm:theme", () => { if (!el.hidden) startAmbient(); });
  document.addEventListener("cm:fx", () => { if (!el.hidden && !ambient) startAmbient(); });
  function render(view) {
    const canClose = info.hasMap;
    const head = `<div class="st-head">
      <span class="logo big"><i class="ic ic-logo">◈</i></span>
      <div><div class="st-title">CodeMap</div><div class="st-sub">Bản đồ code Unity: ai gọi gì, sửa chỗ này chạm tới đâu.</div></div>
      ${canClose ? `<button class="icon-btn st-x" id="stClose" title="Quay lại ${esc(info.name)} (Esc)"><i class="ic ic-close">✕</i></button>` : ""}
    </div>`;
    el.innerHTML = `<div class="st-box">${head}<div id="stBody"></div><div class="st-msg" id="stMsg" hidden></div></div>`;
    $("#stClose")?.addEventListener("click", hide);
    if (view === "build") renderBuild(); else renderList();
  }
  function msg(text, bad = true) {
    const m = $("#stMsg");
    if (!m) return;
    m.hidden = !text;
    m.className = "st-msg" + (bad ? " bad" : "");
    m.textContent = text || "";
  }

  function renderList() {
    const items = info.projects || [];
    const rows = items.map((p, i) => {
      const badge = !p.exists ? `<span class="st-badge gone">Không thấy thư mục</span>`
        : p.map ? `<span class="st-badge ok">Bản đồ ${esc(when(p.generated))}${p.mb ? ` · ${p.mb} MB` : ""}</span>`
          : `<span class="st-badge">Chưa có bản đồ</span>`;
      return `<div class="st-row${p.current ? " cur" : ""}" data-i="${i}">
        <button class="st-open" data-i="${i}" ${p.exists ? "" : "disabled"} title="${p.exists ? "Mở project này" : "Thư mục không còn"}">
          <span class="st-name">${esc(p.name)}${p.current ? ` <span class="st-cur">đang mở</span>` : ""}</span>
          <span class="st-path">${esc(p.project)}</span>
          ${badge}
        </button>
        ${p.map && !p.current ? `<button class="icon-btn st-del" data-i="${i}" title="Xóa bản đồ của project này (không đụng tới project)">🗑</button>` : ""}
      </div>`;
    }).join("");
    $("#stBody").innerHTML = `
      <div class="st-card">
        <div class="st-card-t">Mở project Unity</div>
        <p class="st-p">Chọn thư mục project (có <code>Assets</code> và <code>ProjectSettings</code>) hoặc thư mục repo chứa nó.</p>
        <div class="st-pick">
          ${info.app ? `<button class="btn primary" id="stPick">Chọn thư mục…</button><span class="st-or">hoặc dán đường dẫn</span>` : ""}
          <input id="stPath" type="text" spellcheck="false" placeholder="${info.platform === "darwin" ? "/Users/tên/đường/dẫn/project-unity" : "C:\\đường\\dẫn\\project-unity"}">
          <button class="btn" id="stGo">Mở</button>
        </div>
      </div>
      <div class="st-card">
        <div class="st-card-t">Project gần đây</div>
        ${rows || `<p class="st-p muted">Chưa có. Mở một project ở trên để bắt đầu.</p>`}
      </div>
      <div class="st-foot">
        <span>Bản đồ lưu ở <code title="${esc(info.homeSource)}">${esc(info.home)}</code></span>
        ${info.homeFixed ? `<span class="muted">(đặt bằng biến môi trường IW_CODEMAP_HOME)</span>`
          : `<button class="linkish" id="stHome">Đổi chỗ…</button>`}
        ${info.version ? `<span class="st-ver">CodeMap ${esc(info.version)}</span>` : ""}
      </div>`;
    $("#stPick")?.addEventListener("click", pick);
    $("#stGo").addEventListener("click", () => open($("#stPath").value));
    $("#stPath").addEventListener("keydown", (e) => { if (e.key === "Enter") open($("#stPath").value); });
    el.querySelectorAll(".st-open").forEach((b) => b.addEventListener("click", () => open(items[+b.dataset.i].project)));
    el.querySelectorAll(".st-del").forEach((b) => b.addEventListener("click", () => forget(items[+b.dataset.i])));
    $("#stHome")?.addEventListener("click", moveHome);
  }

  function renderBuild(st) {
    const busy = st && (st.state === "building" || st.state === "waiting");
    const failed = st && st.state === "error";
    const step = !st ? 0 : st.state === "waiting" ? 3 : st.step || 0;
    const steps = ["Đọc code C#", "Nối dây Unity", "Chuẩn bị để xem"].map((t, i) =>
      `<li class="${step > i + 1 ? "done" : step === i + 1 ? "on" : ""}">${t}</li>`).join("");
    $("#stBody").innerHTML = `
      <div class="st-card">
        <div class="st-card-t">${esc(info.name)}</div>
        <div class="st-path">${esc(info.project)}</div>
        ${warn.map((w) => `<div class="st-warn">${esc(w)}</div>`).join("")}
        ${busy ? `
          <div class="st-loader block-only" id="stLoader"></div>
          <ol class="st-steps">${steps}</ol>
          <div class="st-bar"><i style="width:${step <= 1 ? 5 + Math.min(st.seconds, 80) * 0.6 : step === 2 ? 72 : 93}%"></i></div>
          <div class="st-line">${esc(st.line || "")}</div>
          <p class="st-p muted">Đang dựng bản đồ · ${st.seconds}s. Lần đầu mất khoảng 1–2 phút; xong tự mở.</p>`
        : failed ? `
          <div class="st-err"><b>Dựng bản đồ bị lỗi.</b> ${esc(st.msg)}</div>
          ${st.log ? `<details class="st-log"><summary>Xem chi tiết</summary><pre>${esc(st.log)}</pre></details>` : ""}
          <div class="st-actions"><button class="btn" id="stOther">Chọn project khác</button><button class="btn primary" id="stBuild">Thử lại</button></div>`
        : `
          <p class="st-p">Project này chưa có bản đồ. Dựng lần đầu mất khoảng <b>1–2 phút</b> (project cỡ 4 nghìn class), bản đồ
          chiếm khoảng <b>130 MB</b> ở thư mục lưu bản đồ. Không ghi gì vào project.</p>
          <div class="st-actions"><button class="btn" id="stOther">Chọn project khác</button><button class="btn primary" id="stBuild">Dựng bản đồ</button></div>`}
      </div>`;
    $("#stBuild")?.addEventListener("click", build);
    $("#stOther")?.addEventListener("click", async () => { await refresh(); render("list"); });
    // the block loader keeps running across progress redraws (its canvas moves into the new slot)
    const slot = $("#stLoader");
    if (!slot) { loader?.stop(); loader = null; }
    else {
      if (!loader) loader = window.cmFx?.loader(slot) || null;
      else if (loader.canvas) slot.appendChild(loader.canvas);
      loader?.step(step);
    }
  }

  /* ---------- actions ---------- */
  async function refresh() { info = await call("app"); return info; }

  async function pick() {
    const api = await appApi();
    if (!api) { msg("Không mở được hộp chọn thư mục. Dán đường dẫn vào ô bên cạnh."); return; }
    const folder = await api.pick_folder();
    if (folder) open(folder);
  }
  async function open(folder) {
    folder = (folder || "").trim().replace(/^"(.*)"$/, "$1");
    if (!folder) { msg("Chọn hoặc dán đường dẫn thư mục project."); return; }
    msg("Đang mở…", false);
    el.classList.add("busy");
    try {
      const r = await call("open", { project: folder });
      warn = r.warn || [];
      rememberProject(r.project);
      if (r.hasMap) { location.hash = ""; location.reload(); return; }
      await refresh();
      render("build");
      watchBuild();
    } catch (e) {
      // the server keeps the old project open when a new one fails; show what is open now
      try { await refresh(); render(info.project && !info.hasMap ? "build" : "list"); } catch { /* server gone */ }
      msg(e.message);
    } finally {
      el.classList.remove("busy");
    }
  }
  async function build() {
    try {
      await call("rebuild", {});
    } catch (e) { msg(e.message); return; }
    renderBuild({ state: "building", step: 0, seconds: 0, line: "Bắt đầu…" });
    watchBuild();
  }
  function watchBuild() {
    clearTimeout(poll);
    const gen = ++pollGen;   // a newer watchBuild() ends this loop, even while its fetch is still out
    let still = false;       // nothing runs here: look now and then, an AI or a terminal may build the map
    const tick = async () => {
      if (gen !== pollGen) return;
      let st;
      try { st = await call("status"); } catch { if (gen === pollGen) poll = setTimeout(tick, 2000); return; }
      if (gen !== pollGen) return;
      if (st.state === "idle" && st.generated) { sessionStorage.setItem("cm.fx.built", "1"); location.hash = ""; location.reload(); return; }
      if (st.state === "none") return;
      const idle = st.state === "idle", busy = st.state === "building" || st.state === "waiting";
      if (!el.hidden && $("#stBody") && !(idle && still)) renderBuild(idle ? null : st);
      still = idle;
      if (busy || idle) poll = setTimeout(tick, busy ? 1000 : 3000);
    };
    tick();
  }
  async function forget(p) {
    if (!confirm(`Xóa bản đồ của ${p.name} (${p.mb || "?"} MB)?\n\nProject không bị đụng tới; muốn xem lại thì dựng lại bản đồ.`)) return;
    try {
      await call("forget", { map: p.map });
      await refresh();
      render("list");
    } catch (e) { msg(e.message); }
  }
  async function moveHome() {
    let folder = null;
    const api = await appApi();
    if (api) folder = await api.pick_folder("Chọn thư mục để lưu bản đồ");
    else folder = prompt("Thư mục mới để lưu bản đồ (bản đồ đã dựng sẽ được chuyển sang):", info.home);
    if (!folder || folder === info.home) return;
    if (!confirm(`Chuyển mọi bản đồ sang\n${folder}\n\nvà lưu ở đó từ giờ?`)) return;
    msg("Đang chuyển bản đồ…", false);
    el.classList.add("busy");
    try {
      await call("home", { folder });
      await refresh();
      render("list");
      msg(`Đã chuyển. Bản đồ lưu ở ${info.home}.`, false);
    } catch (e) {
      msg(e.message);
    } finally {
      el.classList.remove("busy");
    }
  }

  // App window: links to VS Code and to web pages go to the system (the window itself only shows CodeMap).
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("a[href]");
    if (!a || !info?.app) return;
    const href = a.getAttribute("href");
    if (!/^(vscode:|https?:)/i.test(href) || href.startsWith(location.origin)) return;
    const api = await appApi();
    if (!api) return;
    e.preventDefault();
    api.open_url(href);
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !el.hidden && info?.hasMap) hide(); });

  /* ---------- entry: app.js asks whether to load the map ---------- */
  window.cmStart = {
    async gate() {
      try { await refresh(); } catch (e) {
        el.hidden = false;
        el.innerHTML = `<div class="st-box"><div class="st-err">Không nối được server: ${esc(e.message)}</div></div>`;
        return false;
      }
      rememberProject(info.project);
      const btn = $("#projBtn");
      btn?.addEventListener("click", async () => { await refresh(); show("list"); });
      if (info.hasMap) return true;
      if (info.project) {
        show("build");
        watchBuild();   // a build may already run (started from another tab)
      } else show("list");
      return false;
    },
    show: async () => { await refresh(); show("list"); },
    remember: rememberProject,
  };
})();
