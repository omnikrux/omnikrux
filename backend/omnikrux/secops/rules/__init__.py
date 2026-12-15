"""Security checks for pipeline files and Dockerfiles. Pure functions: no network, no database."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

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


def scan(files: Mapping[str, str], facts: RepoFacts) -> list[Hit]:
    out: list[Hit] = []
    for path in sorted(files):
        fn = _rule(path)
        if fn:
            out += fn(path, files[path], facts)
    return out
