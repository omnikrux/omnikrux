"""Stand-in with the shared shape until the real checks are merged. Not shipped."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

Severity = Literal["critical", "high", "medium", "low"]


@dataclass(frozen=True)
class Edit:
    path: str
    old: str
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


@dataclass(frozen=True)
class Check:
    id: str
    area: Literal["cicd", "dockerfile"]
    system: Literal["github", "gitlab", "azure", "jenkins", "docker"]
    title: str
    severity: Severity


@dataclass(frozen=True)
class RepoFacts:
    public: bool
    default_branch: str
    paths: frozenset[str]


CHECKS: dict[str, Check] = {}


def wanted(path: str) -> bool:
    raise NotImplementedError


def scan(files: Mapping[str, str], facts: RepoFacts) -> list[Hit]:
    raise NotImplementedError


class EditFailed(Exception):
    pass


def apply_edits(text: str, edits: Sequence[Edit]) -> str:
    for edit in edits:
        if edit.old == "":
            text = edit.new
            continue
        if len(re.findall(re.escape(edit.old), text)) != 1:
            raise EditFailed(edit.path)
        text = text.replace(edit.old, edit.new)
    return text
