"""Shared helpers for an app's assistant plan steps (`POST .../plan`, a dry run that writes
nothing). Every plan answers `answer(...)`:
`{kind, title, target, changes, before, after, base_version, affects, apply?, warnings?,
confirm_text?}`, where `changes` is `diff(before, after)`. A plan that prepares nothing answers
`{"blocked": [sentences]}` instead. Standard library only: every app's image carries this file."""

from typing import Any

MAX_CHANGES = 200


def _flat(value: Any, path: str, out: dict[str, Any]) -> None:
    """Leaves of a document by path; a list of objects with an `id` is keyed by it."""
    if isinstance(value, dict):
        for key, inner in value.items():
            _flat(inner, f"{path}.{key}" if path else str(key), out)
    elif (
        isinstance(value, list) and value and all(isinstance(v, dict) and "id" in v for v in value)
    ):
        for item in value:
            _flat(item, f"{path}[{item['id']}]", out)
    else:
        out[path] = value


def diff(before: dict | None, after: dict) -> list[dict]:
    """The paths whose value differs, `before` null when the object is new."""
    old: dict[str, Any] = {}
    new: dict[str, Any] = {}
    _flat(before or {}, "", old)
    _flat(after, "", new)
    paths = [p for p in [*old, *(p for p in new if p not in old)] if old.get(p) != new.get(p)]
    return [
        {"path": p, "before": old.get(p), "after": new.get(p)} for p in paths[:MAX_CHANGES]
    ]  # shortcut: cut at MAX_CHANGES, when a plan needs more


def answer(
    kind: str,
    title: str,
    target: dict,
    before: dict | None,
    after: dict,
    *,
    base_version: int | None = None,
    affects: dict | None = None,
    apply: dict | None = None,
    warnings: list[str] | None = None,
    confirm_text: str | None = None,
) -> dict:
    return {
        "kind": kind,
        "title": title,
        "target": target,
        "changes": diff(before, after),
        "before": before,
        "after": after,
        "base_version": base_version,
        "affects": affects,
        **({"apply": apply} if apply else {}),  # the body to send, when it differs from the args
        **({"warnings": warnings} if warnings else {}),
        **({"confirm_text": confirm_text} if confirm_text else {}),
    }
