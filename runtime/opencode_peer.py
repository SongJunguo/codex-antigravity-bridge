"""Optional OpenCode v2 peer. Never expose provider configuration or raw CLI output."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_desktop import _lock

SESSION = re.compile(r"ses_[A-Za-z0-9]{26}")
ZOTERO_READ = (
    "search_items", "advanced_search", "search_by_citation_key", "get_item_metadata",
    "get_item_fulltext", "get_item_children", "get_collections", "get_collection_items",
    "search_collections", "get_tags", "get_pdf_outline", "read_pdf_pages", "get_page_layout",
)


class PeerError(ValueError):
    """Only fixed, non-sensitive error messages may cross the MCP boundary."""


def check(ok, message):
    if not ok:
        raise PeerError(message)


def session_id(value):
    check(isinstance(value, str), "Expected an OpenCode session ID")
    tid = value.removeprefix("opencode://session/")
    check(SESSION.fullmatch(tid), "Use an exact ses_ ID or opencode://session/<id>")
    return tid


def definitions():
    cwd = {"cwd": {"type": "string", "description": "Exact absolute local project directory."}}
    prompt = {
        **cwd,
        "prompt": {"type": "string", "description": "One authorized question. Never include secrets."},
        "model": {"type": "string", "description": "provider/model as listed by opencode-models."},
        "effort": {"type": "string", "description": "Exact model variant, e.g. max if supported."},
        "requestId": {"type": "string", "description": "Unique delivery key. Never retry an uncertain request."},
        "timeout": {"type": "integer", "minimum": 15, "maximum": 1750, "default": 900},
    }
    target = {"type": "string", "description": "Exact ses_ ID or opencode://session/<id>."}
    def spec(name, desc, props, required):
        return {"name": name, "description": desc, "inputSchema": {
            "type": "object", "properties": props, "required": required, "additionalProperties": False}}

    return [
        spec("opencode-list", "List local top-level sessions for this exact directory only. "
             "Keep IDs private. Include titles only when asked.",
             {**cwd, "includeTitles": {"type": "boolean", "default": False}}, ["cwd"]),
        spec("opencode-models", "List enabled OpenCode model IDs and supported reasoning variants.",
             cwd, ["cwd"]),
        spec("opencode", "Start a read-only OpenCode Plan review in this project. Use only on request. "
             "The reviewer can read project files, skills and optional local Zotero tools.",
             prompt, ["cwd", "prompt", "model"]),
        spec("opencode-reply", "Continue only the requested idle OpenCode session on explicit request. "
             "Uses Plan, inherits the model unless specified. Changes the session agent/model selection. "
             "Return the verified final reply. Do not auto-retry.",
             {**prompt, "threadId": target}, ["cwd", "prompt", "threadId"]),
    ]


def read_policy():
    rules = []
    def add(action, resource="*", effect="allow"):
        rules.append({"action": action, "resource": resource, "effect": effect})
    add("*", effect="deny")
    for action in ("read", "glob", "grep", "skill"):
        add(action)
    for name in ZOTERO_READ:
        add("zotero-next_zotero_" + name)
    for base in (Path.home() / ".agents/skills", Path.home() / ".config/opencode/skills"):
        if base.is_dir():
            add("external_directory", str(base) + "/*")
            for child in sorted(base.iterdir()):
                if child.is_symlink() and (child/"SKILL.md").is_file():
                    path = child.resolve()
                    if path.name == child.name and not any(c in str(path) for c in "*?[]"):
                        add("external_directory", str(path) + "/*")
    for pattern in ("*.env", "*.env.*", "*.key", "*.pem", "auth.json", "**/auth.json", "**/.ssh/*"):
        add("read", pattern, "deny")
    return {"agents": {"plan": {"permissions": rules}}}


def available(row):
    stamp = row.get("time", {})
    return (not row.get("parentID") and not stamp.get("archived")
            and (stamp.get("idle") or 0) >= (stamp.get("busy") or 0))


class Client:
    def __init__(self, root, timeout):
        self.root = root
        self.deadline = time.monotonic() + timeout
        self.exe = os.environ.get("CAB_OPENCODE_BIN") or shutil.which("opencode") or str(Path.home()/".opencode/bin/opencode")
        check(os.path.isabs(self.exe), "Expected an absolute OpenCode executable")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "ANTIGRAVITY_", "OPENCODE_CONFIG"))}
        self.env["CAB_CHILD"] = "1"
        self.env["ARIS_DEBATE_CHILD"] = "1"

    def invoke(self, *args, prompt=None):
        remaining = self.deadline - time.monotonic()
        check(remaining > 0, "OpenCode deadline expired")
        env = self.env.copy()
        if prompt is not None:
            policy = read_policy()
            local_skills = self.root / "docs/skills"
            if local_skills.is_dir() and local_skills.resolve().is_relative_to(self.root):
                policy["skills"] = [str(local_skills)]
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps(policy)
        proc = subprocess.run(
            [self.exe, *args], cwd=self.root, env=env, input=(prompt or "").encode(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=remaining,
        )
        check(proc.returncode == 0, "OpenCode command failed. Check the local CLI, provider and session.")
        return proc.stdout

    def api(self, route, **query):
        path = "/api/" + route
        if query:
            path += "?" + urlencode(query)
        data = json.loads(self.invoke("api", "GET", path))
        check(isinstance(data, dict) and "data" in data, "OpenCode v2 metadata unavailable")
        return data["data"]

    def models(self):
        return [{"model": row["providerID"] + "/" + row["id"],
                 "variants": [v["id"] for v in row.get("variants", [])]}
                for row in self.api("model") if row.get("enabled")]

    def sessions(self, titles):
        rows = self.api("session", directory=str(self.root), archived="false", parentID="null",
                        order="desc", limit=100)
        active = self.api("session/active")
        items = []
        for row in rows:
            if (row.get("location", {}).get("directory") != str(self.root)
                    or row.get("parentID") or row["time"].get("archived")):
                continue
            item = {"threadId": session_id(row["id"]), "updated": row["time"]["updated"],
                    "busy": row["id"] in active or not available(row)}
            if titles:
                item["title"] = row.get("title", "")[:120]
            items.append(item)
        return items

    def idle(self, tid):
        row = self.api("session/" + tid)
        check(row["id"] == tid and row["location"]["directory"] == str(self.root),
              "OpenCode session does not match this directory")
        check(not any(rule.get("effect") == "allow" for rule in row.get("permissions", [])),
              "OpenCode session has overriding permissions")
        check(available(row) and tid not in self.api("session/active") and not self.api("session/" + tid + "/inbox"),
              "OpenCode session busy, queued, archived or a child session")
        return row

    def users(self, tid):
        return self.api("session/" + tid + "/message", type="user", order="desc", limit=2)

    def verify(self, tid, mid, previous, prompt, model, effort):
        row = self.idle(tid)
        users = self.users(tid)
        check(users and users[0]["text"] == prompt and [u["id"] for u in users[1:]] == previous,
              "Overlapping or unexpected OpenCode turns")
        last = self.api("session/" + tid + "/message", order="desc", limit=2)
        check(len(last) == 2 and last[0]["type"] == "idle" and last[0]["outcome"] == "succeeded",
              "OpenCode did not finish successfully")
        msg = last[1]
        check(msg["id"] == mid and msg["type"] == "assistant" and msg["agent"] == "plan"
              and msg["finish"] == "stop" and not msg.get("error") and msg["time"].get("completed"),
              "OpenCode final message mismatch")
        actual = msg["model"]
        check(actual["providerID"] + "/" + actual["id"] == model
              and (not effort or actual.get("variant") == effort) and row["model"] == actual,
              "OpenCode model or reasoning variant mismatch")
        text = "\n".join(p["text"] for p in msg["content"] if p["type"] == "text").strip()
        check(text, "No final OpenCode reply")
        return dict(threadId=tid, turnId=mid, content=text, model=model, effort=actual.get("variant") or "",
                    cwd=str(self.root), transport="opencode-stdio")


def inspect_project(tool, args, validate_root):
    check(isinstance(args, dict) and isinstance(args.get("cwd"), str), "Missing OpenCode project")
    titles = args.get("includeTitles", False)
    allowed = {"cwd", "includeTitles"} if tool == "opencode-list" else {"cwd"}
    check(set(args) <= allowed and type(titles) is bool, "Invalid discovery parameters")
    root = Path(args["cwd"])
    check(root.is_absolute(), "Use an absolute project path")
    root = root.resolve(strict=True)
    validate_root(root)
    client = Client(root, 45)
    try:
        return client.sessions(titles) if tool == "opencode-list" else client.models()
    except PeerError:
        raise
    except Exception:
        raise PeerError("OpenCode metadata unavailable") from None


def run(prompt, cwd, thread_id=None, *, timeout, model=None, effort=None):
    tid = thread_id
    submitted = False
    try:
        with _lock(tid):
            client = Client(cwd, timeout)
            cli = ["--standalone", "run", "--format", "json", "--agent", "plan"]
            previous = []
            if tid:
                row = client.idle(tid)
                check(not client.api("session/" + tid + "/permission"), "Session has custom permissions")
                previous = [x["id"] for x in client.users(tid)[:1]]
                cli.extend(["--session", tid])
                if model is None:
                    selected = row["model"]
                    model = selected["providerID"] + "/" + selected["id"]
                    if effort is None:
                        effort = selected.get("variant")
            check(isinstance(model, str) and model and not model.startswith("-") and "#" not in model,
                  "Choose a provider/model and a separate effort")
            allowed = {entry["model"]: entry["variants"] for entry in client.models()}
            check(model in allowed and (effort is None or (isinstance(effort, str) and effort in allowed[model])),
                  "Unknown model or variant. Check opencode-models")
            cli.extend(["--model", model + ("#" + effort if effort else "")])
            if tid:
                check(client.idle(tid)["time"] == row["time"], "OpenCode session changed before delivery")
            submitted = True
            raw = client.invoke(*cli, prompt=prompt.strip())
            mid = None
            for line in raw.splitlines():
                event = json.loads(line)
                check(event["type"] != "error", "OpenCode reported a model error")
                current = session_id(event["sessionID"])
                tid = tid or current
                check(tid == current, "OpenCode returned a different session")
                if event["type"] == "step_finish" and event["part"]["reason"] == "stop":
                    mid = event["part"]["messageID"]
            check(mid and tid, "No completed OpenCode turn")
            return client.verify(tid, mid, previous, prompt.strip(), model, effort)
    except Exception as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            # A new session may have started before the provider stopped responding.
            # Recover only its ID from the first event. Never include raw stdout.
            if submitted and not tid and exc.stdout:
                try:
                    tid = session_id(json.loads(exc.stdout.splitlines()[0])["sessionID"])
                except (ValueError, IndexError, TypeError, KeyError):
                    pass
            err = PeerError("OpenCode timed out")
        else:
            err = exc if isinstance(exc, PeerError) else PeerError("OpenCode transport or receipt unavailable")
        err.thread_id, err.submitted = tid, submitted
        raise err from None


def desktop_request(peer, runtime):
    """Opt-in reverse direction for one standalone Plan invocation only."""
    check(peer in ("codex", "antigravity"), "Expected codex or antigravity")
    check(runtime.is_absolute() and runtime.is_file(), "Install the desktop bridge first")
    profile = read_policy()
    server = "cab-" + peer
    profile["mcp"] = {"servers": {server: {
        "type": "local", "command": [sys.executable, "-IB", str(runtime), peer],
        "timeout": {"execution": 1860000}, "codemode": False,
    }}}
    for suffix in ("-app", "-app-reply", "-app-models"):
        profile["agents"]["plan"]["permissions"].append(
            {"action": server + "_" + peer + suffix, "resource": "*", "effect": "allow"})
    return profile


def main():
    parser = argparse.ArgumentParser(description="Let OpenCode ask one desktop peer from the current directory.")
    parser.add_argument("peer", choices=("codex", "antigravity"))
    parser.add_argument("--model", required=True, help="OpenCode provider/model or provider/model#variant")
    parser.add_argument("--session", help="Optional existing OpenCode sender ID or local link")
    parser.add_argument("--format", choices=("default", "json"), default="default")
    args = parser.parse_args()
    if any(os.environ.get(k) == "1" for k in ("CAB_CHILD", "ARIS_DEBATE_CHILD")):
        parser.error("Nested peer requests are disabled")
    check(not os.environ.get("OPENCODE_CONFIG_CONTENT"), "Existing inline OpenCode configuration; refusing to replace it")
    runtime = Path(os.environ.get("CAB_DESKTOP_BRIDGE", str(
        Path.home()/".local/share/codex-antigravity-bridge/runtime/bridge.py")))
    config = desktop_request(args.peer, runtime)
    client = Client(Path.cwd(), 45)
    cmd = [client.exe, "--standalone", "run", "--agent", "plan", "--format", args.format, "--model", args.model]
    if sys.stdin.isatty():
        parser.error("Pass the question on stdin")
    message = sys.stdin.buffer.read(96001)
    check(0 < len(message.strip()) and len(message) <= 96000, "Provide one prompt up to 96,000 bytes")
    from bridge import validate_root
    validate_root(client.root)
    if args.session:
        tid = session_id(args.session)
        client.idle(tid)
        check(not client.api("session/" + tid + "/permission"), "Session has pending permissions")
        cmd.extend(["--session", tid])
    env = {**os.environ, "OPENCODE_CONFIG_CONTENT": json.dumps(config)}
    return subprocess.run(cmd, input=message, env=env).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, PeerError) else "Could not run the local OpenCode client")
