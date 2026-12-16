"use strict";
/* "Hỏi AI" tab: one conversation with Claude Code or Codex (server.py runs `claude -p` / `codex exec`, read-only
   tools + code map).
   Uses globals from app.js: $, api, esc, state, label, openFile. */
(function () {
  // Layout (markup in index.html): a top bar only while a conversation is open, and one composer card at the bottom
  // holding the "about" chip, the text box, the model and skills pills and a round send button.
  const log = $("#chatLog"), text = $("#chatText"), sendBtn = $("#chatSend");
  const KEY = "cm.chat", SKILL_KEY = "cm.chat.skills", MODEL_KEY = "cm.chat.model";
  let conv = load();            // { sessionId, lastCtx, msgs: [{ role, text, tools, meta, error }] }
  let busy = null;              // AbortController of the running turn
  let available = null;
  const skillsBox = $("#chatSkills");
  skillsBox.checked = localStorage.getItem(SKILL_KEY) !== "0"; // on by default; off = the original chat, to compare
  const modelSel = $("#chatModel");  // "" = the machine's default model; filled from /api/chat-info
  const shortModel = (id) => (id || "").replace(/^claude-/, "").replace(/-(\d+)-(\d+)$/, " $1.$2");
  let modelLabels = {};             // id -> "Opus 5.5" (from /api/chat-info)
  const modelName = (id) => modelLabels[id] || shortModel(id).replace(/^\w/, (c) => c.toUpperCase());
  const ENGINE_LABEL = { claude: "Claude Code", codex: "Codex" };
  function picked() {               // the model box value "engine|model" -> { engine, model }
    const [e, ...rest] = (modelSel.value || "claude|").split("|");
    return { engine: ENGINE_LABEL[e] ? e : "claude", model: rest.join("|") };
  }
  const NO_AI = `<div class="chat-err">Không tìm thấy Claude Code (lệnh <code>claude</code>) hay Codex (lệnh <code>codex</code>) trên máy này, nên chưa hỏi được. Cài một trong hai rồi đăng nhập.</div>`;

  function load() {
    try { const c = JSON.parse(localStorage.getItem(KEY)); if (c && Array.isArray(c.msgs)) return c; } catch { /* ignore */ }
    return { sessionId: null, lastCtx: null, msgs: [] };
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(conv)); } catch { /* storage full */ } }

  /* ---------- context: the node the question is about ---------- */
  function ctxNode() {
    if (state.selected) return state.selected;
    if (state.mode === "focus" && state.graph) return state.graph.center;
    return null;
  }
  function ctxName(id) {
    const n = state.graph?.nodes.find((x) => x.id === id);
    if (n) return label(n);
    return (id || "").replace(/^[A-Z]:/, "").replace(/\(.*$/, "").split(".").pop();
  }
  let shownCtx = null;
  function showCtx() {
    const id = ctxNode(), box = $("#chatUseCtx");
    // chip: "Về Foo ✕" (sent with the question) / "+ Hỏi về Foo" (dropped) / "Cả project" (nothing selected)
    if (id !== shownCtx) box.checked = true;  // a newly picked node is the question's subject again
    const chip = $("#chatCtx");
    box.disabled = !id;
    chip.className = "cm-ctx" + (!id ? " none" : box.checked ? "" : " off");
    $("#chatCtxName").innerHTML = !id ? `Hỏi về cả project`
      : box.checked ? `Về <b>${esc(ctxName(id))}</b><i class="ic ic-close">✕</i>` : `<i class="ic ic-plus">+</i>Hỏi về ${esc(ctxName(id))}`;
    chip.title = !id ? "Bấm một nút trên bản đồ để hỏi riêng về nó."
      : box.checked ? "AI nhận kèm thông tin của nút này (ai dùng nó, nó dùng gì). Bấm để bỏ, hỏi về cả project."
        : "Bấm để hỏi về nút đang chọn.";
    const changed = shownCtx !== id;
    shownCtx = id;
    if (changed && !conv.msgs.length) render();
  }
  document.addEventListener("cm:select", showCtx);
  $("#chatUseCtx").addEventListener("change", showCtx);

  /* ---------- markdown-lite ---------- */
  const FILE_RE = /((?:[\w.\-]+\/)*[\w.\-]+\.(?:cs|prefab|unity|asset|controller|anim|shader|json|txt|md))(?::(\d+))?/g;
  function linkFiles(html) {
    return html.replace(FILE_RE, (m, f, line) => f.includes("/") || line
      ? `<a class="flink" data-f="${f}" data-l="${line || ""}" title="Xem code">${m}</a>` : m);
  }
  function inline(s) {
    // s is already escaped. Markdown links (Codex writes [path:line](C:/…/path:line)) keep only their text;
    // the path in it becomes a file link below.
    s = s.replace(/\[([^\]\n]+)\]\(([^)\s]+)\)/g, "$1");
    return linkFiles(s)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
  }
  function md(src) {
    const out = [];
    const parts = src.split(/```/);
    parts.forEach((part, i) => {
      if (i % 2 === 1) { // code block (first line may be the language)
        const lang = (part.match(/^([\w#+-]*)\n/) || [])[1] || "";
        const body = part.replace(/^[\w#+-]*\n/, "").replace(/\n$/, "");
        if (lang.toLowerCase() === "mermaid" && body.trim()) {
          // drawn by drawMermaid() once the answer is complete; the text shows meanwhile
          const svg = mmCache.get(theme() + "\n" + body);
          out.push(`<div class="chat-mermaid${svg ? " drawn" : ""}" data-src="${esc(body)}">${svg || `<pre class="chat-pre">${esc(body)}</pre>`}</div>`);
          return;
        }
        out.push(`<pre class="chat-pre">${esc(body)}</pre>`);
        return;
      }
      let list = null;
      const flush = () => { if (list) { out.push(`<${list.tag}>${list.items.map((x) => `<li>${x}</li>`).join("")}</${list.tag}>`); list = null; } };
      for (const raw of part.split("\n")) {
        const line = raw.trimEnd();
        let m;
        if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { if (!list || list.tag !== "ul") { flush(); list = { tag: "ul", items: [] }; } list.items.push(inline(esc(m[1]))); continue; }
        if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { if (!list || list.tag !== "ol") { flush(); list = { tag: "ol", items: [] }; } list.items.push(inline(esc(m[1]))); continue; }
        flush();
        if (!line.trim()) continue;
        if ((m = line.match(/^#{1,6}\s+(.*)$/))) { out.push(`<div class="chat-h">${inline(esc(m[1]))}</div>`); continue; }
        if (/^\s*\|/.test(line)) { out.push(`<div class="chat-tr">${inline(esc(line))}</div>`); continue; }
        out.push(`<p>${inline(esc(line))}</p>`);
      }
      flush();
    });
    return out.join("");
  }

  /* ---------- Mermaid diagrams (vendor/mermaid.tiny.js, loaded on first use) ---------- */
  const mmCache = new Map();    // theme + source -> svg
  let mmLoad = null, mmSeq = 0;
  function theme() { return document.documentElement.dataset.theme === "light" ? "light" : "dark"; }
  function loadMermaid() {
    if (!mmLoad) mmLoad = new Promise((ok, bad) => {
      const s = document.createElement("script");
      s.src = "vendor/mermaid.tiny.js";
      s.onload = ok;
      s.onerror = () => { mmLoad = null; bad(new Error("không tải được mermaid")); };
      document.head.appendChild(s);
    });
    return mmLoad;
  }
  async function drawMermaid() {
    const els = [...log.querySelectorAll(".chat-mermaid:not(.drawn)")];
    if (!els.length) return;
    try { await loadMermaid(); } catch { return; }
    const th = theme();
    window.mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: th === "light" ? "default" : "dark",
      fontFamily: "Segoe UI, system-ui, sans-serif" });
    for (const el of els) {
      if (!el.isConnected) continue;
      const src = el.dataset.src, key = th + "\n" + src;
      try {
        let svg = mmCache.get(key);
        if (!svg) {
          const id = "cm-mm-" + (++mmSeq);
          try { ({ svg } = await window.mermaid.render(id, src)); }
          finally { document.getElementById("d" + id)?.remove(); document.getElementById(id)?.remove(); }
          mmCache.set(key, svg);
        }
        el.innerHTML = svg;
        el.classList.add("drawn");
      } catch {
        el.classList.add("drawn");
        el.insertAdjacentHTML("beforeend", `<div class="chat-meta">Sơ đồ sai cú pháp, hiện dạng chữ.</div>`);
      }
    }
  }
  $("#themeBtn").addEventListener("click", () => setTimeout(() => { if (!busy) { render(false); drawMermaid(); } }, 0));

  /* ---------- rendering ---------- */
  const TOOL_VI = { Read: "Đọc", Grep: "Tìm chữ", Glob: "Tìm file", Skill: "Dùng kỹ năng", Shell: "Chạy lệnh", mcp__codemap__map_search: "Tra bản đồ",
    mcp__codemap__map_node: "Xem trên bản đồ", mcp__codemap__map_usages: "Chỗ dùng",
    mcp__codemap__map_changes: "Xem thay đổi git", mcp__codemap__map_impact: "Dò ảnh hưởng", mcp__codemap__map_trace: "Dò đường chạy", mcp__codemap__map_diff: "Đọc diff",
    mcp__codemap__map_context: "Gói ngữ cảnh" };
  function toolLine(t) {
    const nm = TOOL_VI[t.name] || t.name.replace(/^mcp__codemap__/, "");
    const v = t.input.replace(/^[A-Z]:\\.*?\\(?=Assets\\)/i, "").replace(/\\/g, "/");
    return `<div class="chat-tool"><span>${esc(nm)}</span> ${esc(v.length > 90 ? "…" + v.slice(-88) : v)}</div>`;
  }
  function msgHtml(m) {
    if (m.role === "user") return `<div class="chat-msg user">${esc(m.text).replace(/\n/g, "<br>")}${m.ctx ? `<div class="chat-about">về ${esc(m.ctx)}</div>` : ""}</div>`;
    const tools = (m.tools || []).length
      ? `<details class="chat-tools"${m.done ? "" : " open"}><summary>${m.tools.length} bước tra cứu</summary>${m.tools.map(toolLine).join("")}</details>` : "";
    const body = m.text ? md(m.text) : (m.done ? "" : `<div class="muted chat-wait">Đang nghĩ…</div>`);
    const err = m.error ? `<div class="chat-err">${esc(m.error)}</div>` : "";
    const meta = m.meta ? `<div class="chat-meta">${esc(m.meta)}</div>` : "";
    const note = m.note ? `<div class="chat-meta">${esc(m.note)}</div>` : "";
    return `<div class="chat-msg ai">${note}${tools}${body}${err}${meta}</div>`;
  }
  function emptyNew() {
    const id = ctxNode(), nm = id ? esc(ctxName(id)) : "";
    const row = (q, t, s, noctx) => `<button class="cm-sugg" data-q="${esc(q)}"${noctx ? ` data-noctx="1"` : ` data-ctx="1"`}>
      <span><b>${t}</b><small>${s}</small></span><i class="cm-chev"></i></button>`;
    return `<div class="cm-empty">
      <div class="cm-empty-t">Hỏi AI về code</div>
      <div class="cm-empty-s">AI đọc code và bản đồ để trả lời, không sửa gì. Bấm <code>file:dòng</code> trong câu trả lời để xem code.</div>
      ${available === false ? NO_AI : ""}
      <div class="cm-list">
        ${skillsBox.checked ? row("Review các thay đổi chưa commit: chạm vào đâu, ai bị ảnh hưởng, có gì có thể hỏng?",
          "Review thay đổi", "Các file đang sửa, chưa commit: ảnh hưởng tới đâu, có gì có thể hỏng", true) : ""}
        ${id ? row("Class này làm gì? Tóm tắt ngắn.", `${nm} làm gì?`, "Tóm tắt ngắn")
          + row("Ai gọi tới nó, gọi lúc nào (kể cả qua prefab/Inspector)?", `Ai gọi tới ${nm}?`, "Kể cả qua prefab, scene, Inspector")
          + row("Nếu sửa nó thì những chỗ nào có thể bị ảnh hưởng?", `Sửa ${nm} thì ảnh hưởng gì?`, "Những chỗ có thể hỏng theo")
          : `<div class="cm-hint">Bấm một nút trên bản đồ để có thêm câu hỏi về nó.</div>`}
      </div></div>`;
  }
  function render(scroll = true) {
    $("#chatBar").hidden = !conv.msgs.length;
    const n = conv.msgs.filter((m) => m.role === "user").length;
    $("#chatCount").textContent = n ? `${n} câu hỏi` : "";
    if (!conv.msgs.length) {
      log.innerHTML = emptyNew();
      log.querySelectorAll("[data-q]").forEach((b) => b.addEventListener("click", () => {
        if (b.dataset.ctx) { $("#chatUseCtx").checked = true; showCtx(); }
        text.value = b.dataset.q; send(!!b.dataset.noctx);
      }));
      return;
    }
    log.innerHTML = conv.msgs.map(msgHtml).join("");
    if (scroll) log.scrollTop = log.scrollHeight;
  }
  function renderLast() {
    if (!conv.msgs.length) return render(false); // a new conversation started while the old answer was running
    const last = log.lastElementChild;
    const html = msgHtml(conv.msgs[conv.msgs.length - 1]);
    const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    if (last && last.classList.contains("ai")) last.outerHTML = html; else render(false);
    if (nearBottom) log.scrollTop = log.scrollHeight;
  }
  log.addEventListener("click", (e) => {
    const a = e.target.closest(".flink");
    if (a) { e.preventDefault(); openFile(a.dataset.f, +a.dataset.l || 0); }
  });

  /* ---------- sending ---------- */
  function setBusy(on) {
    window.cmChatBusy = on;        // app.js waits with an automatic reload (new map) until the answer is done
    sendBtn.classList.toggle("stop", on);
    sendBtn.innerHTML = on ? `<i class="ic ic-stop">■</i>` : `<i class="ic ic-send">➤</i>`;
    sendBtn.title = on ? "Dừng câu trả lời" : "Gửi (Enter). Shift+Enter: xuống dòng";
    text.disabled = on;
  }
  function fit() {                 // the text box grows with its text, up to ~8 lines
    text.style.height = "auto";
    text.style.height = Math.min(text.scrollHeight, 180) + "px";
  }
  text.addEventListener("input", fit);
  async function send(noCtx = false) {
    if (busy) { busy.abort(); return; }
    const q = text.value.trim();
    if (!q) return;
    const nodeId = !noCtx && $("#chatUseCtx").checked ? ctxNode() : null;
    const skills = skillsBox.checked;
    const { engine, model } = picked();
    const engLabel = ENGINE_LABEL[engine];
    const mode = skills ? "kỹ năng" : "kiểu cũ";
    const m = { role: "ai", text: "", tools: [], done: false };
    if ((conv.engine || "claude") !== engine && conv.sessionId) {
      // a Claude Code conversation cannot be resumed by Codex (and back): the AI starts over, the log stays
      conv.sessionId = null; conv.lastCtx = null;
      m.note = `Đã đổi sang ${engLabel}: AI bắt đầu cuộc mới, không nhớ các câu ở trên.`;
    }
    conv.engine = engine;
    const ctxKnown = !!nodeId && nodeId === conv.lastCtx; // the server adds the node summary once per node
    conv.msgs.push({ role: "user", text: q, ctx: nodeId ? ctxName(nodeId) : "" });
    conv.msgs.push(m);
    text.value = "";
    fit();
    render();
    busy = new AbortController();
    setBusy(true);
    const t0 = Date.now();
    try {
      const r = await fetch("/api/chat", {
        method: "POST", headers: { "Content-Type": "application/json" }, signal: busy.signal,
        body: JSON.stringify({ message: q, sessionId: conv.sessionId, nodeId, ctxKnown, skills, model, engine }),
      });
      if (!r.ok) { let j = {}; try { j = await r.json(); } catch { /* not json */ } throw new Error(j.error || r.statusText); }
      if (nodeId) conv.lastCtx = nodeId;
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "", pending = false;
      const paint = () => { if (!pending) { pending = true; requestAnimationFrame(() => { pending = false; renderLast(); }); } };
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, i); buf = buf.slice(i + 1);
          if (!line.trim()) continue;
          let ev; try { ev = JSON.parse(line); } catch { continue; }
          if (ev.t === "restarted") { conv.sessionId = null; m.note = `Cuộc hỏi cũ không còn (${engLabel} đã dọn), đã bắt đầu cuộc mới.`; }
          else if (ev.t === "session" && ev.id) { conv.sessionId = ev.id; if (ev.model) m.model = ev.model; }
          else if (ev.t === "text") m.text += ev.d;
          else if (ev.t === "tool") m.tools.push({ name: ev.name, input: ev.input || "" });
          else if (ev.t === "error") m.error = ev.msg;
          else if (ev.t === "done") m.meta = `xong sau ${Math.round((ev.ms || Date.now() - t0) / 1000)} giây · ${mode}`
            + (engine === "codex" ? " · Codex" : "")
            + (m.model ? ` · ${modelName(m.model)}${model ? "" : " (mặc định)"}` : "");
          paint();
        }
      }
    } catch (e) {
      m.error = e.name === "AbortError" ? "Đã dừng." : "Lỗi: " + e.message;
    } finally {
      m.done = true;
      if (!m.meta && !m.error) m.meta = `xong sau ${Math.round((Date.now() - t0) / 1000)} giây · ${mode}`
        + (m.model ? ` · ${modelName(m.model)}` : "");
      busy = null;
      setBusy(false);
      save();
      renderLast();
      drawMermaid();
      text.focus();
    }
  }
  $("#chatForm").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
  function newConv() {
    if (busy) busy.abort();
    conv = { sessionId: null, lastCtx: null, msgs: [] };
    save(); render(); text.focus();
  }
  $("#chatNew").addEventListener("click", newConv);
  // The rules are fixed when a conversation starts (Claude Code keeps the first system prompt), so switching
  // skills starts a new conversation.
  skillsBox.addEventListener("change", () => {
    localStorage.setItem(SKILL_KEY, skillsBox.checked ? "1" : "0");
    newConv();
  });

  // Option values are "engine|model" ("claude|" = Claude Code's default model). Switching the model keeps the
  // conversation (the next turn resumes it with --model / -m); switching the engine starts a new one (see send).
  modelSel.addEventListener("change", () => {
    localStorage.setItem(MODEL_KEY, modelSel.value);
    modelSel.classList.toggle("picked", modelSel.value !== modelSel.options[0]?.value);
  });
  api("chat-info").then((r) => {
    available = r.available;
    const engs = (r.engines || [])
      .filter((e) => e.available);
    for (const e of engs) for (const x of e.models || []) modelLabels[x.id] = x.label;
    const both = engs.length > 1;
    let html = "", tip = [];
    for (const e of engs) {
      // "" model = no --model / -m: the engine uses the model set on this machine
      const def = e.defaultModel ? modelName(e.defaultModel) : "";
      const pre = e.id === "codex" && both ? "Codex · " : "";
      const defOpt = `${pre}${def ? def + " · mặc định" : "model mặc định"}`;
      tip.push(`${ENGINE_LABEL[e.id]}: ${def || "model đặt sẵn"}${e.id === "codex" ? " (~/.codex/config.toml)" : " (~/.claude/settings.json)"}`);
      const groups = {};
      for (const x of e.models || []) (groups[x.group] ||= []).push(x);
      html += Object.entries(groups).map(([g, xs], i) => {
        const gl = e.id === "claude" ? (g === "Claude" ? "Claude Code" : `Claude Code · ${g}`) : "Codex";
        return `<optgroup label="${esc(gl)}">${i === 0 ? `<option value="${e.id}|">${esc(defOpt)}</option>` : ""}`
          + xs.map((x) => `<option value="${e.id}|${esc(x.id)}">${esc(pre + x.label)}</option>`).join("") + "</optgroup>";
      }).join("");
    }
    modelSel.innerHTML = html || `<option value="claude|">Chưa có Claude Code / Codex</option>`;
    modelSel.title = "AI và model dùng để trả lời. Đổi model không cần cuộc mới; đổi giữa Claude Code và Codex thì AI bắt đầu cuộc mới.\n"
      + `"Mặc định" = model đặt sẵn trên máy: ${tip.join("; ")}.`;
    let saved = localStorage.getItem(MODEL_KEY) || "";
    if (saved && !saved.includes("|")) saved = "claude|" + saved; // saved before Codex support
    modelSel.value = [...modelSel.options].some((o) => o.value === saved) ? saved : (modelSel.options[0]?.value || "");
    modelSel.classList.toggle("picked", modelSel.value !== modelSel.options[0]?.value);
    if (r.skills?.length) $("#chatSkillsLbl").title += "\nKỹ năng: " + r.skills.join(", ");
    if (!conv.msgs.length) render();
  }).catch(() => {});
  showCtx();
  render();
  drawMermaid();
})();
