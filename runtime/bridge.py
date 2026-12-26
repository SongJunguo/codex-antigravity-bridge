"""Line-delimited MCP stdio server for one desktop peer."""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop_tools
from settings import HOME, NAME, STATE, VERSION


def validate_root(root):
    if not root.is_dir() or not str(root).isprintable():
        raise ValueError("Invalid project directory")
    private = [HOME / ".gemini", STATE, HOME / ".local/share" / NAME]
    worktrees = HOME / ".codex/worktrees"
    if not (root.is_relative_to(worktrees) and len(root.relative_to(worktrees).parts) >= 2):
        private.append(HOME / ".codex")
    if (
        root == HOME or root in HOME.parents or root in (Path("/tmp"), Path("/var/tmp"))
        or any(root.is_relative_to(p) or p.is_relative_to(root) for p in private)
    ):
        raise ValueError("Choose a project directory outside the client state folders")


def dispatch(peer, message):
    if not isinstance(message, dict):
        return error(None, -32600, "Expected an object")
    if "id" not in message:
        return None
    rid = message["id"]
    method, params = message.get("method"), message.get("params", {})
    if not isinstance(params, dict):
        return error(rid, -32602, "Expected an object for params")
    nested = any(os.environ.get(key) == "1" for key in ("CAB_CHILD", "ARIS_DEBATE_CHILD"))
    tools = [] if nested else desktop_tools.definitions(peer)
    if method == "initialize":
        versions = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
        version = params.get("protocolVersion")
        result = {
            "protocolVersion": version if version in versions else versions[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": NAME + ("-opencode" if peer == "opencode" else ""), "version": VERSION},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": tools}
    elif method == "tools/call":
        name = params.get("name")
        if not any(name == t["name"] for t in tools):
            return error(rid, -32602, "Unknown or unavailable desktop tool")
        return desktop_tools.handle(peer, name, params.get("arguments", {}), rid, STATE, validate_root)
    else:
        return error(rid, -32601, "Method not found")
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("antigravity", "codex", "opencode"):
        sys.exit("Expected antigravity, codex or opencode")
    os.umask(0o077)
    for line in sys.stdin.buffer:
        try:
            reply = dispatch(sys.argv[1], json.loads(line))
        except (ValueError, RecursionError):
            reply = error(None, -32700, "Invalid JSON")
        if reply is not None:
            print(json.dumps(reply), flush=True)
