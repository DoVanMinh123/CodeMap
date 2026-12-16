#!/usr/bin/env python3
"""Read-only MCP server (stdio) that lets the chat's Claude query the code map.

Started by server.py for each chat turn through `claude -p --mcp-config`. Tools:
  map_search(query)      find node ids by name
  map_node(id)           who uses it / what it uses (class level for classes), members, Unity wiring
  map_usages(id)         every place that uses it, with file:line
  map_impact(id, depth?) what depends on it, several levels up, + entry points and tests to try (impact.py)
  map_trace(id, from?)   how a run reaches it: shortest path from each entry point (Unity message, Inspector
                         event, start-up attribute, test), or from one given node (flow.py)
With --git (chat skills on), also:
  map_changes(base?)     files changed in git and the code members they touch (changes.py)
  map_diff(path, base?)  the diff of one changed file
  map_context(base?, tokens?)  the code around the change (callers, callees, neighbours) as header lines, ranked
                         and cut to a token budget (context.py)
Standard library only; speaks newline-delimited JSON-RPC 2.0 on stdin/stdout.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ inside the skill folder
sys.path.insert(0, str(Path(__file__).resolve().parent))
import changes  # noqa: E402
import map_text  # noqa: E402
from server import Store  # noqa: E402

TOOLS = [
    {"name": "map_search",
     "description": "Tìm nút trong bản đồ code theo tên (class, hàm, field, prefab, scene…) hoặc một phần id. "
                    "Trả về id dùng cho map_node / map_usages, kèm file:dòng.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "map_node",
     "description": "Xem một nút theo id: ai dùng nó, nó dùng gì (class thì gộp theo class, kèm loại dây và số lần), "
                    "thành viên, prefab/scene gắn script, event Inspector, Animation Event. Chính xác hơn grep.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "map_impact",
     "description": "Ai phụ thuộc vào một nút, đi lên nhiều tầng (1 = dùng trực tiếp, 2 = dùng qua tầng 1…), kể cả "
                    "prefab/scene/Inspector và gọi qua class cha/interface; cuối có điểm vào để thử (hàm Unity tự gọi, "
                    "nút Inspector) và test chạm tới. Dùng cho 'sửa X thì ảnh hưởng tới đâu'.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"},
                                                      "depth": {"type": "integer", "minimum": 1, "maximum": 4}},
                     "required": ["id"]}},
    {"name": "map_trace",
     "description": "Đường chạy tới một nút: bỏ trống from = đường ngắn nhất từ mỗi điểm vào (nút/event Inspector "
                    "trong prefab, hàm Unity tự gọi như Start/Update, [RuntimeInitializeOnLoadMethod], test) tới nó — "
                    "trả lời 'bấm gì / màn nào thì chạy tới đây, test nào chạm tới'; có from = đường ngắn nhất từ "
                    "nút from tới nút id (đi qua lời gọi, event, Inspector, gọi qua class cha/interface). depth = số bước "
                    "đi ngược tối đa (mặc định 10, có from: 15).",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "from": {"type": "string"},
                                                      "depth": {"type": "integer", "minimum": 1, "maximum": 15}},
                     "required": ["id"]}},
    {"name": "map_usages",
     "description": "Liệt kê từng chỗ dùng một nút (class: mọi thành viên của nó, từ bên ngoài class) kèm file:dòng.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "limit": {"type": "integer"}},
                     "required": ["id"]}},
]
GIT_TOOLS = [
    {"name": "map_changes",
     "description": "Thay đổi trong git (chỉ đọc): file đã đổi + khai báo code bị chạm kèm số chỗ dùng và mức rủi ro "
                    "(CAO/VỪA/THẤP/CHƯA RÕ/MỚI, kèm lý do: dây Unity, field serialized, đổi dòng khai báo…). "
                    "Bỏ trống base = chưa commit (đĩa so với HEAD); base = nhánh/commit (main, origin/main, HEAD~3) "
                    "= mọi thay đổi từ điểm tách nhánh tới bản trên đĩa, kèm danh sách commit.",
     "inputSchema": {"type": "object", "properties": {"base": {"type": "string"}}}},
    {"name": "map_diff",
     "description": "Nội dung diff (unified, 3 dòng ngữ cảnh) của một file trong danh sách map_changes. "
                    "Dùng cùng base với map_changes.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "base": {"type": "string"}},
                     "required": ["path"]}},
    {"name": "map_context",
     "description": "Gói ngữ cảnh quanh thay đổi: các khai báo liên quan nhất tới chỗ đổi (ai gọi nó, nó gọi gì, "
                    "hàng xóm) in dạng dòng khai báo theo file:dòng, xếp hạng và cắt vừa ngân sách token (mặc định "
                    "1500). Dùng khi cần hiểu chỗ đổi nằm trong bối cảnh nào mà không đọc cả file. Cùng base với "
                    "map_changes.",
     "inputSchema": {"type": "object", "properties": {"base": {"type": "string"},
                                                      "tokens": {"type": "integer", "minimum": 300, "maximum": 8000}}}},
]


def call(store: Store, name: str, args: dict) -> tuple[str, bool]:
    if name in ("map_changes", "map_diff", "map_context"):
        try:
            if name == "map_changes":
                return changes.changes(store, str(args.get("base") or "")), False
            if name == "map_context":
                try:
                    tokens = int(args.get("tokens") or 1500)
                except (TypeError, ValueError):
                    tokens = 1500
                return changes.context(store, str(args.get("base") or ""), tokens), False
            return changes.diff(store, str(args.get("path", "")), str(args.get("base") or "")), False
        except changes.GitError as ex:
            return f"Lỗi git: {ex}", True
    if name == "map_search":
        return map_text.search(store, str(args.get("query", ""))), False
    if name in ("map_node", "map_usages", "map_impact", "map_trace"):
        nid, notes = str(args.get("id", "")), []
        nid = _pick(store, nid, notes)
        if name == "map_trace":
            frm = _pick(store, str(args.get("from") or ""), notes) if args.get("from") else ""
            try:
                depth = int(args.get("depth") or 0)
            except (TypeError, ValueError):
                depth = 0
            text = map_text.trace(store, nid, frm, max(1, min(depth, 15)) if depth else None)
        elif name == "map_impact":
            try:
                depth = int(args.get("depth") or 3)
            except (TypeError, ValueError):
                depth = 3
            text = map_text.impact(store, nid, max(1, min(depth, 4)))
        elif name == "map_node":
            text = map_text.node(store, nid)
        else:
            text = map_text.usages(store, nid, max(1, min(int(args.get("limit") or 30), 60)))
        if text is None:
            return f"Không có nút id '{nid}'. Dùng map_search để lấy id đúng.", True
        return "\n".join(notes + [text]), False
    return f"Không có công cụ {name}.", True


def _pick(store, what: str, notes: list[str]) -> str:
    """An id as given, or the best match for a loosely typed name (map_text.resolve); the choice goes to notes."""
    nid, others = map_text.resolve(store, what)
    if nid is None:
        if others:
            notes.append(f"(không có nút khớp '{what}'; gần giống: {', '.join(others)})")
        return what
    if nid != what:
        notes.append(f"(id '{what}' -> lấy {nid}" + (f"; khác: {', '.join(others)}" if others else "") + ")")
    return nid


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--git", action="store_true", help="also offer map_changes / map_diff")
    a = ap.parse_args()
    tools = TOOLS + (GIT_TOOLS if a.git else [])
    store = Store(Path(a.db))
    out = sys.stdout.buffer

    def reply(mid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": mid}
        msg.update({"error": error} if error else {"result": result})
        out.write(json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n")
        out.flush()

    for raw in sys.stdin.buffer:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            continue  # notifications (initialized, cancelled…) need no answer
        try:
            if method == "initialize":
                reply(mid, {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "codemap", "version": "1.0"}})
            elif method == "tools/list":
                reply(mid, {"tools": tools})
            elif method == "tools/call":
                if params.get("name") not in {t["name"] for t in tools}:
                    raise ValueError(f"không có công cụ {params.get('name')}")
                text, is_error = call(store, params.get("name", ""), params.get("arguments") or {})
                reply(mid, {"content": [{"type": "text", "text": text}], "isError": is_error})
            elif method == "ping":
                reply(mid, {})
            else:
                reply(mid, error={"code": -32601, "message": f"method not found: {method}"})
        except Exception as ex:  # never crash the chat: report the error to Claude
            reply(mid, {"content": [{"type": "text", "text": f"Lỗi: {type(ex).__name__}: {ex}"}], "isError": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
