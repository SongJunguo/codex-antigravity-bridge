#!/usr/bin/env python3
"""Optional local OpenCode target for Codex and Antigravity."""

import argparse
import json
import os
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import install

NAME = install.NAME + "-opencode"
SERVER = "cab-opencode"
PREFIX = install.HOME / ".local/share" / NAME
RUNTIME = PREFIX / "runtime"
ARGS = ["-IB", str(RUNTIME / "bridge.py"), "opencode"]


def codex_entry(installed, remove):
    before = install.read(install.CODEX)
    text = (before or b"").decode()
    block = (
        f"\n# begin {NAME}\n[mcp_servers.{SERVER}]\n"
        f"command = {json.dumps(install.PYTHON, ensure_ascii=False)}\n"
        f"args = {json.dumps(ARGS, ensure_ascii=False)}\n"
        f"tool_timeout_sec = 1860\n# end {NAME}\n"
    )
    if installed:
        install.require(text.count(block) == 1, "Changed Codex registration or Python executable")
    without = text.replace(block, "") if installed else text
    with_entry = text if installed else text + block
    expected = tomllib.loads(without)
    servers = expected.setdefault("mcp_servers", {})
    install.require(SERVER not in servers, f"Existing {SERVER} entry")
    servers[SERVER] = tomllib.loads(block)["mcp_servers"][SERVER]
    install.require(tomllib.loads(with_entry) == expected, "Unexpected Codex configuration change")
    return install.CODEX, before, (without if remove else with_entry).encode()


def plan_changes(remove=False, doctor=False):
    installed = install.read(RUNTIME / "bridge.py") is not None
    if not installed:
        install.require(not remove and not doctor, "OpenCode extension is not installed")
        install.require(not PREFIX.exists(), f"Destination exists: {PREFIX}")
    plan = []
    for module in (*install.MODULES, "opencode_peer"):
        src = install.SOURCE / (module + ".py")
        install.require(src.is_file() and not src.is_symlink(), f"Missing source: {src.name}")
        dst, content = RUNTIME / src.name, src.read_bytes()
        before = install.read(dst)
        install.require(before == (content if installed else None), f"Changed or conflicting file: {dst}")
        plan.append((dst, before, None if remove else content))
    entry = {"command": install.PYTHON, "args": ARGS, "timeoutSeconds": 1860}
    plan.append(codex_entry(installed, remove))
    plan.append(install.json_entry(
        install.GEMINI / "mcp_config.json", "mcpServers", SERVER, entry, installed, remove
    ))
    return list(reversed(plan)) if remove else plan


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--doctor", action="store_true", help="Verify installed files and registrations")
    group.add_argument("--uninstall", action="store_true", help="Remove only this OpenCode extension")
    args = parser.parse_args()
    install.require(sys.platform == "linux", "This preview requires Linux")
    plan = plan_changes(args.uninstall, args.doctor)
    if args.doctor:
        print(f"{SERVER} files and registrations match. No model request sent.")
        return
    install.apply(plan)
    if args.uninstall:
        for folder in (RUNTIME, PREFIX):
            if not any(folder.iterdir()):
                folder.rmdir()
        print(f"Removed {SERVER}. Other bridges and sessions are preserved.")
    else:
        print(f"Installed {SERVER}. Refresh MCP tools in Codex and Antigravity.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        sys.exit(f"OpenCode installation check failed: {exc}")
