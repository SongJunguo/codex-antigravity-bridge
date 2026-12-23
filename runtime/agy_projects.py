"""Resolve an AGY project by local folder, never by a possibly ambiguous display name."""

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

DEFAULT = "default-cli-project"


class ProjectError(ValueError):
    """No unambiguous or consistent AGY binding could be established."""


def local_folder(resource):
    if not isinstance(resource, dict):
        return None
    git = resource.get("gitFolder")
    uri = resource.get("folderUri") or (git.get("folderUri") if isinstance(git, dict) else None)
    if not isinstance(uri, str):
        return None
    parsed = urlsplit(uri)
    if parsed.scheme != "file" or parsed.netloc not in ("", "localhost") or parsed.query or parsed.fragment:
        return None
    folder = Path(unquote(parsed.path))
    return folder.resolve() if folder.is_absolute() else None


def resolve(home, root):
    projects = home / ".gemini/config/projects"
    matched = []
    for path in sorted(projects.glob("*.json")):
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stem == DEFAULT
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", path.stem)
        ):
            continue
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(item, dict) or item.get("id") != path.stem:
                continue
            res = item.get("projectResources")
            resources = res.get("resources", []) if isinstance(res, dict) else []
            if not isinstance(resources, list) or not any(local_folder(x) == root for x in resources):
                continue
        except (ValueError, RuntimeError, OSError):
            continue
        matched.append({"id": path.stem})
    if len(matched) > 1:
        raise ProjectError("Multiple Antigravity projects match the workspace. Check its registration")
    return matched[0] if matched else None
