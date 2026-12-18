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
  // file:line, file:a-b / a–b → a link to that code. Bare file names (no folder, no line) stay text.
  const FILE_RE = /((?:[\w.\-]+\/)*[\w.\-]+\.(?:cs|prefab|unity|asset|controller|anim|shader|json|txt|md))(?::(\d+)(?:\s*[-–]\s*(\d+))?)?/g;
  const FILE_ONLY = new RegExp("^" + FILE_RE.source + "$");
  const FILE_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linejoin="round"><path d="M6 2.5h8l4.5 4.5v14.5H6z"/><path d="M14 2.5V7h4.5"/></svg>`;
  const isBlock = () => document.documentElement.dataset.style === "block";
  // file:line → a chip, easy to spot and click (whole path on hover). Block look: the file name only the first time a
  // file is named in the answer, after that just the lines ("104–117"); classic: "Name.cs : 104".
  function fileLink(f, a, b, ctx) {
    const name = f.split("/").pop(), lines = a ? (b ? `${a}–${b}` : a) : "";
    let label = name + (lines ? " : " + lines : "");
    if (ctx.block) {
      const seen = ctx.seen.has(name);
      ctx.seen.add(name);
      label = seen && lines ? `<span class="fl-n">dòng</span> ${lines}` : name + (lines ? ` <span class="fl-l">${lines}</span>` : "");
    }
    return `<a class="flink chip" data-f="${f}" data-l="${a || ""}" title="Xem code: ${f}${lines ? ":" + lines : ""}">${FILE_SVG}${label}</a>`;
  }
  function linkFiles(html, ctx) {
    return html.replace(FILE_RE, (m, f, a, b) => !f.includes("/") && !a ? m : fileLink(f, a, b, ctx));
  }
  // inside backticks a path may hold spaces ("Prefabs/Card Big Variant.prefab:1"): the backticks mark where it ends
  const FILE_SP_ONLY = new RegExp("^" + FILE_RE.source.replace(/\[\\w\.\\-\]/g, "[\\w.\\- ]") + "$");
  // the AI's source labels (rules.md): [đọc code] / [bản đồ] / [giả định] → small tags; a guess reads "chưa chắc"
  const SRC_RE = /\[\s*(?:đã\s+)?(đọc code|bản đồ|giả định|suy luận)\s*\]/gi;
  const SRC_ONLY = new RegExp("^" + SRC_RE.source + "$", "i");
  const srcTag = (w) => /đọc/i.test(w) ? `<span class="cc-src ok">đã đọc code</span>`
    : /bản/i.test(w) ? `<span class="cc-src">theo bản đồ</span>` : `<span class="cc-badge">chưa chắc</span>`;
  // risk words the review skill writes (CAO / VỪA / THẤP / CHƯA RÕ / MỚI) → coloured labels
  const RISK = { "CAO": "hi", "VỪA": "mid", "THẤP": "lo", "CHƯA RÕ": "unk", "MỚI": "new" };
  const RISK_RE = /(^|[\s(\[:>·—-])(CHƯA RÕ|CAO|VỪA|THẤP|MỚI)(?=[\s,.;:)\]<·—-]|$)/g;
  const riskBadges = (s) => s.replace(RISK_RE, (m, pre, w) => `${pre}<span class="risk ${RISK[w]}">${w[0] + w.slice(1).toLowerCase()}</span>`);
  function inline(s, ctx) {
    // s is already escaped. Markdown links (Codex writes [path:line](C:/…/path:line)) keep only their text;
    // the path in it becomes a file link below. `code` spans are set aside first: a `File.cs:12` in backticks is a
    // file link (not a link inside a code box), other code is never touched by the link / bold / risk rules.
    const keep = [];
    s = s.replace(/\[([^\]\n]+)\]\(([^)\s]+)\)/g, "$1")
      .replace(/`([^`\n]+:\d+)`\s*[–-]\s*(\d+)/g, "`$1-$2`")    // `File.cs:104`–117 → one link for 104–117
      .replace(/`([^`]+)`/g, (m, c) => {
        const t = c.trim(), sp = t.match(FILE_SP_ONLY);
        keep.push(ctx.block && SRC_ONLY.test(t) ? t.replace(SRC_RE, (x, w) => srcTag(w))
          : FILE_ONLY.test(t) && (t.includes("/") || t.includes(":")) ? linkFiles(t, ctx)
          : sp && (sp[1].includes("/") || sp[2]) ? fileLink(sp[1], sp[2], sp[3], ctx)
          : `<code${t.length > 34 ? ' class="long"' : ""}>${c}</code>`);
        return `\u0000${keep.length - 1}\u0000`;
      });
    if (ctx.block) s = s.replace(SRC_RE, (x, w) => { keep.push(srcTag(w)); return `\u0000${keep.length - 1}\u0000`; });
    s = linkFiles(riskBadges(s), ctx).replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
    s = s.replace(/\u0000(\d+)\u0000/g, (m, i) => keep[+i]);
    // block look: a link pill needs no brackets around it ("… lại (dòng 228). Nhiều …" → "… lại dòng 228. Nhiều …")
    return ctx.block && !ctx.inCard ? s.replace(/\s*[(（]\s*((?:<a class="flink chip"[^>]*>[\s\S]*?<\/a>(?:\s*(?:,|;)\s*)?)+)\s*[)）]/g, (m, g) => " " + g.trim()) : s;
  }
  // block look: "**Label:** text" items → numbered cards, their file links in the card's foot; sentences where the AI
  // says it is guessing → "chưa chắc"; a "Dễ sai khi sửa / Lưu ý / Rủi ro…" list → a warning box
  const LABEL_RE = /^\*\*([^*\n]{1,48}?)\s*[:：]?\s*\*\*\s*[:：]?\s*(.+)$/;
  const UNSURE_RE = /chưa đọc|suy luận|chưa chắc|không chắc|đoán là|chưa kiểm|chưa xác minh|chưa thấy code/i;
  const WARN_RE = /dễ sai|lưu ý|cẩn thận|rủi ro|cảnh báo|chú ý|cần thử|nguy cơ/i;
  const CARD_COLORS = ["#3f9a3a", "#2f63c9", "#e07a1c", "#8a4cc6", "#d63f2e", "#1fa39b"];
  const A = `<a class="flink chip"[^>]*>[\\s\\S]*?</a>`, GROUP = `${A}(?:\\s*(?:,|;|và|&amp;)\\s*${A})*`;
  const IN_PARENS = new RegExp(`\\s*[(（]\\s*(${GROUP})\\s*[)）]`, "g"), AT_END = new RegExp(`\\s*(?:[–—-]|,?\\s*(?:xem|tại|ở)(?=\\s))?\\s*(${GROUP})\\s*([.。]?)\\s*$`);  // "…, xem <link>." → "…."
  function unsure(html) {
    let hit = false;
    const out = html.split(/(?<=[.!?…])\s+(?=[^\s<a-zà-ỹ]|<(?:b|code)\b)/).map((s) => {
      if (!UNSURE_RE.test(s.replace(/<[^>]+>/g, ""))) return s;
      hit = true;
      return `<span class="cc-unsure">${s}</span>`;
    }).join(" ");
    return { html: out, hit };
  }
  function card(raw, n, ctx) {
    const m = raw.match(LABEL_RE);
    ctx.inCard = true;                 // keep "(link)" whole here: it moves to the card's foot below
    let body = inline(esc(m ? m[2] : raw), ctx);
    ctx.inCard = false;
    const links = [], tags = [];
    // source tags ("đã đọc code" / "theo bản đồ") go up to the card's head, so they never sit between text and links
    if (m) body = body.replace(/\s*<span class="cc-src[^"]*">[^<]*<\/span>/g, (t) => { if (!tags.includes(t.trim())) tags.push(t.trim()); return ""; });
    body = body.replace(IN_PARENS, (x, g) => { links.push(g); return ""; });
    body = body.replace(AT_END, (x, g, dot) => { links.push(g); return dot; });
    const u = unsure(body);
    if (u.hit && m) u.html = u.html.replace(/\s*<span class="cc-badge">chưa chắc<\/span>/g, "");  // the head says it once
    const anchors = links.flatMap((g) => g.match(new RegExp(A, "g")) || []);   // the links only, not the ", " between them
    const foot = anchors.length ? `<div class="cc-f">${anchors.join("").replace(/<\/a>/g, " ›</a>")}</div>` : "";
    // n = 0: a card on its own (one "**Label:** …" paragraph) has no number
    const head = m ? `<div class="cc-h">${n ? `<i style="background:${CARD_COLORS[(n - 1) % CARD_COLORS.length]}">${n}</i>` : ""}<span>${inline(esc(m[1]), ctx)}</span>`
      + (tags.length || u.hit ? `<span class="cc-tags">${tags.join("")}${u.hit ? `<span class="cc-badge">chưa chắc</span>` : ""}</span>` : "") + `</div>` : "";
    return `<div class="chat-card${m ? "" : " plain"}">${head}<div class="cc-b">${u.html}</div>${foot}</div>`;
  }
  function md(src) {
    const out = [];
    const ctx = { block: isBlock(), seen: new Set() };
    let warn = null;          // a warning heading waiting for its list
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
        out.push(`<div class="chat-code"><div class="chat-code-h">${esc(lang || "code")}<button type="button" data-copycode>Chép</button></div><pre class="chat-pre">${esc(body)}</pre></div>`);
        return;
      }
      let list = null, table = null;
      const heading = (t, cls = "") => `<div class="chat-h${cls}">${inline(esc(t), ctx)}</div>`;
      const dropWarn = () => { if (warn) { out.push(heading(warn, " warn")); warn = null; } };
      // block look: a sentence where the AI guesses reads grey + italic in plain text too, not only in cards
      const text = (r) => ctx.block ? unsure(inline(esc(r), ctx)).html : inline(esc(r), ctx);
      const warnBox = (h, raws) => `<div class="chat-warn"><div class="cw-h">⚠ ${inline(esc(h), ctx)}</div><ul>${raws.map((r) => `<li>${text(r)}</li>`).join("")}</ul></div>`;
      const flush = () => {
        if (!list) return;
        const raws = list.items;
        const labelled = raws.filter((r) => LABEL_RE.test(r)).length;
        if (list.tag === "p") {
          // "**Label:** …" paragraphs in a row (block look) → cards like a labelled list; one alone has no number
          dropWarn();
          out.push(`<div class="chat-cards">${raws.map((r, k) => card(r, raws.length > 1 ? k + 1 : 0, ctx)).join("")}</div>`);
        } else if (ctx.block && warn) {
          out.push(warnBox(warn, raws));
          warn = null;
        } else if (ctx.block && raws.length >= 2 && labelled >= Math.ceil(raws.length * 0.6)) {
          dropWarn();
          out.push(`<div class="chat-cards">${raws.map((r, k) => card(r, k + 1, ctx)).join("")}</div>`);
        } else {
          dropWarn();
          out.push(`<${list.tag}>${raws.map((r) => `<li>${text(r)}</li>`).join("")}</${list.tag}>`);
        }
        list = null;
      };
      const flushTable = () => {
        if (!table) return;
        dropWarn();
        const cells = (l) => l.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|").map((c) => inline(esc(c.trim()), ctx));
        const rows = table.filter((l) => !/^\s*\|?[\s:|-]+\|?\s*$/.test(l)); // drop the |---|---| line
        const sep = table.length > 1 && /^\s*\|?[\s:|-]+\|?\s*$/.test(table[1]);
        const head = sep ? cells(rows.shift()) : null;
        out.push(`<div class="chat-tbl-wrap"><table class="chat-tbl">${head ? `<tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr>` : ""}`
          + rows.map((r) => `<tr>${cells(r).map((c) => `<td>${c}</td>`).join("")}</tr>`).join("") + `</table></div>`);
        table = null;
      };
      for (const raw of part.split("\n")) {
        const line = raw.trimEnd();
        let m;
        if (/^\s*\|/.test(line)) { flush(); (table ||= []).push(line); continue; }
        flushTable();
        if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { if (!list || list.tag !== "ul") { flush(); list = { tag: "ul", items: [] }; } list.items.push(m[1]); continue; }
        if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { if (!list || list.tag !== "ol") { flush(); list = { tag: "ol", items: [] }; } list.items.push(m[1]); continue; }
        if (!line.trim()) { if (list?.tag !== "p") flush(); continue; }   // blank lines between "**Label:**" paragraphs keep them together
        const lm = ctx.block && line.trim().match(LABEL_RE);
        if (lm && list?.tag === "p" && !WARN_RE.test(lm[1]) && !/^(?:Tóm tắt|Kết luận|TL;DR)$/i.test(lm[1].trim())) { list.items.push(line.trim()); continue; }
        flush();
        // a heading: "## X" (classic + block) or a line that is only bold text "**X:**" (block)
        const h = line.match(/^#{1,6}\s+(.*)$/) || (ctx.block && line.match(/^\s*\*\*([^*]+?)\s*[:：]?\s*\*\*\s*[:：]?\s*$/));
        if (h) {
          dropWarn();
          const t = h[1].replace(/[:：]\s*$/, "");
          if (ctx.block && WARN_RE.test(t)) { warn = t; continue; }
          out.push(heading(t));
          continue;
        }
        dropWarn();
        // "Tóm tắt: …" / "Kết luận: …" (or the first paragraph of a long answer, below) → the summary box
        if ((m = line.match(/^\s*(?:\*\*)?(?:Tóm tắt|Kết luận|TL;DR)(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(.+)$/i))) { out.push(`<div class="chat-sum">${inline(esc(m[1].replace(/\*\*$/, "")), ctx)}</div>`); continue; }
        if (lm) {
          // "**Lưu ý:** …" → a warning box; other "**Label:** …" paragraphs gather into cards (flush)
          if (WARN_RE.test(lm[1])) { out.push(warnBox(lm[1].replace(/[:：]\s*$/, ""), [lm[2]])); continue; }
          list = { tag: "p", items: [line.trim()] };
          continue;
        }
        out.push(`<p>${text(line)}</p>`);
      }
      flush();
      flushTable();
      dropWarn();
    });
    // a long answer without its own summary: its opening paragraph is the summary
    if (out.length >= 4 && !out.some((h) => h.startsWith(`<div class="chat-sum">`)) && out[0].startsWith("<p>"))
      out[0] = `<div class="chat-sum">${out[0].slice(3, -4)}</div>`;
    return out.join("");
  }

  /* ---------- Mermaid diagrams (vendor/mermaid.tiny.js, loaded on first use) ---------- */
  const mmCache = new Map();    // theme + source -> svg
  let mmLoad = null, mmSeq = 0;
  function theme() {
    const t = document.documentElement.dataset.theme === "light" ? "light" : "dark";
    return document.documentElement.dataset.style === "block" ? "block-" + t : t;
  }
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
    const vint = th.startsWith("block"), darkTh = th.endsWith("dark");
    window.mermaid.initialize({ startOnLoad: false, securityLevel: "strict", fontFamily: "Segoe UI, system-ui, sans-serif",
      theme: vint ? "base" : th === "light" ? "default" : "dark",
      themeVariables: !vint ? undefined : darkTh
        ? { background: "#2b2f3a", primaryColor: "#343947", primaryTextColor: "#e9edf5", primaryBorderColor: "#0c0d11", lineColor: "#5aa2ff", secondaryColor: "#2b2f3a", tertiaryColor: "#20232c", textColor: "#e9edf5" }
        : { background: "#fbf8f0", primaryColor: "#efe9da", primaryTextColor: "#1e1e1e", primaryBorderColor: "#1e1e1e", lineColor: "#2f63c9", secondaryColor: "#e9e4d6", tertiaryColor: "#fbf8f0", textColor: "#1e1e1e" } });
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
  document.addEventListener("cm:theme", () => { if (!busy) { render(false); drawMermaid(); } });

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
  const AI_MARK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><circle cx="6" cy="7" r="2"/><circle cx="18" cy="7" r="2"/><circle cx="12" cy="17" r="2"/><path d="M7.5 8.5l3.5 6.5M16.5 8.5L13 15"/></svg>`;
  function msgHtml(m, i) {
    if (m.role === "user") return `<div class="chat-msg user">${esc(m.text).replace(/\n/g, "<br>")}${m.ctx ? `<div class="chat-about">về ${esc(m.ctx)}</div>` : ""}</div>`;
    const n = (m.tools || []).length;
    const head = `<div class="chat-ai-head"><span class="chat-ai-mark">${AI_MARK}</span><b>CodeMap AI</b>`
      + `<span class="muted">${n ? `· đã tra ${n} chỗ` : m.done ? "" : "· đang đọc code"}</span>`
      + (m.done && m.text ? `<button type="button" class="chat-copy" data-copy="${i}" title="Chép câu trả lời">Chép</button>` : "") + `</div>`;
    const tools = n ? `<details class="chat-tools"${m.done ? "" : " open"}><summary>Xem ${n} bước AI tra cứu</summary>${m.tools.map(toolLine).join("")}</details>` : "";
    const body = m.text ? md(m.text)
      : (m.done ? "" : `<div class="chat-typing"><i></i><i></i><i></i><span>${n ? "Đang tra bản đồ" : "Đang nghĩ"}…</span></div>`);
    const err = m.error ? `<div class="chat-err">${esc(m.error)}</div>` : "";
    const meta = m.meta ? `<div class="chat-meta">${esc(m.meta)}</div>` : "";
    const note = m.note ? `<div class="chat-meta">${esc(m.note)}</div>` : "";
    return `<div class="chat-msg ai">${head}${tools}<div class="chat-ai-body">${note}${body}</div>${err}${meta}</div>`;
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
    log.innerHTML = conv.msgs.map((m, i) => msgHtml(m, i)).join("");
    if (scroll) log.scrollTop = log.scrollHeight;
  }
  function renderLast() {
    if (!conv.msgs.length) return render(false); // a new conversation started while the old answer was running
    const last = log.lastElementChild;
    const html = msgHtml(conv.msgs[conv.msgs.length - 1], conv.msgs.length - 1);
    const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    if (last && last.classList.contains("ai")) last.outerHTML = html; else render(false);
    if (nearBottom) log.scrollTop = log.scrollHeight;
  }
  async function copyText(btn, t) {
    try { await navigator.clipboard.writeText(t); btn.textContent = "Đã chép"; }
    catch { btn.textContent = "Không chép được"; }
    setTimeout(() => { btn.textContent = "Chép"; }, 1400);
  }
  log.addEventListener("click", (e) => {
    const cp = e.target.closest("[data-copy]");
    if (cp) { copyText(cp, conv.msgs[+cp.dataset.copy]?.text || ""); return; }
    const cc = e.target.closest("[data-copycode]");
    if (cc) { copyText(cc, cc.closest(".chat-code").querySelector("pre").textContent); return; }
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
    [log.lastElementChild, log.lastElementChild?.previousElementSibling].forEach((el) => el?.classList.add("enter"));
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
