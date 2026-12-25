"""AI chat for the web viewer: runs `claude -p` or `codex exec` (the user's own Claude Code / Codex login or
gateway, no API key here) with read-only tools, streams its answer back as small JSON events.

Safety: built-in tools limited to Read/Grep/Glob, MCP limited to the read-only code-map server, permission
mode dontAsk (anything that would need approval is refused), project folder added read-only via --add-dir,
the working folder is a neutral chat folder next to the map (so the project's CLAUDE.md / AGENTS.md, hooks
and .mcp.json are not loaded).

Skills on (the page's "Kỹ năng" switch, default): also the Skill tool, the chat plugin (../assets/codemap-chat: rules
appended to the system prompt + skills codemap-chat:*), and the read-only git tools map_changes / map_diff.
Skills off = the original behaviour, to compare old and new.

Codex (09/12/2026, for machines without Claude Code or by choice): `codex exec --json` in a neutral chat-codex
(skills off) / chat-codex-skills folder, sandbox read-only, approval never, MCP servers replaced by the code-map server only (each map tool marked
approval_mode="approve", otherwise exec cancels MCP calls), notify hook off. Rules go in AGENTS.md in that folder;
skills on = rules.md adapted + the plugin's skill files read by path. Follow-ups: `codex exec resume <id>`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime  # noqa: E402  skill or packaged app

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
MAX_SECONDS = 600
# Variables that make a nested Claude Code think it runs inside another session.
DROP_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT")
# Chat rules + skills as shipped: rules.md and skills/<name>.md. Not skills/<name>/SKILL.md, because Codex scans
# ~/.codex/skills recursively and would offer them as global skills. For Claude, build_plugin() copies them into a
# plugin folder next to the map (<chat folder>/plugin/codemap-chat/skills/<name>/SKILL.md). No plugin manifest: the
# Library refuses dot folders like .claude-plugin, and without one Claude Code names the plugin after its folder,
# so the skills are `codemap-chat:<name>`.
PLUGIN_DIR = runtime.ASSETS / "codemap-chat"
PLUGIN_NAME = "codemap-chat"
# Models the page may pick (passed as `claude -p --model`). From the Inwave I2 gateway's list for Claude Code CLI
# (tool models_list, 09/12/2026); GPT ids only work through that gateway. Empty choice = the machine's default.
MODELS = [
    ("claude-opus-5-5", "Opus 5.5", "Claude"), ("claude-sonnet-5-5", "Sonnet 5.5", "Claude"),
    ("claude-haiku-5-5", "Haiku 5.5", "Claude"),
    ("gpt-6.2-sol", "GPT-6.2 Sol", "GPT (qua gateway I2)"), ("gpt-6.2-astra", "GPT-6.2 Astra", "GPT (qua gateway I2)"),
    ("gpt-6.1-sol", "GPT-6.1 Sol", "GPT (qua gateway I2)"), ("gpt-6.1-terra", "GPT-6.1 Terra", "GPT (qua gateway I2)"),
    ("gpt-6-astra", "GPT-6 Astra", "GPT (qua gateway I2)"), ("gpt-6-luna", "GPT-6 Luna", "GPT (qua gateway I2)"),
]
MODEL_ALIASES = ("sonnet", "opus", "haiku")
# Models for `codex exec -m`: the I2 gateway's list for Codex CLI (models_list, 09/12/2026).
CODEX_MODELS = [
    ("gpt-6.2-sol", "GPT-6.2 Sol"), ("gpt-6.2-astra", "GPT-6.2 Astra"), ("gpt-6.1-sol", "GPT-6.1 Sol"),
    ("gpt-6.1-terra", "GPT-6.1 Terra"), ("gpt-6-astra", "GPT-6 Astra"), ("gpt-6-luna", "GPT-6 Luna"),
]
ENGINES = ("claude", "codex")
MAP_TOOLS = ("map_search", "map_node", "map_usages", "map_impact", "map_trace", "map_changes", "map_diff", "map_context")


def valid_model(model: str | None, engine: str = "claude") -> str | None:
    """The model id to pass, None for the machine default; ValueError for anything not on the list."""
    model = (model or "").strip()
    if not model:
        return None
    if engine == "codex":
        if any(model == m for m, _ in CODEX_MODELS):
            return model
    elif model in MODEL_ALIASES or any(model == m for m, *_ in MODELS):
        return model
    raise ValueError(f"model '{model[:40]}' không có trong danh sách")


def default_model() -> str | None:
    """The model `claude -p` uses when the page picks none, as Claude Code decides it: ANTHROPIC_MODEL in the
    environment, then the user settings' env.ANTHROPIC_MODEL, then its "model" (the chat runs with
    --setting-sources user). None = Claude Code's own default, unknown here. Only these keys are read."""
    if os.environ.get("ANTHROPIC_MODEL"):
        return os.environ["ANTHROPIC_MODEL"].strip() or None
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        s = json.loads((config / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    env = s.get("env") if isinstance(s, dict) else None
    for v in ((env or {}).get("ANTHROPIC_MODEL") if isinstance(env, dict) else None, s.get("model")):
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def codex_default_model() -> str | None:
    """`model = "…"` at the top level of ~/.codex/config.toml (before the first [table]); only that key is read."""
    try:
        text = (codex_home() / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            break
        m = re.match(r'model\s*=\s*"([^"]+)"', line)
        if m:
            return m.group(1)
    return None


def engines() -> list[dict]:
    """What the page may offer: each engine, installed or not, its default model and model list."""
    return [
        {"id": "claude", "available": bool(claude_path()), "defaultModel": default_model(),
         "models": [{"id": m, "label": lb, "group": g} for m, lb, g in MODELS]},
        {"id": "codex", "available": bool(codex_path()), "defaultModel": codex_default_model(),
         "models": [{"id": m, "label": lb, "group": "Codex"} for m, lb in CODEX_MODELS]},
    ]


def skill_names() -> list[str]:
    """Skills of the chat plugin (folder names), for the page."""
    d = PLUGIN_DIR / "skills"
    return sorted(p.stem for p in d.glob("*.md")) if d.is_dir() else []


def path_example(project: str) -> str:
    """A citation path as the web can open it: from the repo root, through this project's Unity folder."""
    return f"{project_prefix(project)}Assets/.../File.cs:123"


def project_prefix(project: str) -> str:
    """`<project>/` in the rules and skills = the Unity folder from the repo root ("" when the repo is the project)."""
    p = (project or "").strip("/")
    return f"{p}/" if p and p != "." else ""


def rules_text(project: str = "") -> str:
    f = PLUGIN_DIR / "rules.md"
    text = f.read_text(encoding="utf-8") if f.is_file() else ""
    return text.replace("<project>/", project_prefix(project))


def build_plugin(workdir: Path, project: str) -> Path:
    """The Claude plugin folder for --plugin-dir, rebuilt from the shipped skill files (written only when changed)."""
    plugin = workdir / "plugin" / PLUGIN_NAME
    want = {}
    for f in sorted((PLUGIN_DIR / "skills").glob("*.md")):
        want[f.stem] = f.read_text(encoding="utf-8").replace("<project>/", project_prefix(project))
    skills = plugin / "skills"
    if skills.is_dir():
        for d in skills.iterdir():
            if d.is_dir() and d.name not in want:
                shutil.rmtree(d, ignore_errors=True)
    for name, text in want.items():
        out = skills / name / "SKILL.md"
        try:
            if out.read_text(encoding="utf-8") == text:
                continue
        except OSError:
            pass
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    return plugin


def claude_path() -> str | None:
    return shutil.which("claude")


def codex_path() -> str | None:
    return shutil.which("codex")


def session_exists(workdir: Path, session_id: str, engine: str = "claude") -> bool:
    """Can `claude --resume <id>` find this conversation? Claude Code keeps it in
    <config>/projects/<cwd with every non-alphanumeric char replaced by '-'>/<id>.jsonl, and deletes old ones
    (cleanupPeriodDays). The chat folder may also have moved (map stored elsewhere).
    Codex keeps it in <CODEX_HOME>/sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl (any folder)."""
    if engine == "codex":
        d = codex_home() / "sessions"
        return d.is_dir() and any(d.rglob(f"rollout-*-{session_id}.jsonl"))
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    folder = re.sub(r"[^A-Za-z0-9]", "-", str(workdir.resolve()))
    return (config / "projects" / folder / f"{session_id}.jsonl").is_file()


def system_prompt(project: str, root: str, generated: str) -> str:
    return (
        f"Bạn là trợ lý đọc code cho project Unity \"{project}\" (gốc repo: {root}; thư mục project Unity tính từ gốc "
        f"repo: `{project_prefix(project) or './'}`, trong luật/kỹ năng viết là `<project>/`). Chỉ đọc, không sửa gì.\n"
        "Bạn có bản đồ code chính xác (Roslyn + nối dây Unity: prefab/scene gắn script, event Inspector, "
        "Animation Event, prefab lồng; gọi bằng chuỗi hằng Invoke/SendMessage/Resources.Load, khớp theo tên) qua công cụ mcp__codemap__*: map_search để tìm id, map_node để xem ai dùng "
        "nó / nó dùng gì, map_usages để xem từng chỗ dùng kèm file:dòng, map_impact để đi lên nhiều tầng (sửa X thì "
        "tới đâu), map_trace để thấy đường chạy từ nút Inspector / hàm Unity tự gọi / test tới nó (cần thử màn nào). "
        "Câu hỏi kiểu 'ai gọi / ai dùng / sửa thì "
        "ảnh hưởng gì' hãy dùng bản đồ trước rồi Read để đọc code; grep dễ sót các chỗ Unity nối qua Inspector.\n"
        f"Bản đồ dựng lúc {generated}; nếu code có thể đã đổi sau đó thì nói rõ.\n"
        "Khi giải thích 'lúc nào / tại sao / làm gì', hãy Read đoạn code liên quan trước rồi mới trả lời; "
        "đừng đoán. Chỉ nói 'chưa chắc' khi thật sự không đọc được.\n"
        "Trả lời tiếng Việt, ngắn gọn, dễ hiểu, đi thẳng vào ý. Mỗi dẫn chứng ghi ĐẦY ĐỦ đường dẫn tương đối từ "
        f"gốc repo kèm dòng, dạng `{path_example(project)}` (không viết tắt kiểu `:123`), "
        "để người đọc bấm mở được."
    )


def codex_agents_md(project: str, root: str, generated: str, skills: bool) -> str:
    """The Claude system prompt + rules, reworded for Codex: no Read/Skill tools (files are read with read-only
    shell commands), MCP tools by their bare names, skills = files read by path."""
    text = system_prompt(project, root, generated)
    text = text.replace("qua công cụ mcp__codemap__*:", "qua công cụ MCP `codemap`:").replace("rồi Read để đọc code", "rồi đọc code")
    text = text.replace("hãy Read đoạn code", "hãy đọc đoạn code")
    text += ("\n\nĐọc file chỉ bằng lệnh không ghi gì: `Get-Content -Encoding UTF8 -LiteralPath <file>` (thiếu "
             "`-Encoding UTF8` thì Windows PowerShell đọc sai dấu tiếng Việt), `rg -n <mẫu> <thư mục>`. "
             "Không chạy lệnh sửa file, build, git commit hay cài đặt. Dẫn chứng ghi trong backtick, "
             "không dùng link markdown `[..](..)`.")
    if skills:
        rules = rules_text(project)
        rules = rules.replace("`mcp__codemap__", "`")
        rules = rules.replace("Gọi công cụ `Skill` **trước khi trả lời**",
                              "Đọc file kỹ năng tương ứng (`Get-Content -Encoding UTF8 -LiteralPath <file>`) **trước khi trả lời**")
        rules = re.sub(r"`codemap-chat:([\w-]+)`",
                       lambda m: "`" + (PLUGIN_DIR / "skills" / f"{m.group(1)}.md").as_posix() + "`", rules)
        rules = rules.replace("Chỉ dùng kỹ năng có tiền tố `codemap-chat:`.", "Chỉ dùng các file kỹ năng trong bảng.")
        rules += ("\n\nTrong file kỹ năng: `Read` = đọc file, `Grep` = `rg`, `Glob` = tìm file, `map_*` = công cụ "
                  "MCP `codemap`.\n")
        text += "\n\n" + rules
    return text


def _toml(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)  # a JSON string is a valid TOML basic string


def kill_tree(proc: subprocess.Popen | None):
    """Stop a CLI and everything it started: `claude` / `codex` may be a .cmd wrapper around node, and a chat
    starts the MCP server."""
    if proc and proc.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                               timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            if proc.poll() is None:
                proc.kill()
        except (OSError, subprocess.TimeoutExpired):
            pass


class ChatRun:
    """One chat turn = one `claude -p` / `codex exec` process. Iterate .events() to stream; .kill() to stop."""

    def __init__(self, *, db: Path, root: Path, workdir: Path, prompt: str, session_id: str | None,
                 project: str, generated: str, skills: bool = False, model: str | None = None,
                 engine: str = "claude"):
        self.proc: subprocess.Popen | None = None
        self.stderr_tail = ""
        self.engine = engine if engine in ENGINES else "claude"
        if session_id and not UUID_RE.match(session_id):
            raise ValueError("sessionId không hợp lệ")
        if self.engine == "codex":
            cmd, env = self._codex_cmd(db, root, workdir, session_id, project, generated, skills, model)
        else:
            cmd, env = self._claude_cmd(db, root, workdir, session_id, project, generated, skills, model)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.proc = subprocess.Popen(cmd, cwd=str(workdir), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, creationflags=flags)
        # error output read and time limit running BEFORE the prompt goes in: a prompt bigger than the pipe (~4 KB)
        # could otherwise block on a CLI that writes errors first, or fail with a bare "Invalid argument" when the
        # CLI already quit (its own message then stays readable in stderr_tail)
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        self._timer = threading.Timer(MAX_SECONDS, self.kill)
        self._timer.daemon = True
        self._timer.start()
        threading.Thread(target=self._send, args=(prompt.encode("utf-8"),), daemon=True).start()

    def _send(self, data: bytes):
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.close()
        except OSError:
            pass   # the CLI quit early: events() reports it with its error output

    def _codex_cmd(self, db, root, workdir, session_id, project, generated, skills, model):
        exe = codex_path()
        if not exe:
            raise FileNotFoundError("Không tìm thấy lệnh `codex` (Codex CLI) trên máy.")
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "AGENTS.md").write_text(codex_agents_md(project, str(root), generated, skills), encoding="utf-8")
        server = runtime.py_cmd("mcp_map", "--db", str(db), *(["--git"] if skills else []))
        tools = ",".join(f'{t}={{approval_mode="approve"}}' for t in MAP_TOOLS)
        mcp = ("mcp_servers={codemap={command=" + _toml(server[0]) + ",args=[" + ",".join(map(_toml, server[1:]))
               + "],tools={" + tools + "}}}")
        model = valid_model(model, "codex")
        self.model = model or codex_default_model()
        opts = ["--json", "--skip-git-repo-check", "-c", 'approval_policy="never"', "-c", 'sandbox_mode="read-only"',
                "-c", "notify=[]", "-c", mcp] + (["-m", model] if model else [])
        cmd = [exe, "exec"] + (["resume"] + opts + [session_id, "-"] if session_id else opts + ["-"])
        return cmd, dict(os.environ)

    def _claude_cmd(self, db, root, workdir, session_id, project, generated, skills, model):
        exe = claude_path()
        if not exe:
            raise FileNotFoundError("Không tìm thấy lệnh `claude` (Claude Code) trên máy.")
        workdir.mkdir(parents=True, exist_ok=True)
        mcp_cfg = workdir / ("codemap-mcp-skills.json" if skills else "codemap-mcp.json")
        server = runtime.py_cmd("mcp_map", "--db", str(db), *(["--git"] if skills else []))
        mcp_cfg.write_text(json.dumps({"mcpServers": {"codemap": {"command": server[0], "args": server[1:]}}},
                                      ensure_ascii=False), encoding="utf-8")
        prompt_text = system_prompt(project, str(root), generated)
        if skills:
            prompt_text += "\n\n" + rules_text(project)
        # in a file, not on the command line: an npm-installed `claude` is a .cmd wrapper and cmd.exe cuts
        # arguments at line breaks
        prompt_file = workdir / ("system-prompt-skills.md" if skills else "system-prompt.md")
        prompt_file.write_text(prompt_text, encoding="utf-8")
        cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
               "--tools", "Read,Grep,Glob" + (",Skill" if skills else ""),
               "--allowedTools", "mcp__codemap" + (",Skill" if skills else ""),
               "--permission-mode", "dontAsk",
               "--strict-mcp-config", "--mcp-config", str(mcp_cfg),
               "--setting-sources", "user",
               "--add-dir", str(root),
               "--append-system-prompt-file", str(prompt_file)]
        if skills:
            cmd += ["--plugin-dir", str(build_plugin(workdir, project))]
        model = valid_model(model, "claude")
        if model:
            cmd += ["--model", model]  # wins over the machine's ANTHROPIC_MODEL / settings model; works with --resume
        if session_id:
            cmd += ["--resume", session_id]
        return cmd, {k: v for k, v in os.environ.items() if k not in DROP_ENV}

    def _drain_stderr(self):
        for raw in self.proc.stderr:
            self.stderr_tail = (self.stderr_tail + raw.decode("utf-8", "replace"))[-4000:]

    def kill(self):
        kill_tree(self.proc)

    def events(self):
        """Yield dicts: session, text (delta), tool, done, error."""
        return self._codex_events() if self.engine == "codex" else self._claude_events()

    def _codex_events(self):
        """`codex exec --json`: thread.started, item.started/completed (agent_message, mcp_tool_call,
        command_execution, reasoning), error (may be a retry notice), turn.completed / turn.failed.
        Messages arrive whole (no deltas)."""
        t0 = time.time()
        wrote = False
        ended = False
        last_err = ""
        try:
            for raw in self.proc.stdout:
                try:
                    o = json.loads(raw)
                except ValueError:
                    continue
                t = o.get("type")
                it = o.get("item") or {}
                if t == "thread.started":
                    yield {"t": "session", "id": o.get("thread_id"), "model": self.model}
                elif t == "item.started" and it.get("type") == "mcp_tool_call":
                    yield {"t": "tool", "name": "mcp__codemap__" + str(it.get("tool") or ""),
                           "input": _short_input(it.get("arguments") or {})}
                elif t == "item.started" and it.get("type") == "command_execution":
                    yield {"t": "tool", "name": "Shell", "input": _short_cmd(str(it.get("command") or ""))}
                elif t == "item.completed" and it.get("type") == "agent_message" and it.get("text"):
                    yield {"t": "text", "d": ("\n\n" if wrote else "") + it["text"]}
                    wrote = True
                elif t == "error":
                    last_err = str(o.get("message") or "")
                elif t == "turn.failed":
                    ended = True
                    yield {"t": "error", "msg": str((o.get("error") or {}).get("message") or last_err or "lỗi")}
                elif t == "turn.completed":
                    ended = True
                    yield {"t": "done", "ms": int((time.time() - t0) * 1000)}
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass  # killed in finally
            if not ended:
                tail = (last_err or self.stderr_tail.strip()).splitlines()[-3:]
                yield {"t": "error", "msg": "Codex dừng giữa chừng" + (": " + " | ".join(tail) if tail else
                       (" (quá thời gian)" if time.time() - t0 >= MAX_SECONDS else ""))}
        finally:
            self._timer.cancel()
            self.kill()

    def _claude_events(self):
        t0 = time.time()
        streamed = False
        got_result = False
        try:
            for raw in self.proc.stdout:
                try:
                    o = json.loads(raw)
                except ValueError:
                    continue
                if o.get("parent_tool_use_id"):
                    continue
                t = o.get("type")
                if t == "system" and o.get("subtype") == "init":
                    yield {"t": "session", "id": o.get("session_id"), "model": o.get("model")}
                elif t == "stream_event":
                    ev = o.get("event") or {}
                    if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                        streamed = True
                        yield {"t": "text", "d": ev["delta"].get("text", "")}
                    elif ev.get("type") == "content_block_start" and (ev.get("content_block") or {}).get("type") == "text" and streamed:
                        yield {"t": "text", "d": "\n\n"}
                elif t == "assistant":
                    for b in (o.get("message") or {}).get("content") or []:
                        if b.get("type") == "tool_use":
                            yield {"t": "tool", "name": b.get("name", ""), "input": _short_input(b.get("input") or {})}
                elif t == "result":
                    got_result = True
                    text = o.get("result") or ""
                    if o.get("is_error"):
                        yield {"t": "error", "msg": text or o.get("subtype") or "lỗi"}
                    elif not streamed and text:
                        yield {"t": "text", "d": text}
                    yield {"t": "done", "ms": o.get("duration_ms") or int((time.time() - t0) * 1000),
                           "cost": o.get("total_cost_usd"), "turns": o.get("num_turns"), "session": o.get("session_id")}
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass  # killed in finally
            if not got_result:
                tail = self.stderr_tail.strip().splitlines()[-3:]
                yield {"t": "error", "msg": "Claude dừng giữa chừng" + (": " + " | ".join(tail) if tail else
                       (" (quá thời gian)" if time.time() - t0 >= MAX_SECONDS else ""))}
        finally:
            self._timer.cancel()
            self.kill()


# ---------- Mực (the page's helper): which app feature does a question mean? ----------
ASSIST_SECONDS = 38          # one try at most (Claude haiku: a few seconds; Codex: ~20 s)
ASSIST_DEADLINE = 40         # all tries together; the page gives up at 45 s
_ASSIST_SLOTS = threading.BoundedSemaphore(2)   # at most two at once (Esc on the page does not stop a running one)


def assist(req: dict) -> tuple[dict, int]:
    """The helper on the page could not match a question to a feature by itself: ask the machine's AI to pick one.
    Sends only the question and the list of the app's features (no code, no map). Engine = the one the chat uses
    (falls back to the other); no tools, no MCP, a neutral temp folder. -> ({id|null, code: bool, engine}, 200)."""
    q = str(req.get("q") or "").strip()[:300]
    items = req.get("items")
    if not q or not isinstance(items, list):
        return {"error": "thiếu câu hỏi"}, 400
    rows, ids = [], set()
    for it in items[:200]:
        if isinstance(it, list) and len(it) >= 2 and all(isinstance(x, str) for x in it[:3]):
            ids.add(it[0][:40])
            rows.append(f"{it[0][:40]} | {it[1][:80]}" + (f" | {it[2][:300]}" if len(it) > 2 else ""))
    if not rows:
        return {"error": "thiếu danh sách chức năng"}, 400
    prompt = (
        "Bạn là bộ chọn chức năng cho trợ lý của app CodeMap (app xem bản đồ code của project Unity: chấm = class / "
        "prefab, dây = ai dùng ai, có tab Hỏi AI để hỏi về code). Người dùng hỏi trợ lý:\n"
        f"«{q}»\n\nCác chức năng của app (id | tên | vài cách hỏi — việc nó làm):\n" + "\n".join(rows) + "\n\n"
        "Hiểu ý chính của câu hỏi (người dùng có thể gõ sai chính tả, câu dài), rồi chọn MỘT id có việc làm giải quyết "
        "đúng điều đó. Chỉ chọn id giới thiệu app khi người dùng hỏi app là gì / dùng để làm gì. Nếu câu hỏi là về NỘI "
        "DUNG code của project (một hàm / class làm gì, lỗi, logic, vì sao chạy sai) chứ không phải cách dùng app thì "
        "code=true. Không chức năng nào giải quyết được thì id=null (đừng đoán bừa). Không giải thích. Chỉ trả về đúng "
        "một dòng JSON dạng "
        '{"id": "<id hoặc null>", "code": true hoặc false}'
    )
    engine = req.get("engine") if req.get("engine") in ENGINES else "claude"
    if not _ASSIST_SLOTS.acquire(blocking=False):
        return {"error": "Đang có câu khác chờ AI, thử lại sau ít giây."}, 429
    try:
        return _assist_pick(prompt, ids, engine)
    finally:
        _ASSIST_SLOTS.release()


def _assist_pick(prompt: str, ids: set, engine: str) -> tuple[dict, int]:
    end = time.time() + ASSIST_DEADLINE
    for eng in [engine] + [e for e in ENGINES if e != engine]:
        text = _assist_run(eng, prompt, end)
        if text is None:
            continue
        m = re.search(r"\{[^{}]*\}", text)
        try:
            o = json.loads(m.group(0)) if m else {}
        except ValueError:
            o = {}
        pid = o.get("id") if isinstance(o.get("id"), str) and o.get("id") in ids else None
        return {"id": pid, "code": bool(o.get("code")), "engine": eng}, 200
    return {"error": "Không có Claude Code / Codex nào trên máy trả lời được."}, 503


def _assist_run(engine: str, prompt: str, end: float) -> str | None:
    """One short AI call without tools, before `end` (time.time()); the answer text, or None (not installed,
    failed, too slow)."""
    exe = codex_path() if engine == "codex" else claude_path()
    if not exe:
        return None
    workdir = Path(tempfile.gettempdir()) / "codemap-assist"
    workdir.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if engine == "codex":
        tries = [[exe, "exec", "--json", "--skip-git-repo-check", "-c", 'approval_policy="never"', "-c",
                  'sandbox_mode="read-only"', "-c", "notify=[]", "-c", "mcp_servers={}", "-"]]
        env = dict(os.environ)
    else:
        base = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--setting-sources", "user",
                "--permission-mode", "dontAsk"]
        tries = [base + ["--model", "haiku"], base]   # a small fast model; the machine's default if that is refused
        env = {k: v for k, v in os.environ.items() if k not in DROP_ENV}
    for cmd in tries:
        left = min(ASSIST_SECONDS, end - time.time())
        if left < 3:
            return None
        try:
            p = subprocess.Popen(cmd, cwd=str(workdir), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, creationflags=flags)
        except OSError:
            return None
        try:
            stdout, _ = p.communicate(prompt.encode("utf-8"), timeout=left)
        except (OSError, subprocess.TimeoutExpired):
            # subprocess.run would kill only the direct child (a .cmd wrapper) and then wait for its node child
            # with no limit, still spending the AI quota: stop the whole tree instead
            kill_tree(p)
            try:
                p.communicate(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            return None
        out = stdout.decode("utf-8", "replace")
        if engine == "codex":
            texts = []
            for raw in out.splitlines():
                try:
                    o = json.loads(raw)
                except ValueError:
                    continue
                it = o.get("item") or {}
                if o.get("type") == "item.completed" and it.get("type") == "agent_message" and it.get("text"):
                    texts.append(it["text"])
            if texts:
                return "\n".join(texts)
            continue
        try:
            o = json.loads(out)
        except ValueError:
            continue
        if not o.get("is_error") and o.get("result"):
            return str(o["result"])
    return None


def _short_cmd(cmd: str) -> str:
    """`"C:\\…\\powershell.exe" -Command "rg -n …"` -> `rg -n …`."""
    m = re.match(r'^\s*"?[^"]*?(?:powershell|pwsh|cmd)(?:\.exe)?"?\s+(?:-Command|/c)\s+(.*)$', cmd, re.I | re.S)
    if m:
        cmd = m.group(1).strip()
        if len(cmd) >= 2 and cmd[0] == cmd[-1] == '"':
            cmd = cmd[1:-1]
    return cmd.replace("\\\\", "\\")[:160]


def _short_input(inp: dict) -> str:
    for key in ("file_path", "pattern", "query", "id", "path", "skill", "base"):
        if inp.get(key):
            v = str(inp[key])
            if key == "pattern" and inp.get("path"):
                v += f"  ({inp['path']})"
            return v[:160]
    return json.dumps(inp, ensure_ascii=False)[:160]
