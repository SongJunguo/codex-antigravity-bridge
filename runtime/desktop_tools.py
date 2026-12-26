"""MCP desktop-only calls. A request key is consumed once, including on timeout."""

import json
import os
import re
import sys
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import agy_desktop  # noqa: E402
import codex_desktop  # noqa: E402

TARGETS = {"codex": "Codex desktop", "antigravity": "Antigravity desktop"}


def definitions(which):
    if which == "opencode":
        import opencode_peer
        return opencode_peer.definitions()
    catalog = which + "-app-models"
    model_hint = f"Model ID from {catalog}."
    if which == "antigravity":
        model_hint += " Prefer a full model ID including its tier, or use a family ID with effort."
    common = {
        "model": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_./:+-]{0,191}$",
                  "description": model_hint},
        "effort": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$",
                   "description": f"Optional reasoning level supported by the selected model. See {catalog}."},
        "cwd": {"type": "string", "description": "Exact absolute local project root shared with the target."},
        "prompt": {"type": "string", "description": "Full user-authorized message. Include task scope."},
        "requestId": {
            "type": "string",
            "description": "Optional unique operation key, prevents duplicate delivery.",
        },
        "timeout": {"type": "integer", "minimum": 15, "maximum": 1750, "default": 900},
    }
    result = []
    for reply in (False, True):
        fields = dict(common)
        needed = ["cwd", "prompt"]
        if reply:
            fields["threadId"] = {
                "type": "string",
                "description": "Exact existing App UUID or native conversation link.",
            }
            needed.append("threadId")
        action = "Continue a specified idle" if reply else "Create a new"
        selection = "Omit model and effort to inherit the thread selection." if reply else (
            "Omit model and effort for the bridge default."
        )
        result.append(
            {
                "name": which + ("-app-reply" if reply else "-app"),
                "description": f"{action} {TARGETS[which]} project conversation and wait for its reply. "
                f"{selection} Use {catalog} to check available options. "
                "Use only at the user's explicit request. Normal App access, potentially writable. "
                "Do not relay automatically or retry on uncertainty. Keep IDs private.",
                "inputSchema": {
                    "type": "object",
                    "properties": fields,
                    "required": needed,
                    "additionalProperties": False,
                },
            }
        )
    result.append({
        "name": catalog,
        "description": f"List {TARGETS[which]} model IDs, supported efforts and bridge defaults. "
                       "Read only. Does not create or message a conversation.",
        "inputSchema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    })
    return result


def thread_id(which, value):
    if which == "opencode":
        import opencode_peer
        return opencode_peer.session_id(value)
    if not isinstance(value, str):
        raise ValueError("Expected a conversation ID")
    if "://" in value:
        url = urlsplit(value)
        if which == "codex" and url.scheme == "codex" and url.netloc == "threads":
            value = url.path.strip("/")
        elif which == "antigravity" and url.scheme == "https" and url.netloc == "antigravity.google.com":
            matches = re.findall(
                r"(?:^|[/=])c/([0-9a-f-]{36})(?=[?&#/]|$)", unquote(url.path + "?" + url.query)
            )
            if len(matches) != 1:
                raise ValueError("Missing or ambiguous conversation ID")
            value = matches[0]
        else:
            raise ValueError("Link does not match the selected desktop")
    if str(uuid.UUID(value)) != value:
        raise ValueError("Expected a canonical conversation ID")
    return value


def call(which, tool, args, state, validate_root):
    if not isinstance(args, dict):
        raise ValueError("Expected arguments")
    spec = next((v["inputSchema"] for v in definitions(which) if v["name"] == tool), None)
    if not spec or set(args) - set(spec["properties"]) or set(spec["required"]) - set(args):
        raise ValueError("Check the desktop tool parameters")
    target = {"codex": codex_desktop, "antigravity": agy_desktop}.get(which)
    if tool == which + "-app-models":
        try:
            return target.models()
        except (agy_desktop.AppError, codex_desktop.DesktopError):
            raise
        except Exception:
            raise ValueError("Desktop model list unavailable") from None
    selection = {}
    for key in ("model", "effort"):
        if target and key in args:
            if not isinstance(args[key], str) or not re.fullmatch(spec["properties"][key]["pattern"], args[key]):
                raise ValueError("Invalid desktop " + key)
            selection[key] = args[key]
    prompt, cwd = args["prompt"], args["cwd"]
    if not isinstance(prompt, str) or not prompt.strip() or "\x00" in prompt or len(prompt.encode()) > 96000:
        raise ValueError("Expected a nonempty prompt up to 96000 UTF-8 bytes")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        raise ValueError("Missing absolute project root")
    root = Path(cwd).resolve(strict=True)
    validate_root(root)
    tid = thread_id(which, args["threadId"]) if "threadId" in args else None
    timeout = args.get("timeout", 900)
    if type(timeout) is not int or not 15 <= timeout <= 1750:
        raise ValueError("Invalid timeout")
    key = args.get("requestId", str(uuid.uuid4()))
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
        raise ValueError("Invalid requestId")
    directory = state / "receipts"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    receipt = directory / (which + "-" + key + ".json")
    event = {"requestId": key, "target": which, "threadId": tid, "status": "pending"}
    try:
        with receipt.open("x", encoding="utf-8") as out:
            json.dump(event, out)
    except FileExistsError:
        raise ValueError(
            "Duplicate operation key: inspect the App and prior receipt; no message sent"
        ) from None

    def finish():
        tmp = receipt.with_suffix(".tmp")
        with tmp.open("x", encoding="utf-8") as out:
            json.dump(event, out)
        os.replace(tmp, receipt)

    try:
        if which == "opencode":
            import opencode_peer
            data = opencode_peer.run(prompt, root, tid, timeout=timeout,
                                     model=args.get("model"), effort=args.get("effort"))
        else:
            data = target.run(prompt, root, tid, timeout=timeout, **selection)
        if (tid and data["threadId"] != tid) or data["cwd"] != str(root):
            raise ValueError("Desktop reply mismatch")
        data.update(requestId=key, scope="opencode-plan" if which == "opencode" else "desktop-project")
        fields = ("target", "threadId", "turnId", "requestId", "model", "effort", "transport",
                  "scope", "projectMatched", "workspaceVerified")
        event.update({k: data[k] for k in fields if k in data}, status="completed")
        finish()
        return data
    except Exception as exc:
        event.update(
            status="uncertain" if getattr(exc, "submitted", True) else "not_sent",
            threadId=getattr(exc, "thread_id", tid),
            turnId=getattr(exc, "turn_id", None),
        )
        finish()
        exc.receipt = event
        raise


def handle(which, tool, args, rid, state, validate_root):
    try:
        if which == "opencode" and tool in {"opencode-list", "opencode-models"}:
            import opencode_peer
            rows = opencode_peer.inspect_project(tool, args, validate_root)
            return {"jsonrpc": "2.0", "id": rid, "result": {"isError": False,
                    "structuredContent": {"items": rows},
                    "content": [{"type": "text", "text": json.dumps(rows, ensure_ascii=False)}]}}
        result = call(which, tool, args, state, validate_root)
        if tool == which + "-app-models":
            text = json.dumps(result, ensure_ascii=False)
        else:
            model = " · ".join(filter(None, (result["model"], result["effort"])))
            label = "OpenCode Plan" if which == "opencode" else "Desktop project"
            text = f"threadId: {result['threadId']}\n{label} · {model}\n\n{result['content']}"
        payload = {"isError": False, "structuredContent": result, "content": [{"type": "text", "text": text}]}
    except Exception as exc:
        msg = "Bridge request failed. Check the App before retrying."
        if isinstance(exc, (agy_desktop.AppError, codex_desktop.DesktopError, ValueError)) and not isinstance(
            exc, UnicodeError
        ):
            msg = str(exc)[:220]
        payload = {"isError": True, "content": [{"type": "text", "text": msg}]}
        if hasattr(exc, "receipt"):
            payload["structuredContent"] = {**exc.receipt, "error": msg}
            if exc.receipt["status"] == "uncertain":
                payload["content"][0]["text"] += (
                    " Delivery uncertain. Check the original App thread; do not auto-resend."
                )
    return {"jsonrpc": "2.0", "id": rid, "result": payload}
