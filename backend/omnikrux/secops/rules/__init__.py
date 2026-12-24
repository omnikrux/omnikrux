"""Security checks for pipeline files and Dockerfiles. Pure functions: no network, no database."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import replace

from omnikrux.secops import yamlread

from . import azure, docker, github, gitlab, jenkins
from . import clusters as clusters  # registers the cluster checks
from . import exposure as exposure  # registers the exposure checks
from . import identity as identity  # registers the identity checks
from . import imagecode as imagecode  # registers the image and code checks
from . import siem as siem  # registers the SIEM checks
from .base import (
    CHECKS,
    Check,
    Edit,
    EditFailed,
    Hit,
    RepoFacts,
    Severity,
    apply_edits,
)
from .history import check_history, stats
from .platform import check_org, check_repo_settings

__all__ = [
    "CHECKS",
    "MAX_LINE",
    "Check",
    "Edit",
    "EditFailed",
    "Hit",
    "RepoFacts",
    "Severity",
    "apply_edits",
    "check_history",
    "check_org",
    "check_repo_settings",
    "long_lines",
    "odd_yaml",
    "scan",
    "stats",
    "wanted",
]

_Scan = Callable[[str, str, RepoFacts], list[Hit]]
_RULES: tuple[tuple[re.Pattern[str], _Scan], ...] = tuple(
    (re.compile(rx), fn)
    for rx, fn in (
        (r"(?:.*/)?\.github/workflows/[^/]+\.ya?ml|(?:.*/)?action\.ya?ml", github.scan_file),
        (
            r"(?:.*/)?(?:\.gitlab-ci\.ya?ml|[^/]*\.gitlab-ci\.ya?ml|\.gitlab/.+\.ya?ml)",
            gitlab.scan_file,
        ),
        (
            r"(?:.*/)?azure-pipelines[^/]*\.ya?ml|(?:.*/)?\.(?:azure-pipelines|azuredevops)/.+\.ya?ml",
            azure.scan_file,
        ),
        (r"(?:.*/)?(?:Jenkinsfile(?:\.[^/]+)?|[^/]+\.jenkinsfile)", jenkins.scan_file),
        (
            r"(?:.*/)?(?:Dockerfile(?:\.(?!(?:md|txt|rst|orig|bak|json|ya?ml)$)[^/]+)?|[^/]+\.Dockerfile|Containerfile)",
            docker.scan_file,
        ),
    )
)


_CODEOWNERS = re.compile(r"(?:CODEOWNERS|\.github/CODEOWNERS|docs/CODEOWNERS|\.gitlab/CODEOWNERS)")


def _rule(path: str) -> _Scan | None:
    p = path.replace("\\", "/")
    return next((fn for rx, fn in _RULES if rx.fullmatch(p)), None)


def wanted(path: str) -> bool:
    """Files the scanner must read."""
    return _rule(path) is not None or _CODEOWNERS.fullmatch(path.replace("\\", "/")) is not None


# the line patterns take quadratic time, so a longer line is never given to them
MAX_LINE = 2000


def long_lines(files: Mapping[str, str]) -> dict[str, list[int]]:
    """The lines (counted from 1) that `scan` leaves out, by file."""
    found = {
        path: [i + 1 for i, x in enumerate(text.split("\n")) if len(x.rstrip("\r")) > MAX_LINE]
        for path, text in files.items()
        if _rule(path)
    }
    return {path: lines for path, lines in found.items() if lines}


def odd_yaml(files: Mapping[str, str]) -> list[str]:
    """The YAML files that are not loaded: they grow too much once their aliases are written out."""
    return sorted(
        p for p, t in files.items() if p.endswith((".yml", ".yaml")) and yamlread.too_much(t)
    )


_KEEP_OP = re.compile(r"(?i)\s*(?:RUN|ENV|ARG|FROM|COPY|ADD)\s")
_NO_FIX = "No ready fix: a line of this file is too long to check. Shorten it and scan again."


def _emptied(line: str, dockerfile: bool) -> str:
    cr = "\r" if line.endswith("\r") else ""
    if len(line) - len(cr) <= MAX_LINE:
        return line
    if not dockerfile:
        return cr
    # an empty line would end a RUN: keep what holds the instruction together
    if line.lstrip().startswith("#"):
        return "#" + cr
    op = _KEEP_OP.match(line)
    return (op[0] if op else "") + ("\\" if line.rstrip().endswith("\\") else "") + cr


def scan(files: Mapping[str, str], facts: RepoFacts) -> list[Hit]:
    out: list[Hit] = []
    for path in sorted(files):
        fn = _rule(path)
        if not fn:
            continue
        text = files[path]
        docks = fn is docker.scan_file
        cut = "\n".join(_emptied(x, docks) for x in text.split("\n"))
        hits = fn(path, cut, facts)
        if cut != text:  # an edit made from the cut text can break the real file
            hits = [replace(h, edits=(), steps=h.steps or _NO_FIX) if h.edits else h for h in hits]
        out += hits
    return out
