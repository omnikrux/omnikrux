"""Turns `tofu show -json` of a saved plan into what the user reads: one entry per definition key
with the fields that change. `tofu show -json` holds secret values in plain text next to masks
saying which are sensitive, so every value passes through `_redact` first."""

import re

from omnikrux.infra.codegen.check import secret_name
from omnikrux.infra.engine.tofu import key_of

SENSITIVE = "(sensitive value)"
UNKNOWN = "(known after apply)"
DESTRUCTIVE = ("delete", "replace")
# what the translator accepts as an extras argument (its validate refuses the rest)
ARGUMENT = re.compile(r"[a-z_][a-z0-9_]*")


def changes(shown: dict, types: dict[str, str], removes: str | None = None) -> list[dict]:
    """`types` maps each key to its definition type (planned or applied), for the snapshot note;
    `removes` is the day OmniKrux removes the final snapshots a delete takes ("14 Dec")."""
    found: dict[str, list[tuple[str, str, list[dict]]]] = {}
    was: dict[str, dict] = {}
    kinds: dict[str, str] = {}  # the main cloud type, for code no definition names
    azure_disks = set()
    for entry in shown.get("resource_changes") or []:
        if entry.get("mode") == "data":
            continue
        key = key_of(str(entry.get("address") or ""))
        if key is None:
            continue
        change = entry.get("change") or {}
        was.setdefault(key, {}).update(_flat(change.get("before")))
        if key not in kinds or "__" not in str(entry["address"]).rsplit(".", 1)[-1]:
            kinds[key] = entry.get("type")
        if entry.get("type") == "azurerm_managed_disk":
            azure_disks.add(key)
        found.setdefault(key, []).append((str(entry["address"]), _action(change), _fields(change)))
    out = []
    for key, entries in found.items():
        several = len(entries) > 1
        fields = [
            {**field, "name": f"{address}.{field['name']}" if several else field["name"]}
            for address, _, listed in entries
            for field in listed
        ]
        action = _combined({action for _, action, _ in entries})
        out.append(
            {
                "key": key,
                "type": types.get(key) or kinds[key],  # a delete's type comes from the applied
                "action": action,
                "fields": fields,
                "note": _snapshot_note(
                    types.get(key), action, was.get(key, {}), removes, key in azure_disks
                ),
            }
        )
    return sorted(out, key=lambda change: change["key"])


def destructive(shown: dict) -> bool:
    """Any delete in the raw plan, also on an address no definition key names."""
    return any(
        "delete" in ((entry.get("change") or {}).get("actions") or [])
        for entry in shown.get("resource_changes") or []
        if entry.get("mode") != "data"
    )


def kept_values(shown: dict) -> dict[str, dict]:
    """For an import plan: the value each changed argument of a definition's main resource has in
    the cloud now, so "keep" can write it into the definition's extras. Sensitive values and
    values OpenTofu only knows after apply are left out."""
    out: dict[str, dict] = {}
    for entry in shown.get("resource_changes") or []:
        change = entry.get("change") or {}
        address = str(entry.get("address") or "")
        key = key_of(address)
        main = "__" not in address.rsplit(".", 1)[-1]  # `<key>__<suffix>` blocks take no extras
        if not (key and main and change.get("importing") and change.get("actions") == ["update"]):
            continue
        before, after = change.get("before") or {}, change.get("after") or {}
        hidden = change.get("before_sensitive") or {}
        unknown = change.get("after_unknown") or {}
        for name, value in before.items():
            if value == after.get(name) or _marked(unknown.get(name)) or _marked(hidden.get(name)):
                continue
            inside = value.items() if isinstance(value, dict) else []  # a map of variables
            secret = any(
                secret_name(k) and not isinstance(v, bool) for k, v in [(name, value), *inside]
            )
            if ARGUMENT.fullmatch(name) and not secret and _plain(value):
                out.setdefault(key, {})[name] = value
    return out


def _plain(value) -> bool:
    """shortcut: a nested block holds read-only values it can't be given back, so it is not kept;
    keep blocks too once the translator says which of their fields are arguments."""
    if isinstance(value, dict):
        return all(_plain(v) and not isinstance(v, dict | list) for v in value.values())
    if isinstance(value, list):  # an empty list could be an empty block, which can't be written
        return bool(value) and all(not isinstance(v, dict | list) for v in value)
    return value is not None


def _action(change: dict) -> str:
    actions = change.get("actions") or ["no-op"]
    if "delete" in actions and "create" in actions:
        return "replace"  # even while importing: a replace must wait and be confirmed
    if change.get("importing") and actions[0] in ("no-op", "update"):
        return "import"
    return {"create": "create", "update": "update", "delete": "delete"}.get(actions[0], "none")


def _combined(actions: set[str]) -> str:
    listed = actions - {"none"} or {"none"}
    if len(listed) == 1:
        return next(iter(listed))
    return "replace" if listed & set(DESTRUCTIVE) else "update"


def _fields(change: dict) -> list[dict]:
    before = _flat(change.get("before"))
    after = _flat(change.get("after"))
    unknown = {name for name, value in _flat(change.get("after_unknown")).items() if value is True}
    hidden_before = _marked(change.get("before_sensitive"))
    hidden_after = _marked(change.get("after_sensitive"))
    out = []
    for name in sorted(before.keys() | after.keys() | unknown):
        was, now = before.get(name), after.get(name)
        if name in unknown:
            now = UNKNOWN
        elif was == now or now is None and was is None:
            continue
        out.append(
            {
                "name": name,
                "before": _redact(name, was, hidden_before),
                "after": now if now == UNKNOWN else _redact(name, now, hidden_after),
            }
        )
    return out


def _flat(value, prefix: str = "") -> dict:
    """{"tags": {"env": "prod"}, "ports": [80]} to {"tags.env": "prod", "ports[0]": 80}."""
    if isinstance(value, dict) and value:
        out = {}
        for name, item in value.items():
            out |= _flat(item, f"{prefix}.{name}" if prefix else str(name))
        return out
    if isinstance(value, list) and value:
        out = {}
        for index, item in enumerate(value):
            out |= _flat(item, f"{prefix}[{index}]")
        return out
    return {prefix: value} if prefix else {}


def _marked(mask) -> list[str]:
    """The field names a sensitivity mask marks; "" when the whole value is sensitive."""
    if mask is True:
        return [""]
    return [name for name, value in _flat(mask).items() if value is True]


def _redact(name: str, value, hidden: list[str]):
    if value is None:
        return None
    last = re.sub(r"\[\d+\]", "", name).rsplit(".", 1)[-1]
    if secret_name(last) and not isinstance(value, bool):  # also when no mask says so
        return SENSITIVE
    for marked in hidden:
        if not marked or name == marked or name.startswith((marked + ".", marked + "[")):
            return SENSITIVE
    return value


def _snapshot_note(
    kind: str | None, action: str, before: dict, removes: str | None, azure_disk: bool
) -> str | None:
    """Named in the plan when a database or disk goes: whether its data is kept anywhere. Read
    from what the state holds, which is what the provider acts on; `before` is never shown whole.
    With `removes`, the snapshots OmniKrux takes or records say when OmniKrux removes them."""
    if kind not in ("database", "disk") or action not in DESTRUCTIVE:
        return None
    then = f" and removed on {removes}" if removes else ""
    snapshot = before.get("final_snapshot_identifier")
    if isinstance(snapshot, str) and snapshot and before.get("skip_final_snapshot") is not True:
        return f"A final snapshot named {snapshot} is taken before the delete{then}."
    # AWS EBS volume, GCP disk; an Azure disk gets one from OmniKrux itself
    taken = (before.get("final_snapshot"), before.get("create_snapshot_before_destroy"))
    if True in taken or azure_disk and removes:
        return f"A final snapshot of this {kind} is taken before the delete{then}."
    cloud_sql = "settings[0].final_backup_config[0]."
    if before.get(cloud_sql + "enabled") is True:
        days = before.get(cloud_sql + "retention_days")
        kept = f" and kept for {days} days" if days else ""
        if days and removes:
            kept = f" and kept {days} days by Google Cloud"
        return f"A final backup of this database is taken before the delete{kept}."
    if before.get("deletion_policy[0].final_backup") == "REQUIRE_FINAL_BACKUP":  # OCI MySQL
        return "A final backup of this database is taken before the delete."
    return f"No final snapshot is taken: the data on this {kind} is gone once it is deleted."
