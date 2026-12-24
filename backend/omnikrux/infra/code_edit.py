"""Code and Interactive modes (L24): an environment's written files, and an edit of them or of
one block's fields, made as a plan. Nothing changes the stored code until that plan is applied
(engine/runs.py then makes its files the code); cancelling the plan drops the edit. An edit
rewrites only the lines it changes, then `tofu fmt` lines them up; no secret lands in code."""

import re
from collections import Counter
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from omnikrux.infra import history
from omnikrux.infra.codegen import hcl
from omnikrux.infra.codegen.check import secret_name
from omnikrux.infra.codegen.imported import _ATTR, _HEAD, _HEREDOC, name_of, unquote
from omnikrux.infra.codify import leaked
from omnikrux.infra.engine.runs import Busy, sensitive_variables
from omnikrux.infra.engine.tofu import (
    ESCAPED_LABEL,
    FILE_ARGS,
    FILE_TYPES,
    GLUED,
    PROVIDER_FUNCTION,
    READS,
    Run,
    TofuFailed,
    file_blocks,
    found_lines,
    settings,
    strip_comments,
)
from omnikrux.infra.environments import (
    RUN_GOING,
    draft_of,
    environment_or_404,
    make_plan,
    of_state,
    plan_out,
    version_of,
)
from omnikrux.infra.models import Environment, History, Plan, SplitMember
from omnikrux.infra.routes import Session, fail, iso
from omnikrux.security.identity import require

router = APIRouter()

FILE = re.compile(r"[A-Za-z0-9_-]{1,60}\.tf")
MAX_FILES = 100
MAX_CODE = 2 * 1024 * 1024
MAX_VALUE = 64 * 1024
CHANGED = "The code changed since you opened it. Reload it and make the edit again."
DESIGN = "Built in OmniKrux: edit it in the form."
SECRET = ("A secret can't be written into the code. Name a variable instead (var.<name>) and give "
          "its value as a secret variable: OmniKrux keeps it encrypted, never in the code.")  # fmt: skip
EXPRESSION = "Written as an expression. Change it in Code mode."
NESTED = "A nested block. Change it in Code mode."
HIDDEN = "A secret: it is set through a secret variable, never in the code."
UNREADABLE = "OmniKrux can't read this block field by field. Change it in Code mode."
NOT_ALLOWED = ("This code runs commands, reads files from the OmniKrux server or sets up providers, "
               "modules or a backend of its own. OmniKrux plans written code only with the "
               "resources and data of its clouds.")  # fmt: skip
DROP = object()  # a field to take out of the block

_NESTED = re.compile(r'( *)([\w-]+)((?: "[^"]*")*) \{(\})?')
# `key = "value"` anywhere on a line, the key bare or quoted: where a literal secret would sit
_SECRET_PAIR = re.compile(r'("?)([\w.-]+)\1\s*[=:]\s*"((?:[^"\\]|\\.)*)"')
_TEMPLATE = re.compile(r"(?<!\$)\$\{|(?<!%)%\{")
_STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][+-]?\d+)?")
_WORD = re.compile(r"[A-Za-z_][\w-]*")
_VAR = re.compile(r"\bvar\.([\w-]+)")
# What runs at plan time on the OmniKrux server or hands it to someone else's code: commands,
# local files, other providers and modules, a backend. shortcut: a deny list misses what it
# doesn't name, upgrade to an allow list of resource types when Code mode outgrows the clouds' own
_RISKY = re.compile(
    r'(?:^|\*/)[ \t\r]*(?:provisioner|provider|module)(?:\s+|\s*(?="))(?:"[^"\n]*"|[\w-]+)|(?:^|\*/)[ \t\r]*terraform\s*\{'
    r'|(?:^|\*/)[ \t\r]*(?:data|resource)(?:\s+|\s*(?="))"?(?:external\b|http\b|local_\w*|null_\w*|archive_\w*'
    r'|terraform_\w*)"?'
    r'|(?:^|\*/)[ \t\r]*(?:ovf_deploy\b|dynamic\s*"?ovf_deploy\b)'
    rf"|\b(?:{READS}|nonsensitive)\s*\([^)\n]*"
    # with the path: a new one is new
    rf"|(?:^|\{{|\*/)[ \t\r]*(?:source|source_dir|source_file|filename|{FILE_ARGS})\s*=.*",
    re.MULTILINE,
)


# what points a resource somewhere else inside the login, or brings another one into the state
_REACH = re.compile(
    r"(?:^|\{|\*/)[ \t\r]*(?:import\s*(?:\{|/\*|//|#)"
    r"|(?:project|compartment_id|account_id)[ \t]*(?:=|/\*|//|#).*)",
    re.MULTILINE,
)


# ---------------------------------------------------------------- reading blocks


@dataclass
class Item:
    """One top-level argument (lines `start` to `end`, end excluded) or nested block of a block.
    `value` is the argument's text after `=`, all its lines; None for a nested block."""

    name: str
    start: int
    end: int
    value: str | None


@dataclass
class Block:
    file: str
    type: str
    name: str
    start: int  # the head line
    end: int  # the closing brace
    items: list[Item] | None  # None: a line OmniKrux can't read field by field

    @property
    def address(self) -> str:
        return f"{self.type}.{self.name}"


def blocks(file: str, text: str) -> list[Block]:
    """The `resource` blocks of one file as OpenTofu lays it out (fmt): two spaces a level, the
    closing brace alone at the start of a line."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        head = _HEAD.fullmatch(lines[i])
        if head:
            end = _end(lines, i + 1)
            try:
                items = _items(lines, i + 1, end)
            except ValueError:
                items = None
            out.append(Block(file, head.group(1), head.group(2), i, end, items))
            i = end
        i += 1
    return out


def _end(lines: list[str], i: int) -> int:
    marker = None
    while i < len(lines):
        line = lines[i].rstrip()
        if marker is not None:
            marker = None if line.strip() == marker else marker
        elif heredoc := _HEREDOC.search(line):
            marker = heredoc.group(1)
        elif line == "}":
            return i
        i += 1
    raise ValueError("A block has no closing brace.")


def _items(lines: list[str], i: int, end: int) -> list[Item]:
    items = []
    while i < end:
        line = lines[i].rstrip()
        text = line.strip()
        if not text or text.startswith(("#", "//")):
            i += 1
            continue
        if len(line) - len(line.lstrip(" ")) != 2:
            raise ValueError(f"line {i + 1}")
        nested = _NESTED.fullmatch(line)
        if nested:
            close = i if nested.group(4) else next(
                (j for j in range(i + 1, end) if lines[j].rstrip() == "  }"), None
            )  # fmt: skip
            if close is None:
                raise ValueError(f"line {i + 1}")
            items.append(Item(nested.group(2), i, close + 1, None))
            i = close + 1
            continue
        attr = _ATTR.fullmatch(line)
        if attr is None:
            raise ValueError(f"line {i + 1}")
        start, i = i, i + 1
        heredoc = _HEREDOC.search(attr.group(3))
        if heredoc:
            while i < end and lines[i].strip() != heredoc.group(1):
                i += 1
            i += 1
        # a value that goes on (or a call around a heredoc) closes at the argument's own indent
        while (
            i < end
            and lines[i].strip()
            and (len(lines[i]) - len(lines[i].lstrip(" ")) > 2 or lines[i].lstrip()[0] in "]})")
        ):
            i += 1
        items.append(
            Item(attr.group(2), start, i, "\n".join([attr.group(3), *lines[start + 1 : i]]))
        )
    return items


def find(code: dict[str, str], address: str) -> Block:
    for file, text in sorted(code.items()):
        for block in blocks(file, text):
            if block.address == address:
                return block
    raise LookupError(address)


# ---------------------------------------------------------------- values


def literal(text: str):
    """An HCL literal (string, number, bool, null, list, map) to its value. ValueError for
    anything else (a reference, a function call, a template), which only Code mode edits."""
    value, at = _value(text, _skip(text, 0))
    if _skip(text, at) != len(text):
        raise ValueError("more than one value")
    return value


def _skip(text: str, at: int) -> int:
    """Past blanks and comments."""
    while True:
        while at < len(text) and text[at] in " \t\r\n":
            at += 1
        if text.startswith(("#", "//"), at):
            end = text.find("\n", at)
            at = len(text) if end < 0 else end
        elif text.startswith("/*", at):
            end = text.find("*/", at)
            at = len(text) if end < 0 else end + 2
        else:
            return at


def _value(text: str, at: int):
    head = text[at : at + 1]
    if head == '"':
        found = _STRING.match(text, at)
        if found is None or _TEMPLATE.search(found.group(1)):
            raise ValueError("a template")
        return unquote(found.group(1)), found.end()
    if head == "[":
        items, at = [], _skip(text, at + 1)
        while text[at : at + 1] != "]":
            item, at = _value(text, at)
            items.append(item)
            at = _skip(text, at)
            if text[at : at + 1] == ",":
                at = _skip(text, at + 1)
            elif text[at : at + 1] != "]":
                raise ValueError("a list")
        return items, at + 1
    if head == "{":
        out, at = {}, _skip(text, at + 1)
        while text[at : at + 1] != "}":
            key = _STRING.match(text, at) or _WORD.match(text, at)
            if key is None:
                raise ValueError("a map")
            at = _skip(text, key.end())
            if text[at : at + 1] not in ("=", ":"):
                raise ValueError("a map")
            item, at = _value(text, _skip(text, at + 1))
            out[unquote(key.group(1)) if key.group(0)[0] == '"' else key.group(0)] = item
            at = _skip(text, at)
            if text[at : at + 1] == ",":
                at = _skip(text, at + 1)
        return out, at + 1
    number = _NUMBER.match(text, at)
    if number:
        found = number.group(0)
        return (float(found) if number.group(1) or number.group(2) else int(found)), number.end()
    word = _WORD.match(text, at)
    if word and word.group(0) in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[word.group(0)], word.end()
    raise ValueError("an expression")


def kind_of(value) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "map"
    return "string"


def fits(kind: str, value) -> bool:
    return {
        "bool": isinstance(value, bool),
        "number": isinstance(value, int | float) and not isinstance(value, bool),
        "list": isinstance(value, list),
        "map": isinstance(value, dict),
        "string": isinstance(value, str),
    }[kind]


def field_of(item: Item, hidden: set[str]) -> dict:
    out = {"name": item.name, "value": None, "kind": "block", "editable": False,
           "sensitive": False, "why_not": NESTED}  # fmt: skip
    if item.value is None:
        return out
    try:
        value, editable = literal(item.value), True
    except ValueError:
        value, editable = item.value, False
    secret = (
        secret_name(item.name)
        or bool(hidden & set(_VAR.findall(item.value)))
        or (isinstance(value, dict) and any(secret_name(str(k)) for k in value))
    )
    if secret:
        return out | {"kind": kind_of(value) if editable else "string", "sensitive": True,
                      "why_not": HIDDEN}  # fmt: skip
    return out | {"value": value, "kind": kind_of(value) if editable else "string",
                  "editable": editable, "why_not": None if editable else EXPRESSION}  # fmt: skip


# ---------------------------------------------------------------- writing


def rewrite(text: str, block: Block, changes: dict) -> str:
    """Sets (or with DROP takes out) top-level arguments of one block; every other line stays as
    it is, comments included. A new argument goes after the block's last one."""
    lines = text.split("\n")
    spans = {item.name: item for item in block.items or []}
    first_nested = next((i.start for i in block.items or [] if i.value is None), block.end)
    args = [i for i in block.items or [] if i.value is not None and i.start < first_nested]
    at = args[-1].end if args else block.start + 1  # after the last argument, before the blank
    edits = []  # (start, end, new lines)
    for name, value in changes.items():
        line = [] if value is DROP else [f"  {name} = {hcl.value(value)}"]
        if name in spans:
            edits.append((spans[name].start, spans[name].end, line))
        elif line:
            edits.append((at, at, line))
    for start, end, new in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        lines[start:end] = new
    return "\n".join(lines)


def with_fields(code: dict[str, str], address: str, changes: dict, *, merge: bool = False) -> dict:
    """The code with one block's arguments changed. `merge` adds map entries to a map the block
    already holds as a literal. ValueError when the block or a value can't be edited this way."""
    try:
        block = find(code, address)
    except LookupError:
        raise ValueError(f"{address} is not in the code.") from None
    return {**code, block.file: _changed(code[block.file], block, changes, merge)}


def with_nested_map(code: dict[str, str], address: str, nested: str, changes: dict) -> dict:
    """`with_fields(merge=True)` for a map inside a block's one nested block (`settings`)."""
    try:
        block = find(code, address)
    except LookupError:
        raise ValueError(f"{address} is not in the code.") from None
    found = [i for i in block.items or [] if i.name == nested and i.value is None]
    if len(found) != 1:
        raise ValueError(f"{nested} is not written as one block.")
    lines = code[block.file].split("\n")
    start, end = found[0].start, found[0].end
    inner = [line[2:] for line in lines[start:end]]  # read like a block of its own
    last = len(inner) - 1
    one = Block(block.file, "", nested, 0, last, _items(inner, 1, last))
    new = _changed("\n".join(inner), one, changes, True)
    lines[start:end] = [f"  {line}" if line else line for line in new.split("\n")]
    return {**code, block.file: "\n".join(lines)}


def _changed(text: str, block: Block, changes: dict, merge: bool) -> str:
    if block.items is None:
        raise ValueError(UNREADABLE)
    spans = {item.name: item for item in block.items}
    for name in changes.keys() & spans.keys():  # an expression or nested block is Code mode's
        if spans[name].value is None:
            raise ValueError(NESTED)
        literal(spans[name].value)
    if merge:
        ((name, entries),) = changes.items()  # one map at a time
        item = spans.get(name)
        current = literal(item.value) if item is not None else None
        if not isinstance(current, dict):
            raise ValueError(f"{name} is not written as a map.")
        if item.end - item.start > 1 and not entries.keys() & current.keys():
            lines = text.split("\n")  # before its closing brace, comments kept
            lines[item.end - 1 : item.end - 1] = [
                f"    {hcl.quote(str(k))} = {hcl.value(v)}" for k, v in entries.items()
            ]
            return "\n".join(lines)
        changes = {name: current | entries}
    return rewrite(text, block, changes)


def with_beside(code: dict[str, str], address: str, tf_type: str, link: str, values: dict) -> dict:
    """A resource that sits beside another and names it by `link` (an S3 bucket's public access
    block): its arguments set, or the block written right after the resource it belongs to."""
    target = find(code, address)
    names = {f"{address}.id", f"{address}.{link}"}
    own = next((i.value for i in target.items or [] if i.name == link), None)
    if own is not None:  # code written from the cloud names the bucket, not its block
        names.add(own.strip())
    for file, text in sorted(code.items()):
        for block in blocks(file, text):
            if block.type != tf_type or block.items is None:
                continue
            linked = next((i.value for i in block.items if i.name == link), None)
            if linked is not None and linked.strip() in names:
                return with_fields(code, block.address, values)
    used = {b.name for f, t in code.items() for b in blocks(f, t) if b.type == tf_type}
    name = name_of(f"{target.name}_{link}_access", used)
    new = hcl.block(f'resource "{tf_type}" "{name}"', {link: hcl.Ref(f"{address}.id"), **values})
    lines = code[target.file].split("\n")
    lines[target.end + 1 : target.end + 1] = ["", *new.rstrip("\n").split("\n")]
    return {**code, target.file: "\n".join(lines)}


def accepted(code: dict[str, str], key: str, resource_type: str, field: str, cloud) -> dict:
    """Written code with one drifted field set to its value in the cloud: a top-level argument,
    one entry of a map or one item of a list written as a literal. ValueError for anything else."""
    from omnikrux.infra.engine.tofu import key_of  # the plan's key of an address

    candidates = [b for f, t in sorted(code.items()) for b in blocks(f, t)
                  if key_of(b.address) == key]  # fmt: skip
    block = next((b for b in candidates if field.startswith(b.address + ".")), None)
    if block is not None:  # a key with several blocks names the block before the field
        field = field[len(block.address) + 1 :]
    else:
        typed = [b for b in candidates if b.type == resource_type]
        if len(typed) != 1:
            raise ValueError("no single block")
        block = typed[0]
    path = re.fullmatch(r"([a-z_][a-z0-9_]*)(?:\.([^.\[\]]+)|\[(\d+)\])?", field)
    if path is None or block.items is None or not _writable(cloud):
        raise ValueError("not a plain argument")
    name, entry, index = path.groups()
    item = next((i for i in block.items if i.name == name), None)
    if item is not None and item.value is None:
        raise ValueError("a nested block")
    current = literal(item.value) if item is not None else None
    if entry is not None:
        if not isinstance(current, dict | None):
            raise ValueError("not a map")
        current = dict(current or {})
        if cloud is None:
            current.pop(entry, None)
        else:
            current[entry] = cloud
        value = current
    elif index is not None:
        if not isinstance(current, list) or int(index) >= len(current) or cloud is None:
            raise ValueError("not a list item")
        value = [*current[: int(index)], cloud, *current[int(index) + 1 :]]
    else:
        value = DROP if cloud is None else cloud
    return with_fields(code, block.address, {name: value})


def _writable(value) -> bool:
    if isinstance(value, dict):
        return all(not isinstance(v, dict | list) for v in value.values())
    if isinstance(value, list):
        return all(not isinstance(v, dict | list) for v in value)
    return True


# ---------------------------------------------------------------- checks


def risky(code: dict[str, str]) -> Counter:
    """Each construct `_RISKY` names, counted: an edit may keep what the code had, never add."""
    # raw and comment-stripped both: a string the stripper misreads cannot hide code
    found = Counter(re.sub(r"\s+", " ", m.group(0).strip()) for t in code.values()
                    for seen in (t, strip_comments(t)) for m in _RISKY.finditer(seen))  # fmt: skip
    stripped = {k: strip_comments(v) for k, v in code.items()}
    found += file_blocks(code, FILE_TYPES) + file_blocks(stripped, FILE_TYPES)
    found += Counter(settings(code) | settings(stripped))
    for pattern in (PROVIDER_FUNCTION, ESCAPED_LABEL):
        found += found_lines(code, pattern) + found_lines(stripped, pattern)
    return found + found_lines(code, GLUED)


def secret_pairs(code: dict[str, str]) -> set[tuple[str, str]]:
    """Every `name = "text"` whose name says it holds a secret and whose text is a literal."""
    found = set()
    for text in code.values():
        for line in text.split("\n"):
            for pair in _SECRET_PAIR.finditer(line):
                key, raw = pair.group(2), pair.group(3)
                if secret_name(key) and raw.strip() and not _TEMPLATE.search(raw):
                    found.add((key, raw))
    return found


async def refuse_secrets(request: Request, session, environment: Environment, files: dict):
    """422 when the edit writes a secret into the code: a literal under a secret's name, or the
    value of one of the environment's secret variables. What the code held before stays."""
    before = environment.code or {}
    values = await history.hidden(request.app.state, session, environment.id)
    added = secret_pairs(files) - secret_pairs(before)
    if added or (leaked(files, values) and not leaked(before, values)):
        raise fail(422, "secret_in_code", SECRET)


async def formatted(runs, files: dict[str, str]) -> dict[str, str]:
    """The files as `tofu fmt` lays them out; 422 `invalid_code` with the file and line it
    could not read."""
    lines: list[str] = []
    try:
        with Run(runs.tofu, runs.cache, dict(files), on_line=lines.append) as run:
            await run.fmt()
            return {name: (run.read(name) or b"").decode() for name in files}
    except TofuFailed as exc:
        if exc.code == "no_tofu":
            raise fail(503, "no_tofu", exc.message) from None
        raise invalid(*fmt_error(lines)) from None


def fmt_error(lines: list[str]) -> tuple[str | None, int | None, str]:
    """`tofu fmt -no-color` output to the first error's file, line and summary."""
    text = "\n".join(lines)
    summary = re.search(r"Error: (.+)", text)
    where = re.search(r"on (\S+\.tf) line (\d+)", text)
    message = summary.group(1).strip() if summary else "OpenTofu can't read this code."
    return (where.group(1), int(where.group(2)), message) if where else (None, None, message)


def invalid(file: str | None, line: int | None, message: str) -> HTTPException:
    return HTTPException(422, {"code": "invalid_code", "message": message, "file": file,
                               "line": line})  # fmt: skip


def _reach(code: dict[str, str]) -> Counter:
    stripped = {name: strip_comments(text) for name, text in code.items()}
    return found_lines(code, _REACH) + found_lines(stripped, _REACH)


async def plan_edit(request: Request, session, environment: Environment, files: dict,
                    kind: str, what: str) -> Plan:  # fmt: skip
    """The edited files as a plan on the Build plan screen. `what` names what changed, never a
    value: it goes to the audit and History."""
    files = await formatted(request.app.state.runs, files)
    if files == environment.code:
        raise fail(422, "no_change", "This changes nothing in the code.")
    if risky(files) - risky(environment.code or {}):
        raise fail(422, "not_allowed", NOT_ALLOWED)
    if _reach(files) - _reach(environment.code or {}):
        require(request, "infra", "operator")  # past this environment's part: the whole app's
    edit = {"kind": kind, "base": version_of(environment.code), "what": what}
    try:
        return await make_plan(request, session, environment, code=files, edit=edit)
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None


def written(environment: Environment, version: str) -> dict[str, str]:
    if not environment.code:
        raise fail(422, "not_editable", DESIGN)
    if version != version_of(environment.code):
        raise fail(409, "changed", CHANGED)
    return environment.code


# ---------------------------------------------------------------- routes


class File(BaseModel):
    name: str = Field(max_length=64)
    text: str = Field(max_length=MAX_CODE)


class CodeEdit(BaseModel):
    files: list[File] = Field(min_length=1, max_length=MAX_FILES)
    version: str = Field(max_length=64)


class FieldEdit(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    values: dict[str, object] = Field(alias="set", min_length=1, max_length=50)
    version: str = Field(max_length=64)


@router.get("/environments/{environment_id}/code")
async def get_code(environment_id: str, request: Request, session: Session) -> dict:
    environment = await environment_or_404(session, environment_id)
    if not environment.code:
        files, _ = await draft_of(request, session, environment)
        return {"files": [{"name": n, "text": t} for n, t in sorted(files.items())],
                "version": version_of(environment.code), "editable": False, "why_not": DESIGN,
                "updated_at": None}  # fmt: skip
    changed = await session.scalar(
        select(func.max(History.finished_at)).where(
            History.environment_id == environment.id,
            History.result == "done",
            History.kind.in_(("apply", "decision")),
        )
    )
    return {
        "files": [{"name": n, "text": t} for n, t in sorted(environment.code.items())],
        "version": version_of(environment.code),
        "editable": True,
        "why_not": None,
        "updated_at": iso(changed)
        if changed
        else None,  # shortcut: written by Write the code alone shows null, until a code run keeps its time
    }


@router.post("/environments/{environment_id}/code/plan", status_code=201)
async def plan_code(
    environment_id: str, body: CodeEdit, request: Request, session: Session
) -> dict:
    environment = await environment_or_404(session, environment_id)
    before = written(environment, body.version)
    files = {}
    for f in body.files:
        if not FILE.fullmatch(f.name) or f.name in files:
            raise invalid(f.name, None, "File names are letters, digits, _ and -, ending in .tf, "
                          "each once.")  # fmt: skip
        files[f.name] = f.text.replace("\r\n", "\n")
    if sum(len(t) for t in files.values()) > MAX_CODE:
        raise invalid(None, None, "The code is too large.")
    await refuse_secrets(request, session, environment, files)
    touched = sorted(n for n in files.keys() | before.keys() if files.get(n) != before.get(n))
    plan = await plan_edit(request, session, environment, files, "code",
                           f"Code edited: {', '.join(touched) or 'layout'}")  # fmt: skip
    return plan_out(plan, environment)


@router.get("/environments/{environment_id}/resources/{address}/fields")
async def get_fields(environment_id: str, address: str, request: Request, session: Session) -> dict:
    environment = await environment_or_404(session, environment_id)
    block = _block(environment, address)
    hidden = set(sensitive_variables(environment.code))
    resource_id = await session.scalar(
        of_state(environment.id, SplitMember.resource_id).where(SplitMember.address == address)
    )
    return {
        "address": address,
        "type": block.type,
        "resource_id": resource_id,
        "version": version_of(environment.code),
        "fields": [field_of(item, hidden) for item in block.items],
    }


@router.post("/environments/{environment_id}/resources/{address}/edit", status_code=201)
async def edit_fields(
    environment_id: str, address: str, body: FieldEdit, request: Request, session: Session
) -> dict:
    environment = await environment_or_404(session, environment_id)
    code = written(environment, body.version)
    block = _block(environment, address)
    hidden = set(sensitive_variables(code))
    fields = {item.name: field_of(item, hidden) for item in block.items}
    for name, value in body.values.items():
        field = fields.get(name)
        if field is None or not field["editable"]:
            why = field["why_not"] if field else "Add a new field in Code mode."
            raise fail(422, "not_editable", f"{name} can't be changed here. {why}")
        if value is None or not fits(field["kind"], value) or len(hcl.value(value)) > MAX_VALUE:
            raise fail(422, "invalid_value", f"{name} takes a {field['kind']} value.")
    files = with_fields(code, address, dict(body.values))
    await refuse_secrets(request, session, environment, files)
    plan = await plan_edit(request, session, environment, files, "field",
                           f"Field changed: {address} ({', '.join(body.values)})")  # fmt: skip
    return plan_out(plan, environment)


def _block(environment: Environment, address: str) -> Block:
    if not environment.code:
        raise fail(422, "not_editable", DESIGN)
    try:
        block = find(environment.code, address)
    except LookupError:
        raise fail(404, "not_found", "This resource is not in the environment's code.") from None
    if block.items is None:
        raise fail(422, "not_editable", UNREADABLE)
    return block
