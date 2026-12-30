"""The MCP wire part shared by mcp_map.py (the web chat's map tools) and mcp_server.py (Claude Code / Codex on this
machine): newline-delimited JSON-RPC 2.0 on stdin/stdout. Standard library only."""
from __future__ import annotations

import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor


def serve(tools: list[dict], call, *, version: str = "1.0", instructions: str = "", on_client=None,
          workers: int = 1) -> int:
    """Answer until stdin closes. call(name, args) -> (text, is_error). on_client(clientInfo) once, at the start.
    workers > 1: tool calls run side by side, so a slow one (a build) does not hold up the others."""
    # The protocol gets private copies of the two pipes; stdin / stdout of this process and its children become
    # "nothing" / stderr. A child that inherits the stdin pipe hangs on Windows while this thread is reading it (git
    # did), and anything printed must not land between the protocol's lines.
    inp, out = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    names = {t["name"] for t in tools}
    lock = threading.Lock()

    def reply(mid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": mid}
        msg.update({"error": error} if error else {"result": result})
        data = json.dumps(msg, ensure_ascii=False).encode("utf-8", "replace") + b"\n"   # half an emoji: still an answer
        with lock:
            try:
                out.write(data)
                out.flush()
            except OSError:
                pass   # the AI closed the pipe

    def run(mid, params):
        try:
            if params.get("name") not in names:
                raise ValueError(f"không có công cụ {params.get('name')}")
            args = params.get("arguments")
            text, is_error = call(params["name"], args if isinstance(args, dict) else {})
        except (Exception, SystemExit) as ex:  # noqa: BLE001 — never crash the session: report the error to the AI
            text, is_error = (str(ex) if isinstance(ex, SystemExit) else f"Lỗi: {type(ex).__name__}: {ex}"), True
        reply(mid, {"content": [{"type": "text", "text": text}], "isError": is_error})

    pool = ThreadPoolExecutor(workers) if workers > 1 else None
    for raw in inp:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params")
        params = params if isinstance(params, dict) else {}
        if mid is None or method is None:
            continue  # notifications (initialized, cancelled…) need no answer
        if method == "initialize":
            if on_client:
                on_client(params.get("clientInfo") or {})
            r = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                 "serverInfo": {"name": "codemap", "title": "CodeMap", "version": version}}
            if instructions:
                r["instructions"] = instructions
            reply(mid, r)
        elif method == "tools/list":
            reply(mid, {"tools": tools})
        elif method == "tools/call":
            if pool:
                pool.submit(run, mid, params)
            else:
                run(mid, params)
        elif method == "ping":
            reply(mid, {})
        else:
            reply(mid, error={"code": -32601, "message": f"method not found: {method}"})
    if pool:
        pool.shutdown(wait=True)
    return 0
