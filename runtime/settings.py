"""Per-user settings shared by the two MCP servers and the App sidecar."""

import os
import re
import shutil
import tomllib
from pathlib import Path

VERSION = "0.1.0rc1"
NAME = "codex-antigravity-bridge"
HOME = Path.home()
STATE = HOME / ".local/state" / NAME
SOCKET = STATE / "antigravity.sock"
CONFIG = HOME / ".config" / NAME / "config.toml"


def executable(override, bundled, command):
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute():
            raise ValueError(f"Use an absolute executable path for {command}")
        return str(path)
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    return shutil.which(command) or str(bundled)


def read_config(path):
    options = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if options.keys() - {"codex_bin", "agentapi", "codex_model", "codex_effort", "antigravity_model"}:
        raise ValueError("Unknown bridge setting")
    for key, value in options.items():
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError(f"Expected a nonempty string for {key}")
        if key not in ("codex_bin", "agentapi") and not re.fullmatch(r"[A-Za-z0-9_./:+-]+", value):
            raise ValueError(f"Invalid identifier for {key}")
    return options


_options = read_config(CONFIG)
CODEX_BIN = executable(_options.get("codex_bin"), Path("/usr/lib/chatgpt/resources/codex"), "codex")
AGENTAPI = executable(_options.get("agentapi"), HOME / ".gemini/antigravity/bin/agentapi", "agentapi")
CODEX_MODEL = _options.get("codex_model", "gpt-6.3-astra")
CODEX_EFFORT = _options.get("codex_effort", "ultra")
AGY_MODEL = _options.get("antigravity_model", "gemini-4-neon-xhigh")
