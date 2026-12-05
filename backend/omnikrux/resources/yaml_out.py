"""The one way an object becomes YAML text, and the one place Secret values are masked.

Every YAML OmniKrux shows or stores (the YAML tab, a plan's before/after, the audit diff) goes
through `dump_yaml`, which masks any core v1 Secret: each `data` and `stringData` value becomes
`•••••• ({n} bytes)` and the `last-applied-configuration` annotation (which holds the values) is
dropped. Callers that know they hold a Secret without `kind`/`apiVersion` pass `secret=True`;
`is_secret_resource` says so for a kind spec (helm-releases are Secrets too)."""

import base64
import binascii
import copy
import difflib
import re
from typing import Any

import yaml

from omnikrux.resources.kinds import KindSpec

MASK = "•••••• ({n} bytes)"
LAST_APPLIED = "kubectl.kubernetes.io/last-applied-configuration"
DIFF_LIMIT = 64 * 1024  # bytes of unified diff kept in a plan or an audit record
DIFF_CUT = "… (diff cut at 64 KB)"
# Set by the API server, so not part of what a user reviews or edits.
SERVER_FIELDS = ("managedFields", "resourceVersion", "generation", "uid", "creationTimestamp")
DIFF_INPUT_LIMIT = 2 * 1024 * 1024  # bytes: past this on either side no diff is built
TOO_LARGE_TO_DIFF = "(too large to diff here: use kubectl diff)"
SECRET_ENV_NAME = re.compile(r"PASS|TOKEN|SECRET|KEY|CRED|PWD|AUTH", re.IGNORECASE)


def is_secret_resource(spec: KindSpec) -> bool:
    """Whether the kind's objects are core Secrets, whatever its key (`secrets`, helm-releases)."""
    return spec.group == "" and spec.plural == "secrets"


def is_secret_object(obj: Any) -> bool:
    return isinstance(obj, dict) and obj.get("kind") == "Secret" and obj.get("apiVersion") == "v1"


def value_size(value: Any, *, encoded: bool) -> int:
    """How many bytes a Secret value holds: `data` values are base64, `stringData` plain text."""
    if not isinstance(value, str):
        return 0
    if encoded:
        try:
            return len(base64.b64decode(value, validate=True))
        except (binascii.Error, ValueError):
            pass
    return len(value.encode())


def mask_secret(obj: dict) -> dict:
    """A copy with every `data` and `stringData` value masked and last-applied dropped."""
    out = copy.deepcopy(obj)
    for field, encoded in (("data", True), ("stringData", False)):
        values = out.get(field)
        if isinstance(values, dict):
            out[field] = {
                key: MASK.format(n=value_size(value, encoded=encoded))
                for key, value in values.items()
            }
        elif values is not None:
            out[field] = MASK.format(n=0)
    metadata = out.get("metadata")
    if isinstance(metadata, dict) and isinstance(metadata.get("annotations"), dict):
        metadata["annotations"].pop(LAST_APPLIED, None)
        if not metadata["annotations"]:
            del metadata["annotations"]
    return out


def dump_yaml(obj: Any, *, secret: bool = False) -> str:
    """The one YAML dump: keys in the object's order, non-ASCII text as it is, and a Secret
    (`secret=True`, or any object that says it is one) masked."""
    if isinstance(obj, dict) and (secret or is_secret_object(obj)):
        obj = mask_secret(obj)
    return yaml.safe_dump(obj, sort_keys=False, allow_unicode=True)


def to_yaml(obj: dict, *, secret: bool = False) -> str:
    """The object as a user reviews it: without status and the fields the server sets."""
    out = copy.deepcopy(obj)
    out.pop("status", None)
    metadata = out.get("metadata")
    if isinstance(metadata, dict):
        for name in SERVER_FIELDS:
            metadata.pop(name, None)
    return dump_yaml(out, secret=secret)


def _secret_envs(node: Any, path: tuple = ()) -> list[tuple[tuple, dict]]:
    """Every `env` entry with a secret-looking name and a literal value, with its place."""
    found: list[tuple[tuple, dict]] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "env" and isinstance(value, list):
                for entry in value:
                    if (
                        isinstance(entry, dict)
                        and isinstance(entry.get("name"), str)
                        and isinstance(entry.get("value"), str)
                        and SECRET_ENV_NAME.search(entry["name"])
                    ):
                        found.append(((*path, key, entry["name"]), entry))
            found.extend(_secret_envs(value, (*path, key)))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            found.extend(_secret_envs(item, (*path, i)))
    return found


def _plain_slots(node: Any, path: tuple = ()) -> dict[tuple, tuple[Any, Any]]:
    """Every value that may hold a connection string or similar: literal `env[].value`s and each
    `args[]` item, as (holder, key) by place."""
    found: dict[tuple, tuple[Any, Any]] = {}
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "env" and isinstance(value, list):
                seen: dict[
                    Any, int
                ] = {}  # the API accepts a repeated name: each entry has its own slot
                for entry in value:
                    if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                        name = entry.get("name")
                        seen[name] = seen.get(name, 0) + 1
                        found[(*path, key, name, seen[name])] = (entry, "value")
            elif key in ("args", "command") and isinstance(value, list):
                found.update({(*path, key, i): (value, i) for i in range(len(value))})
            else:
                found.update(_plain_slots(value, (*path, key)))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            found.update(_plain_slots(item, (*path, i)))
    return found


def _hide_plain(before: dict | None, after: dict | None, *, configmap: bool) -> None:
    """The audit shows which of these changed, never what they say (the plan the user reviewed
    keeps the full text). Secret-looking env values were already replaced by their size."""
    sides = []
    for obj in (before, after):
        slots = _plain_slots(obj)
        if configmap and isinstance(obj, dict):
            for field in ("data", "binaryData"):
                if isinstance(obj.get(field), dict):
                    slots.update({(field, k): (obj[field], k) for k in obj[field]})
        sides.append(slots)
    pairs = ((sides[0], sides[1]), (sides[1], sides[0]))
    marks = [  # all compared before any value is replaced
        {
            path: "<same>" if path in other and other[path][0][other[path][1]] == h[k] else word
            for path, (h, k) in mine.items()
        }
        for (mine, other), word in zip(pairs, ("<old value>", "<new value>"), strict=True)
    ]
    for (mine, _), mark in zip(pairs, marks, strict=True):
        for path, (holder, key) in mine.items():
            if not str(holder[key]).startswith("••"):
                holder[key] = mark[path]


def mask_env_values(
    before: dict | None, after: dict | None, *, configmap: bool = False
) -> tuple[dict | None, dict | None]:
    """Copies for the audit trail: literal `env[].value`s with secret-looking names (PASSWORD,
    TOKEN, SECRET, KEY ...) replaced by their size. A value that differs between the two sides
    says `changed`, so the diff still marks the line."""
    before, after = copy.deepcopy(before), copy.deepcopy(after)
    for side in (
        before,
        after,
    ):  # kubectl's copy of the whole object holds the same values in plain text
        annotations = ((side or {}).get("metadata") or {}).get("annotations")
        if isinstance(annotations, dict):
            annotations.pop("kubectl.kubernetes.io/last-applied-configuration", None)
    old = {path: entry["value"] for path, entry in _secret_envs(before)}
    new = {path: entry["value"] for path, entry in _secret_envs(after)}
    for side, other, word in ((before, new, "old"), (after, old, "new")):
        for path, entry in _secret_envs(side):
            changed = path in other and other[path] != entry["value"]
            entry["value"] = MASK.format(n=len(entry["value"].encode())).replace(
                ")", f", {word} value)" if changed else ")"
            )
    _hide_plain(before, after, configmap=configmap)
    return before, after


def diff_text(before: str, after: str) -> str:
    """A unified diff, cut at a line boundary once it passes 64 KB. Build both sides with
    `to_yaml`/`dump_yaml`, so a Secret's values never reach it. Too large an input (the diff
    can take minutes) gets a note instead."""
    if len(before) + len(after) > DIFF_INPUT_LIMIT:
        return TOO_LARGE_TO_DIFF
    text = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile="before",
            tofile="after",
        )
    )
    data = text.encode()
    if len(data) <= DIFF_LIMIT:
        return text
    kept = data[:DIFF_LIMIT].decode("utf-8", "ignore")
    return kept[: kept.rfind("\n") + 1] + DIFF_CUT
