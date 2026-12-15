"""Checks on platform settings and identity. Pure: a `None` field was not read, so no finding."""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from ..facts import Key, OrgSettings, RepoSettings
from .base import Hit, RepoFacts, hit, register

MAX_OWNERS = 5  # more owners than this is "too many"
OLD_KEY = timedelta(days=365)

register(
    "any",
    [
        ("plat.default-unprotected", "high", "The default branch has no protection"),
        ("plat.no-required-reviews", "medium", "Changes to the default branch need no review"),
        (
            "plat.no-required-checks",
            "medium",
            "Changes to the default branch need no passing checks",
        ),
        ("plat.force-push", "high", "Force pushes are allowed on the default branch"),
        ("plat.admins-bypass", "low", "Admins can skip the branch rules"),
        ("plat.pipeline-no-codeowners", "medium", "Nobody owns the pipeline files"),
        (
            "plat.fork-pr-no-approval",
            "high",
            "Pipelines of fork pull requests run without approval",
        ),
        ("plat.token-write-default", "medium", "The pipeline token can write by default"),
        ("plat.secret-any-branch", "high", "Secrets that any branch can reach"),
        ("plat.runner-public-repos", "high", "A self-hosted runner is open to a public repo"),
        ("plat.old-write-key", "medium", "A key with write rights is older than a year"),
        ("plat.outside-writer", "medium", "Outside collaborators can write"),
    ],
    area="platform",
)
register(
    "any",
    [
        ("id.owner-no-mfa", "critical", "Owners or admins without multi-factor sign-in"),
        ("id.member-no-mfa", "high", "Members without multi-factor sign-in"),
        ("id.too-many-owners", "medium", "Many owners"),
        ("id.broad-app", "high", "An installed app has write rights on every repo"),
        ("id.old-write-key", "medium", "A key with write rights is older than a year"),
    ],
    area="identity",
)


def _names(xs: Sequence[str], n: int = 8) -> str:
    return ", ".join(xs[:n]) + (f" and {len(xs) - n} more" if len(xs) > n else "")


def _owned(codeowners: str, path: str) -> bool:
    # shortcut: GitLab [Section] owners are not followed (a section's patterns count as unowned), gitignore style patterns read as fnmatch plus directory prefixes, not every
    # CODEOWNERS corner (negation does not exist there); upgrade if real files are misjudged.
    for line in codeowners.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) < 2:  # a pattern with no owner owns nothing
            continue
        pat = parts[0]
        anchored = pat.startswith("/")
        pat = pat.strip("/") if pat != "/" else "*"
        if parts[0] in ("*", "**"):
            return True
        if path == pat or path.startswith(pat + "/") or (not anchored and f"/{pat}/" in f"/{path}"):
            return True
        if fnmatch.fnmatchcase(path, pat) or (
            not anchored and fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pat)
        ):
            return True
    return False


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _old_keys(keys: Sequence[Key], now: datetime) -> list[str]:
    return [k.title for k in keys if k.write and k.created and now - _aware(k.created) > OLD_KEY]


def check_repo_settings(
    settings: RepoSettings, facts: RepoFacts, files: Mapping[str, str]
) -> list[Hit]:
    from . import _CODEOWNERS, _rule, docker  # late: the package imports this module

    s, b = settings, settings.branch
    out: list[Hit] = []
    where = f"Branch protection on {b.branch}"

    def add(cid: str, why: str, evidence: str, steps: str, place: str = where) -> None:
        out.append(hit(cid, "", None, why, evidence, steps=steps, place=place))

    if b.protected is False:
        h = hit(
            "plat.default-unprotected",
            "",
            None,
            "Anyone with write access can change the default branch directly, with no review "
            "and no checks, and what lands there is what gets built and deployed.",
            f"{b.branch} is not protected",
            steps=f"Protect {b.branch}: require a pull request, at least one approval and the "
            "pipeline checks, and forbid force pushes.",
            place=where,
        )
        if facts.public:  # a public repo is open to the world, so this is the worst case
            h = replace(h, severity="critical")
        out.append(h)
    if b.protected:
        if b.required_reviews == 0:
            add(
                "plat.no-required-reviews",
                "A single account, or a stolen token, can put code on the default branch alone.",
                "required approvals: 0",
                f"Require at least 1 approving review on {b.branch}.",
            )
        if b.required_checks == ():
            add(
                "plat.no-required-checks",
                "Changes can be merged while the tests and scans fail or never ran.",
                "required checks: none",
                f"Name the pipeline jobs that must pass before merging into {b.branch}.",
            )
        if b.force_push:
            add(
                "plat.force-push",
                "History on the default branch can be rewritten, which hides what was changed.",
                "force pushes: allowed",
                f"Turn off force pushes on {b.branch}.",
            )
        if b.admins_bypass:
            add(
                "plat.admins-bypass",
                "Admin accounts skip every rule, so a stolen admin token skips them too.",
                "admins can bypass: yes",
                f"Apply the rules on {b.branch} to admins as well.",
            )

    pipes = sorted(p for p in files if _rule(p) not in (None, docker.scan_file))
    owners = [t for p, t in files.items() if _is_owners(p)]
    read_owners = bool(owners) or not any(_CODEOWNERS.fullmatch(p) for p in facts.paths)
    if pipes and read_owners:
        loose = [p for p in pipes if not any(_owned(t, p) for t in owners)]
        if loose:
            add(
                "plat.pipeline-no-codeowners",
                "Pipeline files decide what runs with your secrets. Without an owner rule, "
                "nobody has to review a change to them.",
                f"not covered by CODEOWNERS: {_names(loose, 5)}",
                "Add a CODEOWNERS file that names a team for the pipeline files, for example "
                "`/.github/workflows/ @your-org/platform`, and turn on code owner reviews.",
                "Pipeline files",
            )

    if s.fork_approval == "none":
        add(
            "plat.fork-pr-no-approval",
            "Anyone can open a fork pull request that changes the pipeline and runs it on your "
            "runners, and can try to reach what the run can read.",
            "fork pull request approval: none",
            "Require approval before pipelines run for fork pull requests.",
            "Fork pull requests",
        )
    if s.token_write_default:
        add(
            "plat.token-write-default",
            "Every pipeline gets a token that can write, so one bad step can change the repo.",
            "the default pipeline token is read and write",
            "Set the default pipeline token to read only, and give write rights per job.",
            "Pipeline token",
        )
    if s.secrets is not None:
        wide = [x.name for x in s.secrets if x.reach == "all"]
        if wide:
            add(
                "plat.secret-any-branch",
                "A secret any branch can reach is readable by anyone who can push a branch and "
                "edit the pipeline.",
                f"reachable from every branch: {_names(wide)}",
                "Limit each secret to protected branches or to an environment with required "
                "reviewers.",
                "Secrets",
            )
    if s.runners is not None and facts.public:
        open_ = [r.name for r in s.runners if r.self_hosted and r.public_repos]
        if open_:
            add(
                "plat.runner-public-repos",
                "Code from a public pull request would run on a machine you own, inside your "
                "network.",
                f"self-hosted and open to public repos: {_names(open_)}",
                "Move the runner to a group for private repos only, or use hosted runners here.",
                "Runners",
            )
    now = datetime.now(UTC)
    if s.keys is not None and (old := _old_keys(s.keys, now)):
        add(
            "plat.old-write-key",
            "An old key with write rights is easy to forget, and nobody notices if it leaks.",
            f"older than a year: {_names(old)}",
            "Replace these keys with new ones, or remove them if nothing uses them.",
            "Deploy keys and tokens",
        )
    if s.collaborators is not None:
        out_w = [m.login for m in s.collaborators if m.outside and m.role in ("write", "admin")]
        if out_w:
            add(
                "plat.outside-writer",
                "People outside your organization can change this repo, and you do not control "
                "their accounts.",
                f"outside collaborators with write or admin: {_names(out_w)}",
                "Lower them to read, or add them to the organization where MFA can be required.",
                "Collaborators",
            )
    return out


def _is_owners(path: str) -> bool:
    return path.replace("\\", "/").rsplit("/", 1)[-1] == "CODEOWNERS"


def check_org(org: OrgSettings, now: datetime) -> list[Hit]:
    out: list[Hit] = []
    place = f"Organization {org.name}"

    def add(cid: str, why: str, evidence: str, steps: str) -> None:
        out.append(hit(cid, "", None, why, evidence, steps=steps, place=place))

    if org.members is not None:
        top = [m.login for m in org.members if m.mfa is False and m.role in ("owner", "admin")]
        rest = [m.login for m in org.members if m.mfa is False and m.role not in ("owner", "admin")]
        if top:
            add(
                "id.owner-no-mfa",
                "One phished password gives away the whole organization.",
                f"no MFA: {_names(top)}",
                "Ask these people to turn on multi-factor sign-in, then require it for the "
                "organization.",
            )
        if rest:
            add(
                "id.member-no-mfa",
                "A phished password is enough to push code or read secrets.",
                f"no MFA: {_names(rest)}",
                "Require multi-factor sign-in for the organization.",
            )
        owners = [m.login for m in org.members if m.role == "owner"]
        if len(owners) > MAX_OWNERS:
            add(
                "id.too-many-owners",
                "Each owner can change everything, so each is one more account to lose.",
                f"{len(owners)} owners (more than {MAX_OWNERS}): {_names(owners)}",
                "Keep a few owners and give the others a lower role.",
            )
    if org.apps is not None:
        broad = [a.name for a in org.apps if a.all_repos and a.write_scopes]
        if broad:
            add(
                "id.broad-app",
                "If the app's vendor or token is compromised, every repo can be changed.",
                f"all repos, write rights: {_names(broad)}",
                "Limit each app to the repos it needs, or remove it.",
            )
    if org.keys is not None and (old := _old_keys(org.keys, now)):
        add(
            "id.old-write-key",
            "An old key with write rights is easy to forget, and nobody notices if it leaks.",
            f"older than a year: {_names(old)}",
            "Replace these keys with new ones, or remove them if nothing uses them.",
        )
    return out
