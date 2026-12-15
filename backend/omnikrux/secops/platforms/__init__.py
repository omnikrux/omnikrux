"""Code platform clients (GitHub, GitLab, Azure DevOps) behind one small shape.

The token goes only in the auth header: never in a URL, a log line, an exception message or a repr.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from ..facts import OrgSettings, RepoSettings, Run

Kind = Literal["github", "gitlab", "azure"]
ErrorCode = Literal["auth", "forbidden", "not_found", "rate_limited", "unreachable", "conflict"]


@dataclass(frozen=True)
class Repo:
    id: str  # the platform's stable id
    full_name: str  # "org/name", "group/sub/name", "org/project/name"
    default_branch: str
    head: str  # commit sha of the default branch ("" for an empty repo)
    public: bool
    archived: bool
    url: str  # web address


@dataclass(frozen=True)
class FixPr:
    number: str
    url: str


class PlatformError(Exception):
    """Only our own short text: never a response body, a URL or the token."""

    def __init__(self, code: ErrorCode, message: str = "", retry_after: float | None = None):
        super().__init__(message or code)
        self.code: ErrorCode = code
        self.retry_after = retry_after


class Platform(Protocol):
    kind: Kind

    async def repos(self) -> list[Repo]: ...
    async def tree(self, repo: Repo) -> list[str]: ...
    async def read(
        self, repo: Repo, path: str
    ) -> str | None: ...  # None when missing, binary or over 1 MB
    async def can_write(self, repo: Repo) -> bool: ...
    async def open_fix(
        self, repo: Repo, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> FixPr: ...  # on top of repo.head; "conflict" if the branch exists
    async def fix_state(self, repo: Repo, number: str) -> Literal["open", "merged", "closed"]: ...
    async def settings(
        self, repo: Repo
    ) -> RepoSettings: ...  # unreadable parts go to missing, never raise forbidden
    async def orgs(
        self,
    ) -> list[OrgSettings]: ...  # GitHub orgs, GitLab top groups, the Azure organization
    def runs(
        self, repo: Repo, since: datetime
    ) -> AsyncIterator[
        Run
    ]: ...  # finished runs after since, newest first, page by page; may raise rate_limited part way
    async def aclose(self) -> None: ...


def make_platform(kind: Kind, token: str, base_url: str | None = None) -> Platform:
    if not token:
        raise ValueError("a token is needed")
    if kind == "github":
        from .github import GitHub

        return GitHub(token, base_url)
    if kind == "gitlab":
        from .gitlab import GitLab

        return GitLab(token, base_url)
    if kind == "azure":
        from .azure import AzureDevOps

        return AzureDevOps(token, base_url)
    raise ValueError(f"unknown platform {kind!r}")
