"""Run as an Antigravity App sidecar, serving only this user's local socket."""

import fcntl
import json
import os
import socket
import socketserver
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agy_desktop import AppError, LIMIT, dispatch
from settings import AGENTAPI, SOCKET, STATE, VERSION


class Handler(socketserver.StreamRequestHandler):
    timeout = 25

    def handle(self):
        _, uid, _ = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            return
        data = self.rfile.readline(LIMIT + 1)
        if not data.endswith(b"\n") or len(data) > LIMIT:
            return
        try:
            operation = json.loads(data)
            if operation == {"op": "health"}:
                result = {
                    "status": "ready",
                    "version": 2,
                    "bridgeVersion": VERSION,
                    "modelSelection": True,
                    "product": Path(os.getenv("ANTIGRAVITY_EXECUTABLE_DATA_DIR", "")).parent.parent.parent.name,
                    "service": bool(
                        os.getenv("ANTIGRAVITY_LS_ADDRESS") and os.getenv("ANTIGRAVITY_CSRF_TOKEN")
                    ),
                    "agentapi": Path(AGENTAPI).is_file() and os.access(AGENTAPI, os.X_OK),
                }
            else:
                result = dispatch(operation)
        except AppError as error:
            result = {"error": str(error)}
        except Exception:
            # Client exceptions can contain private prompt text or local App metadata.
            result = {"error": "Desktop service request failed. Inspect the conversation before retrying"}
        self.wfile.write(json.dumps(result).encode() + b"\n")


def serve():
    os.umask(0o077)
    if "antigravity-cli" in Path(os.getenv("ANTIGRAVITY_EXECUTABLE_DATA_DIR", "")).parts:
        return
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    if STATE.is_symlink() or STATE.stat().st_uid != os.getuid() or STATE.stat().st_mode & 0o077:
        raise RuntimeError("private state directory required")
    with (STATE / "host.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if SOCKET.is_socket():
            SOCKET.unlink()
        with socketserver.UnixStreamServer(str(SOCKET), Handler) as server:
            SOCKET.chmod(0o600)
            server.serve_forever(poll_interval=2)


if __name__ == "__main__":
    serve()
