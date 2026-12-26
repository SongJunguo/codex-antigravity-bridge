"""Antigravity desktop adapter. Only the App's own sidecar calls ConversationService."""

import http.client
import json
import os
import socket
import sqlite3
import stat
import subprocess
import time
import uuid
from contextlib import closing
from pathlib import Path

import agy_models
from agy_models import AppError
import agy_projects
from settings import AGENTAPI, AGY_MODEL, SOCKET as SOCK

HOME = Path.home()
APP = HOME / ".gemini/antigravity"
LIMIT = 1024 * 1024


def canonical(value):
    try:
        if isinstance(value, str) and str(uuid.UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise AppError("Expected an exact desktop conversation UUID")


def rpc(method, payload):
    picker = method == "GetCascadeModelConfigData"
    if not picker and method not in ("GetConversation", "CreateConversation"):
        raise AppError("Unsupported App operation")
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    host, _, port = addr.rpartition(":")
    if host not in {"localhost", "127.0.0.1", "[::1]"} or not port.isdecimal() or not token:
        raise AppError("Desktop sidecar is missing its local service connection")
    service = "/exa.language_server_pb.LanguageServerService/" if picker else "/product.v1.ConversationService/"
    header = "x-codeium-csrf-token" if picker else "x-antigravity-csrf-token"
    conn = http.client.HTTPConnection(host.strip("[]"), int(port), timeout=12)
    try:
        conn.request(
            "POST",
            service + method,
            body=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                header: token,
            },
        )
        response = conn.getresponse()
        if response.status != 200:
            raise AppError(f"Antigravity {method} returned HTTP {response.status}")
        return json.loads(response.read(8 * LIMIT if picker else LIMIT))
    finally:
        conn.close()


def describe(conversation, project, expected=None):
    tid = canonical(conversation.get("id"))
    meta = conversation.get("metadata", {})
    if (expected and tid != expected) or meta.get("projectId") != project:
        raise AppError("Antigravity conversation belongs to a different project or thread")
    if conversation.get("annotations", {}).get("archived"):
        raise AppError("Conversation is archived")
    state = conversation.get("state", {})
    return {
        "threadId": tid,
        "state": state.get("runState", ""),
        "updated": state.get("updateTime", ""),
        "projectMatched": True,
    }


def _catalog():
    try:
        return agy_models.catalog(rpc("GetCascadeModelConfigData", {}), AGY_MODEL)
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError):
        raise AppError("Cannot read the Antigravity desktop model picker") from None


def models():
    result = request({"op": "models"})
    if result.get("source") != "antigravity-app" or not result.get("models"):
        raise AppError("Refresh the Antigravity desktop bridge to list models")
    if result.get("defaultModel") != AGY_MODEL:
        raise AppError("Desktop default changed. Restart the Antigravity sidecar and MCP")
    return result


def dispatch(request):
    if Path(os.environ.get("ANTIGRAVITY_EXECUTABLE_DATA_DIR", "")).resolve().parent.parent.parent != APP:
        raise AppError("Requires the desktop App sidecar")
    if request == {"op": "models"}:
        return _catalog()
    root = Path(request["cwd"])
    if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
        raise AppError("Use the absolute registered workspace")
    try:
        binding = agy_projects.resolve(HOME, root)
    except agy_projects.ProjectError as exc:
        raise AppError(str(exc)) from None
    if not binding:
        raise AppError("Register this folder in the Antigravity App first")
    project = binding["id"]
    op = request["op"]
    if op in ("create", "send"):
        model, _ = agy_models.select(_catalog(), request.get("model", AGY_MODEL))
    if op == "create":
        title = request.get("title") or "Codex Antigravity Bridge"
        if not isinstance(title, str) or not title.isprintable() or len(title) > 100:
            raise AppError("Invalid conversation title")
        data = rpc("CreateConversation", {"projectId": project, "title": title, "model": model})
        return describe(data["conversation"], project)
    if op not in {"get", "send"}:
        raise AppError("Unknown desktop operation")
    tid = canonical(request["threadId"])
    data = rpc("GetConversation", {"conversationId": tid})
    info = describe(data.get("conversation", data), project, tid)
    if op == "get":
        return info
    if info["state"] != "RUN_STATE_IDLE" or info["updated"] != request["updated"]:
        raise AppError("Conversation busy or changed; not sent")
    message = request["prompt"]
    if (
        not isinstance(message, str)
        or not message.strip()
        or len(message.encode()) > 96000
        or "\x00" in message
    ):
        raise AppError("Invalid message or length")
    p = subprocess.run(
        [AGENTAPI, "send-message", "--as-user", "--model=" + model, tid, message],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=22,
        stdin=subprocess.DEVNULL,
    )
    if p.returncode:
        raise AppError(f"Antigravity agentapi exited {p.returncode}; check the App, do not auto-resend")
    return dict(info, enqueued=True)


def request(payload):
    try:
        st = SOCK.lstat()
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise AppError("Invalid sidecar socket")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(49)
            s.connect(str(SOCK))
            s.sendall(json.dumps(payload, ensure_ascii=False).encode() + b"\n")
            with s.makefile("rb") as stream:
                line = stream.readline(LIMIT + 1)
                if not line or len(line) > LIMIT:
                    raise AppError("Missing sidecar receipt")
                result = json.loads(line)
    except (OSError, ValueError) as exc:
        raise AppError("Check Codex Antigravity Bridge in Antigravity App Automations") from exc
    if "error" in result:
        raise AppError(result["error"])
    return result


# Read only the final visible answer and the model tag for this submitted turn.
# The desktop metadata API supplies state but not response text. Field paths
# below are for the observed App storage layout; unknown formats fail closed.
def _int(buf, pos):
    value = 0
    for shift in range(0, 70, 7):
        if pos >= len(buf):
            break
        byte = buf[pos]
        value |= (byte & 127) << shift
        pos += 1
        if byte < 128:
            return value, pos
    raise AppError("Unrecognized Antigravity receipt")


def _field(buf, *path):
    for field in path:
        pos = 0
        while pos < len(buf):
            flag, pos = _int(buf, pos)
            wire = flag & 7
            if wire == 0:
                _, pos = _int(buf, pos)
            elif wire in (1, 5):
                pos += 8 if wire == 1 else 4
            elif wire == 2:
                size, pos = _int(buf, pos)
                if pos + size > len(buf):
                    raise AppError("Incomplete Antigravity receipt")
                if flag >> 3 == field:
                    buf = buf[pos : pos + size]
                    break
                pos += size
            else:
                raise AppError("Unsupported Antigravity receipt format")
        else:
            return b""
    return buf


def _db_path(tid):
    return APP / "conversations" / (canonical(tid) + ".db")


def _check_workspace(tid, cwd):
    """A registered project can also contain alternate worktrees."""
    db = APP / "conversation_summaries.db"
    if not db.is_file() or db.is_symlink():
        raise AppError("Cannot verify the desktop workspace")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        row = con.execute(
            "SELECT workspace_uris FROM conversation_summaries WHERE conversation_id=?", (canonical(tid),)
        ).fetchone()
    folders = json.loads(row[0]) if row and row[0] else []
    if not isinstance(folders, list) or not any(
        agy_projects.local_folder({"folderUri": uri}) == Path(cwd) for uri in folders
    ):
        raise AppError("Antigravity thread workspace could not be matched to cwd")


def _previous_model(tid, gen):
    """Only read the most recent generation tag of this verified local thread."""
    db = _db_path(tid)
    if gen >= 0 and db.is_file() and not db.is_symlink():
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
            row = con.execute("SELECT data FROM gen_metadata WHERE idx=?", (gen,)).fetchone()
            if row:
                model = _field(row[0], 3, 28).decode("utf-8")
                if agy_models.ID.fullmatch(model):
                    return model
    raise AppError("No verified prior model for this conversation. Specify a model explicitly")


def _snapshot(tid, after=None, prompt=None, model=AGY_MODEL):
    db = _db_path(tid)
    if db.is_symlink():
        raise AppError("Unexpected conversation file")
    if not db.is_file():
        return (-1, -1) if after is None else None
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        con.execute("BEGIN")
        last = con.execute("SELECT coalesce(max(idx),-1) FROM steps").fetchone()[0]
        gen = con.execute("SELECT coalesce(max(idx),-1) FROM gen_metadata").fetchone()[0]
        if after is None:
            return last, gen
        if last <= after[0] or gen <= after[1]:
            return None
        users = con.execute(
            "SELECT idx,step_payload FROM steps WHERE idx>? AND step_type=14 ORDER BY idx LIMIT 2", (after[0],)
        ).fetchall()
        if not users:
            return None
        if len(users) != 1 or _field(users[0][1], 19, 2) != prompt.encode():
            raise AppError("Different or overlapping user turns; check the App. Do not resend")
        # A successful intermediate answer followed by a tool or an interruption
        # must not masquerade as a completed turn.
        response = con.execute(
            "SELECT step_payload FROM steps WHERE idx=? AND idx>? AND step_type=15 AND status=3 "
            "AND coalesce(length(error_details),0)=0",
            (last, users[0][0]),
        ).fetchone()
        if not response:
            return None
        content = _field(response[0], 20, 8)
        if not content.strip():
            return None
        actual = con.execute("SELECT data FROM gen_metadata WHERE idx=?", (gen,)).fetchone()[0]
        if _field(actual, 3, 28) != model.encode():
            raise AppError("Requested model was not confirmed in the desktop receipt. Do not resend")
        return str(users[0][0]), content.decode("utf-8")


def run(prompt, cwd, thread_id=None, *, timeout=480, title=None, model=None, effort=None):
    from codex_desktop import _lock

    root = str(cwd)
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 96000:
        raise AppError("Expected a nonempty desktop prompt up to 96,000 UTF-8 bytes")
    tid = canonical(thread_id) if thread_id else None
    deadline = time.monotonic() + timeout
    submitted = False
    try:
        if tid is None:
            model, effort = agy_models.select(models(), model, effort)
            created = request(dict(op="create", cwd=root, title=title, model=model))
            tid = canonical(created["threadId"])
        with _lock(tid):
            get = dict(op="get", cwd=root, threadId=tid)
            initial = request(get)
            if initial["state"] != "RUN_STATE_IDLE":
                raise AppError("Antigravity conversation busy; not sent")
            if thread_id is not None:
                _check_workspace(tid, root)
            before = _snapshot(tid)
            if thread_id is not None:
                previous = _previous_model(tid, before[1]) if model is None else None
                model, effort = agy_models.select(models(), model, effort, previous)
            submitted = True
            response = request(dict(get, op="send", model=model, prompt=prompt, updated=initial["updated"]))
            if not response.get("enqueued"):
                raise AppError("Delivery uncertain; check the App before retrying")
            stable = None
            while time.monotonic() < deadline:
                time.sleep(1)
                current = request(get)
                if current["state"] != "RUN_STATE_IDLE" or current["updated"] == initial["updated"]:
                    stable = None
                    continue
                try:
                    result = _snapshot(tid, before, prompt, model)
                except sqlite3.OperationalError:
                    result = None
                if result is None:
                    if stable is None:
                        stable = time.monotonic()
                    if time.monotonic() - stable > 12:
                        raise AppError("No verified final text; inspect the Antigravity App before resending")
                    continue
                turn, content = result
                _check_workspace(tid, root)
                return dict(
                    threadId=tid,
                    turnId=turn,
                    content=content,
                    model=model,
                    effort=effort,
                    cwd=root,
                    transport="antigravity-app-sidecar",
                    projectMatched=True,
                    workspaceVerified=True,
                )
        raise AppError("Antigravity reply timeout. Check the original conversation; do not resend")
    except Exception as exc:
        error = exc if isinstance(exc, AppError) else AppError("Antigravity desktop receipt unavailable")
        error.thread_id = tid
        error.submitted = submitted
        raise error from None
