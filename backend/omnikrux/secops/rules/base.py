"""Shapes, registry and small helpers shared by every check module. Pure: no network, no database."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

Severity = Literal["critical", "high", "medium", "low"]


@dataclass(frozen=True)
class Edit:
    path: str
    old: str  # exact text that occurs exactly once in the file; "" means create the file with `new`
    new: str


@dataclass(frozen=True)
class Hit:
    check: str
    severity: Severity
    path: str
    line: int | None
    title: str
    why: str
    evidence: str
    edits: tuple[Edit, ...] = ()
    steps: str = ""
    place: str = ""  # for findings with no file: "Branch protection on main"
    target: dict | None = None  # image and code findings: what they are about (S3)


@dataclass(frozen=True)
class Check:
    id: str
    area: Literal[
        "cicd",
        "dockerfile",
        "platform",
        "identity",
        "runs",
        "images",
        "code",
        "clusters",
        "exposure",
        "siem",
        "detections",
    ]
    system: Literal["github", "gitlab", "azure", "jenkins", "docker", "any"]
    title: str
    severity: Severity


@dataclass(frozen=True)
class RepoFacts:
    public: bool
    default_branch: str
    paths: frozenset[str]


CHECKS: dict[str, Check] = {}


def register(
    system: str, rows: Sequence[tuple[str, Severity, str]], area: str | None = None
) -> None:
    area = area or ("dockerfile" if system == "docker" else "cicd")
    for cid, severity, title in rows:
        CHECKS[cid] = Check(cid, area, system, title, severity)  # type: ignore[arg-type]


class EditFailed(Exception):
    pass


def apply_edits(text: str, edits: Sequence[Edit]) -> str:
    for e in edits:
        if e.old == "":
            if text:
                raise EditFailed(f"{e.path}: file already exists")
            text = e.new
        elif text.count(e.old) != 1:
            raise EditFailed(f"{e.path}: the text to change is not there exactly once")
        else:
            text = text.replace(e.old, e.new, 1)
    return text


_KEY = r"(?:password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|access[_-]?key|credential)"
_ASSIGN = re.compile(
    rf"(?i)({_KEY}[\w.-]{{0,100}}[\"']?\s*[:=]\s*)(?![\"']?\$)"
    # an unclosed quote hides the line, and so does a `\"`: it may be an escape or a path's end
    r"(?:\"(?:[^\"\\\n]|\\[^\"\n])*(?:\\\".*|\"?)|'[^'\n]*'?|[^\s\"']{4,})"
)
# a YAML block (`password: |`): every line as deep as its first one, a diff marker included
_BLOCK = re.compile(
    rf"(?i)({_KEY}[\w.-]{{0,100}}[\"']?[ \t]*:[ \t]*)[|>][+\d-]{{0,2}}[ \t]*(?:#.*)?\r?\n"
    r"(?:[+-]?[ \t]*\r?\n)*(?P<p>[+ -]?)(?P<i>[ \t]+)\S.*"
    r"(?:\r?\n(?:(?P=p)(?P=i).*|[+-]?[ \t]*(?=\r?\n|\Z)))*"  # blank lines stay in the block
)
_PAIR = re.compile(  # Kubernetes: `- name: DB_PASSWORD` with the value on the next line
    rf"(?i)(\bname:[ \t]*[\"']?[\w.-]{{0,200}}?{_KEY}[\w.-]{{0,100}}[\"']?[ \t]*\r?\n[ \t+-]*value:[ \t]*)(?![\"']?\$)(\S.*)"
)
_TOKENS = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[\w-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"(?:(?!-----BEGIN)[\s\S])*?(?:-----END [A-Z ]*PRIVATE KEY-----|(?=-----BEGIN)|\Z)|(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"
)


def mask(text: str) -> str:
    # key blocks go first: the assignment pattern would eat their first line
    text = _PAIR.sub(r"\1***", _TOKENS.sub("***", text))
    return _ASSIGN.sub(r"\1***", _BLOCK.sub(r"\1***", text))


def hit(
    cid: str,
    path: str,
    idx: int | None,
    why: str,
    evidence: str,
    edits: Sequence[Edit | None] = (),
    steps: str = "",
    place: str = "",
) -> Hit:
    """`idx` is the 0-based line index; the Hit carries the 1-based line. Failed edits (None) fall
    back to the written steps."""
    c = CHECKS[cid]
    good = tuple(e for e in edits if e)
    return Hit(
        cid,
        c.severity,
        path,
        None if idx is None else idx + 1,
        c.title,
        why,
        mask(evidence.strip())[:300],
        good,
        "" if good else steps,
        place,
    )


@lru_cache(maxsize=1)  # one file asks for many edits: split it once
def _split(text: str) -> tuple[str, ...]:
    return tuple(text.split("\n"))


def repl(path: str, text: str, idx: int, new: str) -> Edit | None:
    """Replace line `idx` by `new` (may hold several lines) with just enough neighbouring lines in
    `old` that it occurs exactly once. None when no such window exists."""
    lines = _split(text)
    cr = "\r" if lines[idx].endswith("\r") else ""
    new_lines = [x + cr for x in new.split("\n")]
    # no window can be unique when the widest one is not: asked once, not 50 times
    lo = max(0, idx - 49)
    wide = "\n".join(lines[lo : lo + 50])
    if text.find(wide, text.find(wide) + 1) >= 0:
        return None
    a = b = idx
    while b - a < 50:  # a wider window costs too much in a file of equal blocks: no edit then
        old = "\n".join(lines[a : b + 1])
        first = text.find(old)
        if text.find(old, first + 1) < 0:  # stops at a second copy, `count` would read it all
            out = [*lines[a:idx], *new_lines, *lines[idx + 1 : b + 1]]
            return Edit(path, old, "\n".join(out))
        if a > 0:
            a -= 1
        elif b < len(lines) - 1:
            b += 1
        else:
            break
    return None


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def body_lines(lines: Sequence[str], keys: str) -> Iterator[tuple[int, str]]:
    """Content lines of YAML keys like `run:` / `script:` (inline value or the indented block).
    Each once: under nested keys a line would else be checked once for each."""
    return iter(dict.fromkeys(_body_lines(lines, keys)))


def _body_lines(lines: Sequence[str], keys: str) -> Iterator[tuple[int, str]]:
    rx = re.compile(rf"^(\s*(?:-\s+)?)(?:{keys}):\s*(.*)$")
    for i, line in enumerate(lines):
        m = rx.match(line)
        if not m:
            continue
        col = len(m[1])
        if m[2].strip() and not re.match(r"^[|>][+-]?\d*\s*(#.*)?$", m[2].strip()):
            yield i, m[2]
        for j in range(i + 1, len(lines)):
            nxt = lines[j]
            if not nxt.strip():
                continue
            ind = indent(nxt)
            if ind > col or (ind == col and nxt.lstrip().startswith("- ") and not m[1].strip()):
                yield j, nxt
            else:
                break


def find(lines: Sequence[str], pattern: str, start: int = 0) -> int | None:
    rx = re.compile(pattern)
    for i in range(start, len(lines)):
        if rx.search(lines[i]):
            return i
    return None


def block_end(lines: Sequence[str], head: int) -> int:
    """Index of the last line of the YAML block whose header is at `head`."""
    col = indent(lines[head])
    end = head
    for j in range(head + 1, len(lines)):
        if lines[j].strip() and not lines[j].lstrip().startswith("#"):
            if indent(lines[j]) <= col:
                break
            end = j
    return end


_TO_SHELL = re.compile(r"\|\s*(?:sudo\s+(?:-\S+\s+){0,20})?(?:ba|z|da)?sh\b")
_FETCH = re.compile(r"\b(?:curl|wget)\b")
_FROM_FETCH = re.compile(r"\b(?:ba|z)?sh\s+<\(\s*(?:curl|wget)\b")


def curl_pipe(text: str) -> bool:
    """A download piped into a shell. Each part between pipes is read once: one pattern for the
    whole line takes quadratic time, and a Dockerfile RUN joins many lines."""
    for m in _TO_SHELL.finditer(text):
        start = max(text.rfind("|", 0, m.start()), text.rfind("\n", 0, m.start())) + 1
        if _FETCH.search(text, start, m.start()):
            return True
    return _FROM_FETCH.search(text) is not None


_ECHO = re.compile(
    r"(?i)\b(?:echo|printf|Write-Host|Write-Output)\b(?P<rest>.*?)"
    r"(?:secrets\.|\$[{(]*[\w.]*(?:secret|token|password|passwd|api_?key|private_?key|credential))"
)


def echoes_secret(line: str) -> bool:
    m = _ECHO.search(line)
    if not m or "::add-mask::" in line:
        return False
    return not re.search(r"[|>]\s*\S", line[m.end() :]) and "|" not in m["rest"]


def untagged_image(ref: str) -> bool:
    """True for `name` and `name:latest` (no digest); variables are not judged."""
    ref = ref.strip("'\"")
    if "@sha256:" in ref or "$" in ref or "{{" in ref or not ref:
        return False
    tag = ref.rsplit("/", 1)[-1].partition(":")[2]
    return tag in ("", "latest")


def script_hits(
    prefix: str,
    path: str,
    lines: Sequence[str],
    keys: str,
    where: str,
) -> list[Hit]:
    """curl-pipe-shell and secret-echoed over the script lines of one pipeline system."""
    out: list[Hit] = []
    for i, content in body_lines(lines, keys):
        if curl_pipe(content):
            out.append(
                hit(
                    f"{prefix}.curl-pipe-shell",
                    path,
                    i,
                    "Running a downloaded script straight in a shell runs whatever the server "
                    "sends that day, with the rights of this job.",
                    content,
                    steps=f"Download the script in a step of its own ({where}), check its "
                    "checksum or signature, then run the file. Better: use a pinned release.",
                )
            )
        if echoes_secret(content):
            out.append(
                hit(
                    f"{prefix}.secret-echoed",
                    path,
                    i,
                    "A secret printed to the log can be read by everyone who can open the run, "
                    "and logs are often kept for months.",
                    content,
                    steps="Remove this line. If you need to check that the value is set, test "
                    "for it without printing it.",
                )
            )
    return out
