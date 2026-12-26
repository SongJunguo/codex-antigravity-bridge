"""One Codex Desktop app-server turn. No API key handling, CLI exec or retry."""

from __future__ import annotations

import fcntl
import json
import math
import os
import re
import select
import subprocess
import time
import uuid
from collections import deque
from contextlib import contextmanager, ExitStack
from pathlib import Path

from settings import CODEX_BIN, CODEX_EFFORT, CODEX_MODEL, STATE, VERSION

DECLINE = {
    "item/commandExecution/requestApproval": {"decision": "decline"},
    "item/fileChange/requestApproval": {"decision": "decline"},
    "item/permissions/requestApproval": {"permissions": {}, "scope": "turn"},
    "item/tool/requestUserInput": {"answers": {}},
    "mcpServer/elicitation/request": {"action": "decline", "content": None, "_meta": None},
    "execCommandApproval": {"decision": "denied"},
    "applyPatchApproval": {"decision": "denied"},
}


class DesktopError(RuntimeError):
    """Only fixed diagnostics are public. Identifiers belong in private receipts."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.thread_id = self.turn_id = None
        self.submitted = False


def _turn_failure(turn):
    # The provider's message and additionalDetails can contain user text.
    info = (turn.get("error") or {}).get("codexErrorInfo")
    if isinstance(info, dict):
        info = next(iter(info), None)
    if info in ("sessionBudgetExceeded", "usageLimitExceeded", "rateLimitExceeded"):
        return DesktopError("quota", "Codex usage or rate limit reached")
    if info == "unauthorized":
        return DesktopError("auth", "Codex desktop sign-in required")
    if info == "modelNotFound":
        return DesktopError("model", "Selected Codex model is unavailable")
    if info == "contextWindowExceeded":
        return DesktopError("context", "Codex thread context is full")
    if info in ("httpConnectionFailed", "responseStreamConnectionFailed", "responseStreamDisconnected"):
        return DesktopError("disconnected", "Codex provider connection was lost")
    return DesktopError("turn", "Codex turn failed or was interrupted")


def _uuid(value):
    try:
        if isinstance(value, str) and str(uuid.UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise DesktopError("id", "Expected a canonical Codex UUID")


def _path(value):
    if isinstance(value, (str, Path)):
        path = Path(value)
        if path.is_absolute() and path.is_dir():
            return path.resolve(strict=True)
    raise DesktopError("cwd", "Expected an existing absolute project directory")


@contextmanager
def _lock(thread_id):
    """Serialize this bridge's clients. Other clients still require a live status check."""
    if thread_id is None:
        yield
        return
    directory = STATE / "desktop-locks"
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise DesktopError("state", "A private lock directory is required")
    fd = os.open(directory / thread_id, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DesktopError("busy", "Another desktop request owns this thread") from None
        yield
    finally:
        os.close(fd)


def _launch():
    env = {
        k: v
        for k, v in os.environ.items()
        if k == "CODEX_HOME" or not k.startswith(("CODEX_", "AGY_EXEC_", "ANTIGRAVITY_"))
    }
    env.pop("AGY_BIN", None)
    env["CAB_CHILD"] = "1"
    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
    socket = home / "app-server-control/app-server-control.sock"
    # Never spawn a daemon or switch transports after sending a request.
    proxy = socket.is_socket()
    command = [CODEX_BIN, "app-server"] + (["proxy", "--sock", str(socket)] if proxy else [])
    return command, env, "app-server-proxy" if proxy else "app-server-stdio"


class _RPC:
    """Deadline covers the handshake, pending tool requests and the entire turn."""

    def __init__(self, proc, deadline):
        self.proc, self.deadline = proc, deadline
        self.buffer = bytearray()
        self.ready = deque()
        self.seq = 0
        self.pending = deque()
        os.set_blocking(self.proc.stdin.fileno(), False)

    def _wait(self, write=False):
        remaining = self.deadline - time.monotonic()
        readable, writable, _ = select.select(
            [] if write else [self.proc.stdout], [self.proc.stdin] if write else [], [], max(0, remaining)
        )
        if remaining <= 0 or not (readable or writable):
            raise DesktopError(
                "timeout", "Codex desktop timeout. Check the original conversation before retrying"
            )

    def send(self, message):
        payload = memoryview((json.dumps(message, ensure_ascii=False) + "\n").encode())
        while payload:
            self._wait(write=True)
            payload = payload[os.write(self.proc.stdin.fileno(), payload) :]

    def receive(self):
        while True:
            while not self.ready:
                self._wait()
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                if not chunk:
                    raise DesktopError("disconnected", "Codex desktop transport closed before completion")
                self.buffer.extend(chunk)
                if b"\n" in chunk:
                    self.ready.extend(self.buffer.split(b"\n"))
                    self.buffer = self.ready.pop()
            msg = json.loads(self.ready.popleft())
            if "id" not in msg or "method" not in msg:
                return msg
            response = DECLINE.get(msg["method"])
            if response is None:
                self.send({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported request"}})
            else:
                self.send({"id": msg["id"], "result": response})

    def call(self, method, params):
        self.seq += 1
        self.send({"id": self.seq, "method": method, "params": params})
        while True:
            msg = self.receive()
            if msg.get("id") == self.seq:
                if "error" in msg:
                    err = msg["error"]
                    if (
                        method == "thread/resume"
                        and err.get("code") == -32600
                        and err.get("message") == f"thread {params['threadId']} already has an active writer"
                    ):
                        raise DesktopError("owned", "The original desktop window owns this thread")
                    raise DesktopError("rpc", f"Codex rejected {method}. Inspect the desktop session")
                return msg["result"]
            if method == "turn/start":
                self.pending.append(msg)

    def finish(self, thread_id, turn_id):
        final = legacy = None
        while True:
            msg = self.pending.popleft() if self.pending else self.receive()
            method, params = msg.get("method"), msg.get("params") or {}
            if params.get("threadId") != thread_id:
                continue
            turn = params.get("turn") or {}
            if (params.get("turnId") or turn.get("id")) != turn_id:
                continue
            if method == "model/rerouted":
                raise DesktopError("model", "Selected Codex model was rerouted")
            if method == "item/completed":
                item = params.get("item", {})
                if item.get("type") == "agentMessage":
                    if item.get("phase") == "final_answer":
                        final = item.get("text")
                    elif not item.get("phase"):
                        legacy = item.get("text")
            if method != "turn/completed":
                continue
            if turn.get("status") != "completed" or turn.get("error"):
                raise _turn_failure(turn)
            # A completion may contain the full turn, or only its status.
            for item in turn.get("items") or []:
                if item.get("type") == "agentMessage" and item.get("phase") == "final_answer":
                    final = item.get("text")
            text = final or legacy
            if not isinstance(text, str) or not text.strip():
                raise DesktopError("empty", "Codex completed without a final reply")
            return text


@contextmanager
def _connect(deadline):
    command, env, transport = _launch()
    proc = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, env=env
    )
    try:
        rpc = _RPC(proc, deadline)
        rpc.call(
            "initialize",
            {"clientInfo": {"name": "codex_antigravity_bridge", "version": VERSION}, "capabilities": {}},
        )
        rpc.send({"method": "initialized"})
        yield rpc, transport
    finally:
        # Close this invocation only. Never interrupt a thread on a shared server.
        proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stdout.close()


def _check_thread(thread, root, tid=None):
    if tid is not None and thread["id"] != tid:
        raise DesktopError("id", "Codex returned a different thread")
    if _path(thread["cwd"]) != root:
        raise DesktopError("cwd", "Codex thread belongs to a different project")
    if thread.get("ephemeral") or "archived_sessions" in Path(thread.get("path") or "").parts:
        raise DesktopError("inactive", "Only non-archived persistent threads may be continued")
    if thread["status"]["type"] not in {"notLoaded", "idle"}:
        raise DesktopError("busy", "Codex thread is busy or unavailable")


def _last_turn(rpc, tid):
    rows = rpc.call(
        "thread/turns/list", {"threadId": tid, "itemsView": "notLoaded", "sortDirection": "desc", "limit": 1}
    )["data"]
    if not rows:
        return None
    turn = rows[0]
    if turn.get("status") not in {"completed", "interrupted", "failed"} or (
        turn.get("status") == "interrupted" and turn.get("completedAt") is None
    ):
        raise DesktopError("busy", "Codex thread has a pending turn")
    return turn["id"]


def _identifier(value, *, effort=False):
    pattern = r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}" if effort else r"[a-zA-Z0-9][a-zA-Z0-9_./:+-]{0,191}"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise DesktopError("model", "Invalid Codex model or effort identifier")
    return value


def _catalog(rpc):
    """The app-server model slug is the selector. Do not expose unrelated provider metadata."""
    rows, seen = {}, set()
    params = {"limit": 100}
    while True:
        page = rpc.call("model/list", dict(params))
        for row in page["data"]:
            if row.get("hidden"):
                continue
            slug = _identifier(row.get("model") or row["id"])
            efforts = [_identifier(e["reasoningEffort"], effort=True) for e in row["supportedReasoningEfforts"]]
            default = row.get("defaultReasoningEffort")
            if default is not None:
                _identifier(default, effort=True)
            name = row.get("displayName")
            if not isinstance(name, str) or not name.isprintable() or not 0 < len(name) <= 192:
                name = slug
            info = {"id": slug, "name": name, "efforts": efforts, "defaultEffort": default}
            if rows.setdefault(slug, info) != info:
                raise DesktopError("model", "Conflicting Codex model entries")
        cursor = page.get("nextCursor")
        if cursor is None:
            return rows
        if not isinstance(cursor, str) or not cursor or cursor in seen or len(seen) >= 100:
            raise DesktopError("protocol", "Invalid Codex model pagination")
        seen.add(cursor)
        params["cursor"] = cursor


def models():
    """Query the native picker without opening or resuming a conversation."""
    try:
        with _connect(time.monotonic() + 30) as (rpc, _):
            return {
                "models": list(_catalog(rpc).values()),
                "defaultModel": CODEX_MODEL,
                "defaultEffort": CODEX_EFFORT,
                "source": "codex-app-server",
            }
    except OSError:
        raise DesktopError("transport", "Codex desktop executable or transport is unavailable") from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise DesktopError("protocol", "Unexpected Codex model catalog") from None


def _selection(rpc, existing, model, effort):
    # Keep configured or inherited pairs working even for a private model outside the picker.
    inherited = CODEX_MODEL if existing is None else existing.get("model")
    if model is None and not inherited:
        raise DesktopError("model", "Cannot determine the original Codex model. Specify model explicitly")
    selected = _identifier(inherited if model is None else model)
    if model is None and effort is None:
        previous = CODEX_EFFORT if existing is None else existing.get("reasoningEffort")
        if previous is not None:
            return selected, _identifier(previous, effort=True)
    entry = _catalog(rpc).get(selected)
    if not entry:
        raise DesktopError("model", "Selected Codex model is unavailable. Check codex-app-models")
    if effort is None:
        effort = entry["defaultEffort"]
    if effort is None and not entry["efforts"]:
        return selected, None
    effort = _identifier(effort, effort=True)
    if effort not in (entry["efforts"] or [entry["defaultEffort"]]):
        raise DesktopError("model", "Unsupported effort for this Codex model. Check codex-app-models")
    return selected, effort


def _start(rpc, root, tid, model, effort):
    existing = None
    if tid is not None:
        existing = rpc.call("thread/read", {"threadId": tid, "includeTurns": False})["thread"]
        _check_thread(existing, root, tid)
        before = _last_turn(rpc, tid)
    model, effort = _selection(rpc, existing, model, effort)
    opts = {"model": model}
    if effort is not None:
        opts["config"] = {"model_reasoning_effort": effort}
    if tid is None:
        state = rpc.call("thread/start", dict(opts, cwd=str(root), ephemeral=False))
    else:
        try:
            state = rpc.call("thread/resume", dict(opts, threadId=tid, excludeTurns=True))
        except DesktopError as exc:
            if exc.code != "owned" or not before:
                raise
            # No prompt has been submitted. The UI owns the session even if
            # the latest turn is complete. Its queue inherits its own model.
            _verify_owner(rpc, root, tid, model, effort, before)
            return tid, before, model, effort
        if before != _last_turn(rpc, tid):
            raise DesktopError("busy", "Codex thread changed during resume")
    _check_thread(state["thread"], root, tid)
    if _path(state["cwd"]) != root:
        raise DesktopError("cwd", "Codex working directory differs from the target")
    if state["model"] != model or state.get("reasoningEffort") != effort:
        raise DesktopError("model", "Requested Codex model or effort did not take effect")
    return _uuid(state["thread"]["id"]), None, model, effort


def _verify_owner(rpc, root, tid, model, effort, expected):
    record = rpc.call("thread/read", {"threadId": tid, "includeTurns": False})["thread"]
    _check_thread(record, root, tid)
    if record.get("model") != model or record.get("reasoningEffort") != effort:
        raise DesktopError("model", "The owning window does not have the requested model and effort")
    if _last_turn(rpc, tid) != expected:
        raise DesktopError("busy", "The owning window changed turns")


def _queue_once(rpc, root, tid, prompt):
    remaining = rpc.deadline - time.monotonic()
    if remaining <= 0:
        raise DesktopError("timeout", "Queue deadline reached")
    try:
        result = subprocess.run(
            [CODEX_BIN, "queue", "--thread", tid, "--message", prompt],
            cwd=root,
            env=_launch()[1],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=min(remaining, 15),
        )
    except subprocess.TimeoutExpired:
        raise DesktopError("timeout", "Queue acknowledgement missing. Do not resend") from None
    if result.returncode:
        raise DesktopError("queue", "Check delivery in the original window before retrying")


def _queued_reply(rpc, tid, previous, prompt):
    opts = {"threadId": tid, "sortDirection": "desc", "limit": 2}
    terminal_since = None
    while time.monotonic() < rpc.deadline:
        rows = rpc.call("thread/turns/list", dict(opts, itemsView="notLoaded"))["data"]
        if rows and rows[0]["id"] != previous:
            if len(rows) != 2 or rows[1]["id"] != previous:
                raise DesktopError("busy", "Multiple new turns; check the owning window")
            if rows[0]["status"] in {"failed", "interrupted"}:
                # An independent reader can briefly see an in-flight turn
                # owned by the UI as interrupted before its final event lands.
                # Wait for confirmation on this same turn. Never send again.
                if terminal_since is None:
                    terminal_since = time.monotonic()
                if rows[0].get("completedAt") is not None and time.monotonic() - terminal_since >= 4:
                    raise _turn_failure(rows[0])
            else:
                terminal_since = None
            if rows[0]["status"] == "completed":
                tid2 = _uuid(rows[0]["id"])
                turns = rpc.call("thread/turns/list", dict(opts, limit=1, itemsView="full"))["data"]
                if len(turns) != 1:
                    raise DesktopError("busy", "Queued turn no longer available for verification")
                full = turns[0]
                if full["id"] != tid2 or full["status"] != "completed" or full.get("error"):
                    raise DesktopError("busy", "Queue turn changed during verification")
                items = full["items"]
                users = [item for item in items if item.get("type") == "userMessage"]
                inputs = users[0]["content"] if len(users) == 1 else []
                if [(x.get("type"), x.get("text")) for x in inputs] != [("text", prompt)]:
                    raise DesktopError("busy", "Queue input mismatch. Check the original window")
                answers = [
                    i.get("text")
                    for i in items
                    if i.get("type") == "agentMessage" and i.get("phase") == "final_answer"
                ]
                if not answers or not (answers[-1] or "").strip():
                    raise DesktopError("empty", "No final reply in queued turn")
                return tid2, answers[-1]
        time.sleep(1)
    raise DesktopError("timeout", "Queued message may still be pending. Do not resend")


def run(prompt, cwd, thread_id=None, *, timeout=480, model=None, effort=None):
    """Start or resume one persistent desktop-backed turn. No fallback or automatic retry."""
    tid = turn_id = None
    submitted = False
    try:
        root = _path(cwd)
        tid = _uuid(thread_id) if thread_id is not None else None
        if not isinstance(prompt, str) or not prompt.strip():
            raise DesktopError("prompt", "Empty Codex prompt")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise DesktopError("timeout", "Expected a finite positive timeout")
        with _lock(tid), ExitStack() as locks, _connect(time.monotonic() + timeout) as (rpc, transport):
            # A new thread only gets its ID after thread/start.
            tid, queue_after, model, effort = _start(rpc, root, tid, model, effort)
            if thread_id is None:
                locks.enter_context(_lock(tid))
            submitted = True  # From this boundary delivery is uncertain on transport failure.
            if queue_after:
                transport = "desktop-owner-queue"
                _queue_once(rpc, root, tid, prompt)
                turn_id, content = _queued_reply(rpc, tid, queue_after, prompt)
                _verify_owner(rpc, root, tid, model, effort, turn_id)
            else:
                result = rpc.call(
                    "turn/start",
                    {
                        "threadId": tid,
                        "model": model,
                        "effort": effort,
                        "input": [{"type": "text", "text": prompt}],
                    },
                )
                turn_id = _uuid(result["turn"]["id"])
                content = rpc.finish(tid, turn_id)
            return dict(
                threadId=tid,
                content=content,
                model=model,
                effort=effort,
                cwd=str(root),
                transport=transport,
                turnId=turn_id,
            )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, DesktopError) as exc:
        if isinstance(exc, DesktopError):
            error = exc
        elif isinstance(exc, OSError):
            error = DesktopError("transport", "Codex desktop executable or transport is unavailable")
        else:
            error = DesktopError("protocol", "Unexpected Codex desktop response")
        error.thread_id, error.turn_id, error.submitted = tid, turn_id, submitted
        raise error from None
