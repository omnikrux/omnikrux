"""A platform behind S1c's shape, with repos held in memory, and a few stand-in checks."""

import asyncio
import re
import sqlite3
from dataclasses import dataclass, field

from omnikrux.secops import rules
from omnikrux.secops.facts import BranchRules, OrgSettings, RepoSettings, Run
from omnikrux.secops.platforms import FixPr, PlatformError, Repo

TOKEN = "ghp_tokenTOKENtoken0123456789"


@dataclass
class FakePlatform:
    kind: str = "github"
    files: dict[str, dict[str, str]] = field(default_factory=dict)  # repo name to its files
    writable: bool = True
    raise_on_tree: dict[str, PlatformError] = field(default_factory=dict)  # once per repo
    states: dict[str, str] = field(default_factory=dict)  # PR number to its state
    tokens: list[str] = field(default_factory=list)
    trees: list[str] = field(default_factory=list)
    opened: list[dict] = field(default_factory=list)
    events: list[str] | None = None
    head: str = "abc123"
    branch_rules: dict[str, BranchRules] = field(default_factory=dict)  # repo name to its rules
    missing: dict[str, dict[str, str]] = field(default_factory=dict)  # repo name to its missing
    org_list: list[OrgSettings] = field(default_factory=list)
    run_list: dict[str, list[Run]] = field(default_factory=dict)  # repo name to its runs
    run_error: dict[str, PlatformError] = field(default_factory=dict)
    run_calls: list[tuple[str, object]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # repos the token may not read today
    raise_always: dict[str, Exception] = field(default_factory=dict)  # repo name to its error

    def make(self, kind, token, base_url=None):
        self.tokens.append(token)
        return self

    def repo(self, name: str) -> Repo:
        return Repo(id=f"id-{name}", full_name=name, default_branch="main", head=self.head,
                    public=False, archived=False, url=f"https://example.test/{name}")  # fmt: skip

    async def repos(self) -> list[Repo]:
        return [self.repo(n) for n in self.files if n not in self.skipped]

    async def tree(self, repo: Repo) -> list[str]:
        self.trees.append(repo.full_name)
        if (always := self.raise_always.get(repo.full_name)) is not None:
            raise always
        if (exc := self.raise_on_tree.pop(repo.full_name, None)) is not None:
            raise exc
        return [*self.files[repo.full_name], "CODEOWNERS"]  # listed, never read: no owner finding

    async def read(self, repo: Repo, path: str) -> str | None:
        return self.files[repo.full_name].get(path)

    async def can_write(self, repo: Repo) -> bool:
        return self.writable

    async def open_fix(self, repo, branch, title, body, files) -> FixPr:
        if self.events is not None:
            self.events.append("platform:open_fix")
        self.opened.append({"repo": repo, "branch": branch, "title": title, "body": body,
                            "files": dict(files)})  # fmt: skip
        number = str(len(self.opened))
        self.states[number] = "open"
        return FixPr(number, f"https://example.test/{repo.full_name}/pull/{number}")

    async def fix_state(self, repo, number):
        if self.states[number] == "not_found":
            raise PlatformError("not_found", "no such pull request")
        return self.states[number]

    async def settings(self, repo: Repo) -> RepoSettings:
        branch = self.branch_rules.get(repo.full_name, BranchRules("main"))
        return RepoSettings(repo.id, branch, missing=self.missing.get(repo.full_name, {}))

    async def orgs(self) -> list[OrgSettings]:
        return self.org_list

    async def runs(self, repo: Repo, since):
        self.run_calls.append((repo.full_name, since))
        for run in self.run_list.get(repo.full_name, []):
            if run.created > since:
                yield run
        if (exc := self.run_error.pop(repo.full_name, None)) is not None:
            raise exc

    async def aclose(self) -> None:
        pass


CHECKS = {
    "docker.latest": rules.Check("docker.latest", "dockerfile", "docker", "Image uses latest", "high"),
    "gha.secret": rules.Check("gha.secret", "cicd", "github", "Password in workflow", "critical"),
}  # fmt: skip
CHECKS |= {k: v for k, v in rules.CHECKS.items() if v.area in ("platform", "identity", "runs")}


def wanted(path: str) -> bool:
    return path.endswith("Dockerfile") or path.startswith(".github/workflows/")


def scan(files, facts) -> list[rules.Hit]:
    hits = []
    for path, text in files.items():
        for number, line in enumerate(text.splitlines(), 1):
            if re.fullmatch(r"FROM \w+:latest", line):
                fix = (rules.Edit(path, line, line.replace(":latest", ":22")),)
                hits.append(rules.Hit("docker.latest", "high", path, number, "Image uses latest",
                                      "A moving tag changes under you.", line, fix))  # fmt: skip
            if "PASSWORD=" in line:
                hits.append(rules.Hit("gha.secret", "critical", path, number,
                                      "Password in workflow", "Anyone with read access sees it.",
                                      "PASSWORD=***", (), "Move it to a secret."))  # fmt: skip
    return hits


def can_write(state) -> bool:
    """Whether another writer could start right now: nobody holds Security's database lock."""
    db = sqlite3.connect(state.sessionmaker.kw["bind"].url.database, timeout=0)
    try:
        db.execute("BEGIN IMMEDIATE")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        db.close()


async def writable_soon(state) -> bool:
    """can_write, riding out another task's short write. The caller's own write would never end."""
    for _ in range(40):
        if can_write(state):
            return True
        await asyncio.sleep(0.05)
    return False


class FakeTools:
    """Trivy and cosign stand-ins: a fresh database, no code hits, and no network."""

    def __init__(self, state):
        self.state = state
        self.writable: list[bool] = []  # can_write, per slow call
        self.hits: list = []
        self.sbom = b'{"components": []}'
        self.refreshed = 0
        self.error = None  # a ToolError raised by refresh_db
        self.age = None  # None means a minute old
        self.dry_results: list = []  # PolicyResult rows
        self.dry_error = None  # a ToolError
        self.scan_fs_error = None  # a ToolError raised by scan_fs
        self.calls = 0  # scan_fs calls
        self.dry_folders: list[tuple] = []  # (folder, its files while it existed)

    def db_age(self, cache):
        from datetime import timedelta

        return self.age or self.state.clock() - timedelta(minutes=1)

    async def refresh_db(self, cache):
        self.refreshed += 1
        if self.error:
            raise self.error

    async def dry_run(self, policies, resources):
        names = sorted(p.name for p in resources.rglob("*") if p.is_file())
        self.dry_folders.append((resources, names, policies.name))
        if self.dry_error:
            raise self.dry_error
        return list(self.dry_results)

    async def scan_fs(self, folder, cache):
        self.calls += 1
        if self.scan_fs_error:
            raise self.scan_fs_error
        return list(self.hits), self.sbom

    async def scan_image(self, ref, cache, auth):
        raise AssertionError("no image scan expected")

    async def verify(self, ref, keys, identities, auth):
        from omnikrux.secops.imagefacts import Signature

        self.writable.append(await writable_soon(self.state))
        return Signature("unsigned")


async def no_download(url: str, cap: int) -> bytes:
    """The exploit lists are not on the network in tests unless a test serves them."""
    from omnikrux.secops import exploits

    raise exploits.Failed("no network in tests")
