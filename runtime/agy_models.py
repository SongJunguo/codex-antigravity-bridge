"""Project only the desktop picker fields needed to select an Antigravity model."""

import re

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:+-]{0,191}")
LEVEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


class AppError(RuntimeError):
    pass


def catalog(data, default):
    """Join advertised IDs to thinking levels. Never advertise a synthetic combination."""
    groups = {}
    for family, settings in data.get("groupedModels", {}).items():
        if not ID.fullmatch(family) or not isinstance(settings, dict):
            continue
        for row in settings.get("supportedThinkingLevels", []):
            suffix = row.get("thinkingSuffix") if isinstance(row, dict) else None
            if isinstance(suffix, str) and LEVEL.fullmatch(suffix):
                key = family + "-" + suffix
                if groups.setdefault(key, (family, suffix)) != (family, suffix):
                    raise AppError("Ambiguous desktop thinking levels")
    entries = {}
    for row in data.get("clientModelConfigs", []):
        if not isinstance(row, dict) or row.get("disabled") or row.get("isDisabled") or row.get("isAvailable") is False:
            continue
        key = row.get("modelId")
        if not isinstance(key, str) or not ID.fullmatch(key):
            continue
        label = row.get("label")
        if not isinstance(label, str) or not label.isprintable() or not 0 < len(label) <= 192:
            label = key
        family, level = groups.get(key, (key, None))
        entry = dict(id=key, name=label, family=family, efforts=[level] if level else [], defaultEffort=level)
        if entries.setdefault(key, entry) != entry:
            raise AppError("Conflicting Antigravity model entries")
    if not entries:
        raise AppError("No selectable Antigravity desktop models. Check the App and account")
    return dict(
        models=list(entries.values()), defaultModel=default,
        defaultEffort=entries.get(default, {}).get("defaultEffort"), source="antigravity-app",
    )


def select(options, model=None, effort=None, previous=None):
    """A full ID is exact. Only an implicit model may switch tiers by effort alone."""
    entries = {item["id"]: item for item in options["models"]}
    key = model if model is not None else previous or options["defaultModel"]
    match = entries.get(key)
    if match and (effort is None or effort in match["efforts"]):
        return match["id"], match["defaultEffort"]
    if effort and (not match or model is None):
        family = match["family"] if match else key
        choices = [row for row in entries.values() if row["family"] == family and effort in row["efforts"]]
        if len(choices) == 1:
            return choices[0]["id"], effort
    raise AppError("Unavailable or conflicting model/effort. Use an exact ID from antigravity-app-models")
