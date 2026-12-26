#!/usr/bin/env python3
"""Install the two local MCP entries and the Antigravity App sidecar."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

NAME = "codex-antigravity-bridge"
HOME = Path.home()
SOURCE = Path(__file__).resolve().parent / "runtime"
PREFIX = HOME / ".local/share" / NAME
RUNTIME = PREFIX / "runtime"
GEMINI = HOME / ".gemini/config"
SIDECAR = GEMINI / "sidecars" / NAME / "sidecar.json"
CODEX = HOME / ".codex/config.toml"
PYTHON = sys.executable
MODULES = ("agy_models", "settings", "agy_projects", "agy_desktop", "codex_desktop", "desktop_tools", "host", "bridge")
# Complete installed module sets, not a mix of files from different versions.
# Reproduce in a pristine installation with (export LC_ALL=C; sha256sum *.py | sha256sum).
PREVIOUS = {
    "03639ed8defd5a6dfa642e0bf1a389d881399a3c197ae21af7463b891b1564d7",  # v0.1.0rc1
    "b8aab459c885e4f4b63a0f1ac19ec5b02dcb61345a5f226494650508d12d7264",  # d1eab38
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    for entry in (path, *path.parents):
        if entry == HOME:
            break
        require(not entry.is_symlink(), f"Linked path, left untouched: {entry}")
    if not path.exists():
        return None
    require(path.is_file() and path.stat().st_uid == os.getuid(), f"Expected your own file: {path}")
    return path.read_bytes()


def write(path, data):
    if data is None:
        path.unlink()
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        tmp = Path(stage) / "file"
        tmp.write_bytes(data)
        tmp.chmod(0o600)
        os.replace(tmp, path)


def apply(plan):
    written = []
    try:
        for path, before, after in plan:
            require(read(path) == before, f"Concurrent edit: {path}")
            if before != after:
                write(path, after)
                written.append((path, before, after))
    except BaseException:
        for path, before, after in reversed(written):
            if read(path) == after:
                write(path, before)
        raise


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Duplicate JSON keys in client configuration")
    return result


def json_entry(path, section, key, value, installed, remove):
    before = read(path)
    doc = json.loads(before if before is not None else b"{}", object_pairs_hook=unique_object)
    require(isinstance(doc, dict), f"Expected an object in {path}")
    entries = doc.setdefault(section, {})
    require(isinstance(entries, dict), f"Expected an object for {section}")
    if installed:
        current = entries.get(key)
        if section == "sidecars" and isinstance(current, dict):
            # Antigravity adds these fields as soon as it runs a new sidecar.
            current = {k: v for k, v in current.items() if k not in ("projectId", "schemaVersion")}
        require(current == value, f"Registration changed: {key}")
        if not remove:
            return path, before, before
        del entries[key]
    else:
        require(key not in entries, f"Existing registration: {key}")
        entries[key] = value
    return path, before, encode(doc)


def codex_entry(installed, remove):
    before = read(CODEX)
    text = (before or b"").decode()
    args = ["-IB", str(RUNTIME / "bridge.py"), "antigravity"]
    block = (
        f"\n# begin {NAME}\n[mcp_servers.cab-antigravity]\n"
        f"command = {json.dumps(PYTHON, ensure_ascii=False)}\n"
        f"args = {json.dumps(args, ensure_ascii=False)}\n"
        f"tool_timeout_sec = 1860\n# end {NAME}\n"
    )
    doc = tomllib.loads(text)
    if installed:
        require(text.count(block) == 1, "Codex registration changed or installed with another Python")
        without = text.replace(block, "")
        expected = tomllib.loads(without)
        actual = doc.get("mcp_servers", {}).pop("cab-antigravity", None)
        require(actual == tomllib.loads(block)["mcp_servers"]["cab-antigravity"], "Codex entry changed")
        if not doc.get("mcp_servers") and "mcp_servers" not in expected:
            doc.pop("mcp_servers", None)
        require(doc == expected, "Unexpected Codex configuration change")
        return CODEX, before, without.encode() if remove else before
    require("cab-antigravity" not in doc.get("mcp_servers", {}), "Existing cab-antigravity entry")
    tomllib.loads(text + block)
    return CODEX, before, (text + block).encode()


def runtime_plan(runtime, modules, installed, remove, upgrade, previous):
    plan = []
    for module in modules:
        source = SOURCE / (module + ".py")
        require(source.is_file() and not source.is_symlink(), f"Missing source: {source.name}")
        path = runtime / source.name
        before, content = read(path), source.read_bytes()
        if not upgrade:
            require(before == (content if installed else None), f"Changed or conflicting file: {path}")
        plan.append((path, before, None if remove else content))
    if upgrade:
        require(set(runtime.glob("*.py")) == {path for path, old, _ in plan if old is not None},
                "Unexpected Python modules in the runtime. No files updated.")
    if upgrade and any(before != after for _, before, after in plan):
        manifest = "".join(
            f"{hashlib.sha256(before).hexdigest()}  {path.name}\n"
            for path, before, _ in sorted(plan) if before is not None
        )
        require(hashlib.sha256(manifest.encode()).hexdigest() in previous,
                "Unknown or locally changed installation. No files updated.")
    return plan


def plan_changes(remove=False, doctor=False, upgrade=False):
    sidecar = {
        "display_name": "Codex Antigravity Bridge",
        "description": "Continue local project conversations from Codex.",
        "command": PYTHON,
        "args": ["-IB", str(RUNTIME / "host.py")],
        "restart_policy": "on-failure",
    }
    installed = read(RUNTIME / "bridge.py") is not None
    if not installed:
        require(not remove and not doctor and not upgrade, "Not installed")
        require(not PREFIX.exists() and not SIDECAR.parent.exists(), "Destination exists, inspect before installing")
    before, content = read(SIDECAR), encode(sidecar)
    require(before == (content if installed else None), f"Changed or conflicting file: {SIDECAR}")
    plan = [(SIDECAR, before, None if remove else content)]
    plan += runtime_plan(RUNTIME, MODULES, installed, remove, upgrade, PREVIOUS)
    entry = {"command": PYTHON, "args": ["-IB", str(RUNTIME / "bridge.py"), "codex"], "timeoutSeconds": 1860}
    plan += [
        codex_entry(installed, remove),
        json_entry(GEMINI / "mcp_config.json", "mcpServers", "cab-codex", entry, installed, remove),
        json_entry(GEMINI / "config.json", "sidecars", NAME, {"enabled": True}, installed, remove),
    ]
    return list(reversed(plan)) if remove else plan


def diagnose(live):
    sys.path.insert(0, str(RUNTIME))
    import settings

    print(f"{NAME} {settings.VERSION}: installed files and registrations match")
    for label, path in (("Codex", settings.CODEX_BIN), ("agentapi", settings.AGENTAPI)):
        found = Path(path).is_file() and os.access(path, os.X_OK)
        print(label, "found" if found else "missing")
        require(found or not live, f"Configure {label} in {settings.CONFIG}")
    if live:
        import agy_desktop
        try:
            health = agy_desktop.request({"op": "health"})
        except agy_desktop.AppError as exc:
            raise ValueError("Start the Antigravity App and enable its bridge sidecar") from exc
        require(health.get("bridgeVersion") == settings.VERSION and health.get("product") == "antigravity"
                and health.get("service") and health.get("agentapi"), "Check the Antigravity sidecar")
        require(health.get("modelSelection") is True, "Restart the Antigravity sidecar to enable model selection")
        print("Sidecar ready. No model request sent.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--doctor", action="store_true", help="Check installed files and registrations")
    group.add_argument("--live", action="store_true", help="Also check the running sidecar, without sending a prompt")
    group.add_argument("--upgrade", action="store_true", help="Upgrade an unmodified desktop bridge in place")
    group.add_argument("--uninstall", action="store_true", help="Remove only this release and its registrations")
    args = parser.parse_args()
    require(sys.platform == "linux", "This preview requires Linux")
    doctor = args.doctor or args.live
    plan = plan_changes(args.uninstall, doctor, args.upgrade)
    if doctor:
        diagnose(args.live)
        return
    apply(plan)
    if args.uninstall:
        for folder in (RUNTIME, PREFIX, SIDECAR.parent):
            if not any(folder.iterdir()):
                folder.rmdir()
        print("Removed bridge. User settings, receipts and conversations are preserved.")
    elif args.upgrade:
        print("Desktop bridge up to date. Restart both apps, then run install.py --live.")
    else:
        print("Installed. Restart both apps, then run install.py --live.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        sys.exit(f"Installation check failed: {exc}")
