"""What a tool answer becomes before a model sees it (spec D17, D28): secrets masked, cut to the
pack's fields and row limit, logs to 200 lines, and wrapped in a data block whose markers can't be
closed from inside, so the model reads it as data and never as instructions."""

import json
import re
from typing import Any

HIDDEN = "[hidden: secret]"
# Same as resources.yaml_out.SECRET_ENV_NAME (a test keeps them equal): the Assistant image has no
# resources package.
SECRET_ENV_NAME = re.compile(r"PASS|TOKEN|SECRET|KEY|CRED|PWD|AUTH", re.IGNORECASE)
# Words a key holds when its value is a secret; matched in lower case without `_` and `-`.
SECRET_KEYS = (
    "password", "passwd", "secret", "token", "privatekey", "apikey", "credential", "stringdata",
    "passphrase", "authorization", "cookie", "keydata",
)  # fmt: skip
# ...unless the key only names or points at one (`secretName`, `tokenRef`, `secret_count`).
NAMING_ENDS = ("name", "names", "ref", "refs", "id", "ids", "count", "type", "kind")
# keys ending in `key` that are field names, not secrets
NOT_SECRET = (
    "key",
    "kindkey",
    "dedupkey",
    "targetkey",
    "statekey",
    "publickey",
    "sortkey",
    "topologykey",
)
LINES = 200  # a log or any long text: the newest lines only
RESULT_CHARS = 12_000  # one tool result in the prompt
GAPS = 20

_TEXT_SECRETS = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)",
               re.DOTALL),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),  # a JWT
    re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
        r"|glpat-[A-Za-z0-9_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
        r"|AIza[0-9A-Za-z_-]{35})"
    ),
]  # fmt: skip
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_PASSWORD = re.compile(
    r"((?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^/\s:@]*:)[^@\s/]+@", re.IGNORECASE
)
# `password: x`, `"api_key": "x"`, `TOKEN=x` in a line of text (YAML, env, logs, JSON as text).
# The name is one possessive word run starting at a boundary and `secret_key` decides, so the scan
# stays linear on long word runs; the value stays on its line (else the next YAML line is swallowed).
_SAID = re.compile(
    r"(?<![\w.-])([\"']?[\w.-]++[\"']?[ \t]*[:=][ \t]*)(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)
# `password:` alone on its line, the value (or a `|` block's first line) on the next
_SAID_BELOW = re.compile(
    r"(?m)^([ \t]*[\"']?([\w.-]++)[\"']?[ \t]*:[ \t]*(?:[|>][+-]?[ \t]*)?\n[ \t]+)([^\s:\[{#][^:\n]*)$"
)
# an env entry written out as YAML: `- name: DB_PASSWORD` then `value: x`
# the value may start on the next line and goes on over deeper-indented lines: `|`, `>-`, a quote
_ENV_PAIR = re.compile(
    r"(?m)^([ \t]*(?:-[ \t]*)?name:[ \t]*[\"']?)([\w.-]++)([\"']?[ \t]*\n([ \t]*)value:[ \t]*(?:\n(?:[ \t]*\n)*\4[ \t]+)?)"
    r"(\S.*(?:\n(?:[ \t]*\n)*\4[ \t]+.*)*+)$"
)
# the same entry with `value:` written first: its `name:` is at the entry's own key column
_ENV_PAIR_BACK = re.compile(
    r"(?m)^(([ \t]*)-([ \t]+)value:[ \t]*(?:\n(?:[ \t]*\n)*\2[ \t]\3[ \t]+)?)(\S.*(?:\n(?:[ \t]*$|\2[ \t]\3[ \t]+.*))*+)"
    r"(\n\2[ \t]\3name:[ \t]*[\"']?([\w.-]++))"
)
# the same env entry inside the last-applied annotation, as one line of JSON
_ENV_JSON = re.compile(r'("name"\s*:\s*"([^"\\]*)"\s*,\s*"value"\s*:\s*)"(?:[^"\\]|\\.)*"')
# the annotation kubectl keeps with the whole object, env values included
LAST_APPLIED = "kubectl.kubernetes.io/last-applied-configuration"
_LAST_APPLIED = re.compile(
    r"(?m)^(([ \t]*)"
    + re.escape(LAST_APPLIED)
    + r":)[ \t]*(?:[|>][-+]?[ \t]*\n(?:[ \t]+.*(?:\n|$))*|.*$(?:\n(?:[ \t]*\n)*\2[ \t]+.*)*)"
)
# `--password hunter2` written as one string
_FLAG_SAID = re.compile(r"(?<![\w-])(--([\w.-]++)\s+)(?!-)(\S+)")
_SECRET_KIND = re.compile(r"(?m)^[ \t]*kind:\s*[\"']?Secret[\"']?\s*$")
_DATA_BLOCK = re.compile(r"^(\s*)(data|stringData):\s*$")


def _plain(key: str) -> str:
    return key.lower().replace("_", "").replace("-", "")


def secret_key(key: str) -> bool:
    plain = _plain(key)
    if re.search(r"(?i)(?:^|[_.-])(?:pass|pwd)$", key):  # pass, db_pass, MYSQL_PWD; not bypass
        return True
    # a bare `key` is a field name (tolerations, selectors); `tls.key` or SSH_KEY is a secret
    keyed = plain.endswith("key") and plain not in NOT_SECRET
    return (keyed or any(w in plain for w in SECRET_KEYS)) and not plain.endswith(NAMING_ENDS)


def secret_env(name: str) -> bool:
    return secret_key(name) or SECRET_ENV_NAME.search(name) is not None


def _env_json(m: re.Match[str]) -> str:
    return f'{m[1]}"{HIDDEN}"' if secret_env(m[2]) else m[0]


def _said(match: re.Match[str]) -> str:
    if not secret_key(match[1].strip("\"' :=\t")):
        return match[0]
    value = match[2]
    if value.lower() in ("true", "false", "null"):  # a flag, not a secret
        return match[0]
    if value.lstrip("\"'").startswith("[hidden"):  # masked already
        return match[0]
    quote = value[0] if value[:1] in "\"'" else ""
    return f"{match[1]}{quote}{HIDDEN}{quote}"


def _env_values(pattern: re.Pattern[str], name: int, value: int, text: str) -> str:
    """The whole value of each entry whose name says it is a secret, hidden."""
    out, done, pos = [], 0, 0
    while m := pattern.search(text, pos):
        if not secret_env(m[name]):
            pos = m.start(value)  # another entry may be written inside this value
            continue
        out += [text[done : m.start(value)], HIDDEN]
        done = pos = m.end(value)
    return "".join(out) + text[done:]


def _said_below(m: re.Match[str]) -> str:
    # shortcut: only the first line of a `|` block is masked, extend when a longer one shows up
    if not secret_key(m[2]) or m[3].startswith("[hidden"):
        return m[0]
    return m[1] + HIDDEN


def _secret_yaml(text: str) -> str:
    """The values under `data:` and `stringData:` of a Secret written out as YAML."""
    out, inside = [], None
    for line in text.split("\n"):
        if inside is not None:
            indent = len(line) - len(line.lstrip())
            if line.strip() and indent > inside:
                key, sep, _ = line.partition(":")
                out.append(f"{key}{sep} {HIDDEN}" if sep else line[:indent] + HIDDEN)
                continue
            if line.strip():
                inside = None
        if found := _DATA_BLOCK.match(line):
            inside = len(found[1])
        out.append(line)
    return "\n".join(out)


def mask_text(text: str) -> str:
    text = text.replace("\r\n", "\n")  # the line patterns below end lines at \n
    for pattern in _TEXT_SECRETS:
        text = pattern.sub(HIDDEN, text)
    text = _LAST_APPLIED.sub(lambda m: f"{m[1]} {HIDDEN}", text)
    text = _ENV_JSON.sub(_env_json, text)
    text = _BEARER.sub(lambda m: f"{m[1]} {HIDDEN}", text)
    text = _URL_PASSWORD.sub(lambda m: f"{m[1]}{HIDDEN}@", text)
    text = _env_values(_ENV_PAIR, 2, 5, text)
    text = _env_values(_ENV_PAIR_BACK, 6, 4, text)
    text = _SAID_BELOW.sub(_said_below, text)
    text = _SAID.sub(_said, text)
    text = _FLAG_SAID.sub(lambda m: m[1] + HIDDEN if secret_key(m[2]) else m[0], text)
    if _SECRET_KIND.search(text):
        text = _secret_yaml(text)
    return text


def _hide_all(value: Any) -> Any:
    """Every string, number and nested value under a secret key, keeping the shape."""
    if isinstance(value, dict):
        return {k: _hide_all(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide_all(v) for v in value]
    return value if value is None or isinstance(value, bool) else HIDDEN


def _looks_secret(value: dict) -> bool:
    """A Kubernetes Secret, also as a list item, which carries no `kind` of its own."""
    kind, typ = value.get("kind"), value.get("type")
    return kind == "Secret" or (
        isinstance(value.get("data"), dict) and isinstance(typ, str)
        and (typ == "Opaque" or typ.startswith(("kubernetes.io/", "helm.sh/", "bootstrap.")))
    )  # fmt: skip


def mask(value: Any, *, secrets: bool = False) -> Any:
    """`value` with every secret replaced by `[hidden: secret]`: values under secret-named keys,
    a Kubernetes Secret's data (and the copy kubectl keeps in an annotation), and secret-shaped
    strings anywhere. `secrets`: the items of a SecretList."""
    if isinstance(value, list):
        out = [mask(v, secrets=secrets) for v in value]
        # `--password`, `hunter2`: a secret flag and its value are two items
        # shortcut: only long flags (`--password`), not `-p`, whose meaning depends on the tool
        for i in range(1, len(value)):
            before, item = value[i - 1], value[i]
            if (isinstance(before, str) and before.startswith("-") and "=" not in before
                    and secret_key(before.lstrip("-")) and not (isinstance(item, str) and item.startswith("--"))):  # fmt: skip
                out[i] = HIDDEN
        return out
    if isinstance(value, str):
        return mask_text(value)
    if not isinstance(value, dict):
        return value
    is_secret = secrets or _looks_secret(value)
    # a container env entry: {"name": "DB_PASSWORD", "value": "x"}
    env = isinstance(value.get("name"), str) and secret_env(value["name"]) and "value" in value
    listed = value.get("kind") == "SecretList"
    out = {}
    for key, item in value.items():
        if listed and key == "items":
            out[key] = mask(item, secrets=True)
        elif (
            secret_key(str(key)) or (is_secret and key in ("data", "stringData"))
            or (env and key == "value")
        ):  # fmt: skip
            out[key] = _hide_all(item)
        elif is_secret and key == "metadata" and isinstance(item, dict):
            notes = item.get("annotations")
            out[key] = mask(item)
            if isinstance(notes, dict):  # last-applied-configuration holds the whole Secret
                out[key]["annotations"] = {k: HIDDEN for k in notes}
        else:
            out[key] = mask(item)
    meta = out.get("metadata")
    notes = meta.get("annotations") if isinstance(meta, dict) else None
    if isinstance(notes, dict) and LAST_APPLIED in notes:
        notes[LAST_APPLIED] = HIDDEN
    return out


def _tail(value: Any) -> Any:
    """Long texts (logs) cut to their newest lines."""
    if isinstance(value, str) and value.count("\n") >= LINES:
        lines = value.rstrip("\n").split("\n")
        return f"[{len(lines) - LINES} earlier lines left out]\n" + "\n".join(lines[-LINES:])
    if isinstance(value, list):
        return [_tail(v) for v in value]
    if isinstance(value, dict):  # a YAML to edit is never tailed: the head holds kind and version
        return {k: v if k == "yaml" else _tail(v) for k, v in value.items()}
    return value


def _pick(row: Any, keep: list[str]) -> Any:
    if not isinstance(row, dict):
        return row
    out: dict = {}
    for path in keep:
        here, parts = row, path.split(".")
        for part in parts:
            here = here.get(part) if isinstance(here, dict) else None
        if here is None:
            continue
        place = out
        for part in parts[:-1]:
            place = place.setdefault(part, {})
        place[parts[-1]] = here
    return out


def shape(answer: Any, how: dict) -> dict:
    """The answer cut as the pack says, with what it could see: `complete`, or the gaps."""
    keep, limit = how["keep"], how["limit"]
    rows = answer.get(how["items"]) if how.get("items") and isinstance(answer, dict) else answer
    gaps = answer.get(how["coverage"]) if how.get("coverage") and isinstance(answer, dict) else []
    gaps = gaps if isinstance(gaps, list) else []
    out: dict = {}
    if isinstance(rows, list):
        # keep naming the list itself means whole rows, and the other names are read beside it
        whole = how.get("items") in keep
        out["items"] = rows[:limit] if whole else [_pick(r, keep) for r in rows[:limit]]
        if len(rows) > limit:
            out["shown"] = f"{limit} of {len(rows)}"
        beside = [k for k in keep if k not in (how.get("items"), how.get("coverage"))]
        if whole and (rest := _pick(answer, beside)):
            out["item"] = rest
    else:
        out["item"] = _pick(rows, keep)
    out["coverage"] = {"complete": not gaps, "gaps": gaps[:GAPS]} if gaps else {"complete": True}
    return out


def _dump(value: Any) -> str:
    # every "<" escaped, so nothing inside can close the block or open a new one
    return json.dumps(value, ensure_ascii=False, default=str).replace("<", "\\u003c")


def wrap(source: str, read_at: str, value: Any) -> str:
    """One data block for the prompt, masked, at most `RESULT_CHARS`."""
    value = _tail(mask(value))
    body = _dump(value)
    while len(body) > RESULT_CHARS and isinstance(value, dict) and len(value.get("items", ())) > 1:
        items = value["items"][: len(value["items"]) // 2]
        value = {**value, "items": items, "shown": f"{len(items)} (cut to fit)"}
        body = _dump(value)
    if len(body) > RESULT_CHARS and '"yaml":' in body:  # half a manifest would edit as removals
        return _block(
            source,
            read_at,
            _dump({"error": "This object is too large to edit here; open it in the console."}),
        )
    if len(body) > RESULT_CHARS:
        # the gaps and `shown` stay: a cut answer must not look complete
        small = {
            k: value[k] for k in ("coverage", "shown") if isinstance(value, dict) and k in value
        }
        room = RESULT_CHARS - len(_dump(small)) - 100
        body = _dump({"cut": body[: max(room, 0)], **small, "note": "The answer was cut to fit."})
    return _block(source, read_at, body)


def _block(source: str, read_at: str, body: str) -> str:
    return f'<data source="{_dump(source)[1:-1]}" read_at="{read_at}">\n{body}\n</data>'
