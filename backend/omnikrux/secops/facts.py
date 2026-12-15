"""Facts Security reads from code platforms beyond files. Shared by platforms and rules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

RunStatus = Literal["success", "failure", "cancelled", "skipped"]


@dataclass(frozen=True)
class BranchRules:
    branch: str
    protected: bool | None = None
    required_reviews: int | None = None  # approvals needed, 0 when none
    code_owner_reviews: bool | None = None
    dismiss_stale_reviews: bool | None = None
    required_checks: tuple[str, ...] | None = None
    admins_bypass: bool | None = None
    force_push: bool | None = None
    deletions: bool | None = None


@dataclass(frozen=True)
class Secret:
    name: str
    level: Literal["repo", "environment", "org"]
    reach: Literal["all", "protected", "selected"]  # which branches or repos can use it


@dataclass(frozen=True)
class Runner:
    name: str
    self_hosted: bool
    public_repos: bool  # public repos can use it


@dataclass(frozen=True)
class Key:
    title: str
    kind: Literal["deploy_key", "access_token"]
    write: bool
    created: datetime | None


@dataclass(frozen=True)
class Member:
    login: str
    role: Literal["owner", "admin", "write", "read"]
    outside: bool = False  # outside collaborator, not an org member
    mfa: bool | None = None


@dataclass(frozen=True)
class App:
    name: str
    all_repos: bool
    write_scopes: tuple[str, ...]  # scopes with write or admin


@dataclass(frozen=True)
class RepoSettings:
    repo_id: str
    branch: BranchRules
    fork_approval: Literal["all", "first_time", "none"] | None = (
        None  # who needs approval before fork PR pipelines run
    )
    token_write_default: bool | None = None  # the pipeline token can write by default
    secrets: tuple[Secret, ...] | None = None
    runners: tuple[Runner, ...] | None = None
    keys: tuple[Key, ...] | None = None
    collaborators: tuple[Member, ...] | None = None
    missing: Mapping[str, str] = field(default_factory=dict)  # field name -> right the token needs


@dataclass(frozen=True)
class OrgSettings:
    name: str
    members: tuple[Member, ...] | None = None
    apps: tuple[App, ...] | None = None
    keys: tuple[Key, ...] | None = None
    missing: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Step:
    name: str
    seconds: float


@dataclass(frozen=True)
class Job:
    name: str
    status: RunStatus
    queued: datetime | None
    started: datetime | None
    finished: datetime | None
    steps: tuple[Step, ...] = ()


@dataclass(frozen=True)
class Run:
    id: str
    pipeline: str  # workflow file path (GitHub), ".gitlab-ci.yml" (GitLab), definition name (Azure)
    commit: str
    branch: str
    event: str  # push, pull_request, schedule, manual and so on
    status: RunStatus
    created: datetime
    finished: datetime | None
    jobs: tuple[Job, ...] = ()
