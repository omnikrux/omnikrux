"""Where code and state live (spec 9): a write login per account, the account's Git repo
(OmniKrux commits each state's code there and plans what others push) and each state's place,
inside OmniKrux or in a bucket, encrypted. Nothing is ever applied on its own."""

import asyncio
import base64
import dataclasses
import hashlib
import hmac
import importlib
import io
import json
import logging
import re
import secrets
import shutil
import uuid
import zipfile
from datetime import datetime, timedelta
from email.utils import formatdate
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select, update

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable, actor_of
from omnikrux.cloud.aws import AwsKeys
from omnikrux.cloud.http import CloudError
from omnikrux.infra import approvals, history, rules
from omnikrux.infra.codegen.base import slug
from omnikrux.infra.codify import leaked
from omnikrux.infra.engine.creds import (
    NO_STATE_KEY,
    cloud_env,
    login_secrets,
    oci_state_env,
    same_cloud,
)
from omnikrux.infra.engine.git import GitFailed, git, git_env
from omnikrux.infra.engine.runs import GOING, Busy, accounts_of
from omnikrux.infra.engine.tofu import (
    BACKEND,
    ESCAPED_LABEL,
    FILE_ARGS,
    FILE_TYPES,
    GLUED,
    PROVIDER_FUNCTION,
    PUSHED_FILE_TYPES,
    READS,
    SETTINGS,
    Run,
    TofuFailed,
    backend,
    compat_url,
    file_blocks,
    found_lines,
    settings,
    strip_comments,
)
from omnikrux.infra.environments import (
    RUN_GOING,
    begin,
    environment_or_404,
    finish,
    label,
    make_plan,
    plan_out,
    render_input,
    saving,
    version_of,
)
from omnikrux.infra.models import Account, Environment, PlaceMove, Plan, Repo, Secret
from omnikrux.infra.routes import Session, fail, iso
from omnikrux.stamp import check, guard, stamp

router = APIRouter()
log = logging.getLogger(__name__)

PULL_SECONDS = 5 * 60
COMMIT_AGAIN = timedelta(hours=1)
STATE_SERVICE = "omnikrux-state"  # the service of the environments that hold state buckets
_SAFE = re.compile(r"[^a-z0-9._-]+")
_BRANCH = re.compile(r"^(?![-/.])(?!.*(?:\.\.|//|@\{|\.lock$|/$))[A-Za-z0-9._/-]{1,200}$")
_FOLDER = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
_TF_NAME = re.compile(r"^[A-Za-z0-9._-]+\.tf$")
_BUCKET = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_REGION = re.compile(r"^[a-z0-9-]{1,40}$")
_STATE_KEY = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
_STORAGE = re.compile(r"^[a-z0-9]{3,24}$")
_CONTAINER = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])$")
_GROUP = re.compile(r"^[A-Za-z0-9._()-]{1,90}$")
_GCS = re.compile(r"^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$")
_OCI_BUCKET = re.compile(r"^[A-Za-z0-9._-]{1,63}$")
_NAMESPACE = re.compile(r"^[a-z0-9]{1,63}$")
PROVIDER_OF = {"s3": "aws", "azurerm": "azure", "gcs": "gcp", "oci": "oci"}
NO_AUDIT = "The audit log can't be written, so nothing was committed."


# ---------------------------------------------------------------- the write login


class Logins(BaseModel):
    write_login_id: str | None = Field(default=None, max_length=200)


async def _account_or_404(session, account_id: str) -> Account:
    found = await session.get(Account, account_id)
    if found is None:
        raise fail(404, "not_found", "This cloud account is gone.")
    return found


async def _hub_logins(request: Request) -> list[dict]:
    try:
        return await request.app.state.hub_cloud.accounts(fresh=True)
    except CloudError as exc:
        raise fail(503, "hub_unavailable", exc.message) from None


def _logins_out(account: Account, listed: list[dict]) -> dict:
    return {
        "read_login_id": account.id,
        "write_login_id": account.write_login_id,
        "choices": [
            {"id": a["id"], "name": a["name"]}
            for a in listed
            if a["provider"] == account.provider and a["id"] != account.id
        ],
    }


@router.get("/accounts/{account_id}/logins")
async def get_logins(account_id: str, request: Request, session: Session) -> dict:
    account = await _account_or_404(session, account_id)
    return _logins_out(account, await _hub_logins(request))


@router.put("/accounts/{account_id}/logins")
async def set_logins(account_id: str, body: Logins, request: Request, session: Session) -> dict:
    """Apply and Put it back use the write login from now on; scans keep the account's own."""
    account = await _account_or_404(session, account_id)
    listed = await _hub_logins(request)
    chosen = None
    if body.write_login_id is not None:
        chosen = next((a for a in listed if a["id"] == body.write_login_id), None)
        if chosen is None:
            raise fail(422, "not_found", "This login is no longer in the hub.")
        if chosen["provider"] != account.provider or chosen["id"] == account.id:
            raise fail(422, "wrong_provider", "Pick another login of the same cloud.")
        if not same_cloud(next((a for a in listed if a["id"] == account.id), None), chosen):
            raise fail(422, "other_account", "Pick a login of the same cloud account.")
    record = await begin(request, "infra_logins_set", "account", account.name,
                         {"write_login": chosen["name"] if chosen else None})  # fmt: skip
    try:
        account.write_login_id = body.write_login_id
        await session.commit()
    except BaseException:
        await finish(request, record, False, "The login could not be saved.")
        raise
    await finish(request, record, True)
    return _logins_out(account, listed)


# ---------------------------------------------------------------- the Git repo


class RepoIn(BaseModel):
    url: str = Field(min_length=1, max_length=500)
    branch: str = Field(default="main", max_length=200)
    folder: str = Field(default="", max_length=300)
    token: SecretStr | None = Field(default=None, max_length=2000)  # write only; omit to keep
    version: str | None = Field(
        default=None, max_length=40
    )  # what the form opened with; "none": no repo yet


def _checked_repo(body: RepoIn, protocols: str) -> tuple[str, str, str]:
    url, folder = body.url.strip(), body.folder.strip().strip("/")
    parts = urlsplit(url)
    if parts.scheme not in protocols.split(":") or any(c.isspace() for c in url):
        raise fail(422, "invalid_url", "Give the repo's https address.")
    if parts.username or parts.password:  # the token goes below, never into a stored URL
        raise fail(422, "invalid_url", "Leave the login out of the address; give a token.")
    if parts.scheme == "https" and not parts.hostname:
        raise fail(422, "invalid_url", "Give the repo's https address.")
    if not _BRANCH.match(body.branch):
        raise fail(422, "invalid_branch", "This is not a branch name Git takes.")
    if folder and (not _FOLDER.match(folder) or ".." in folder.split("/")):
        raise fail(422, "invalid_folder", "Use letters, digits, `.`, `_`, `-` and `/`.")
    return url, body.branch, folder


def repo_version(repo: Repo | None) -> str:
    """The stamp of the saved address, branch and folder; never the token or what a pull reads."""
    return "none" if repo is None else stamp(repo.url, repo.branch, repo.folder)


def repo_out(repo: Repo) -> dict:
    return {
        "version": repo_version(repo),
        "url": repo.url,
        "branch": repo.branch,
        "folder": repo.folder,
        "connected_at": iso(repo.connected_at),
        "last_pull_at": iso(repo.last_pull_at),
        "last_commit": repo.last_commit,
        "error": repo.error,
    }


async def _repo_or_404(session, account_id: str) -> Repo:
    found = await session.get(Repo, account_id)
    if found is None:
        raise fail(404, "not_found", "No repo is connected to this account.")
    return found


@router.get("/accounts/{account_id}/repo")
async def get_repo(account_id: str, session: Session) -> dict | None:
    """`null` when no repo is connected: a normal state, so not an error."""
    repo = await session.get(Repo, account_id)
    return None if repo is None else repo_out(repo)


@router.put("/accounts/{account_id}/repo")
async def set_repo(account_id: str, body: RepoIn, request: Request, session: Session) -> dict:
    """Saves the repo, then commits every state's code in the background (error: on the repo)."""
    state = request.app.state
    account = await _account_or_404(session, account_id)
    url, branch, folder = _checked_repo(body, state.git_protocols)
    async with guard(f"infra-repo:{account_id}"):
        repo = await session.get(Repo, account_id)
        if repo is None and body.version not in (None, "none"):
            raise fail(404, "gone", "This repo was removed by someone else.")
        check(body.version, repo_version(repo))
        if repo is not None and repo.token and repo.url != url and body.token is None:
            raise fail(422, "token_needed", "Give the token again for a new repo address.")
        return await _save_repo(request, session, account, body, (url, branch, folder), repo)


async def _save_repo(request, session, account, body, where, repo) -> dict:
    state, account_id = request.app.state, account.id
    url, branch, folder = where
    record = await begin(request, "infra_repo_set", "account", account.name, {
        "url": url, "branch": branch, "folder": folder,
        "token": "changed" if body.token is not None else "kept",
    })  # fmt: skip
    try:
        async with _lock(state, account_id):
            if repo is None:
                repo = Repo(account_id=account_id, connected_at=state.clock())
                session.add(repo)
            moved = (repo.url, repo.branch) != (url, branch)
            repo.url, repo.branch, repo.folder = url, branch, folder
            if body.token is not None:
                value = body.token.get_secret_value()
                repo.token = state.box.encrypt(value.encode()) if value else None
            if moved:  # another repo: what was seen in the old one means nothing here
                repo.seen, repo.last_commit, repo.error = None, None, None
                await asyncio.to_thread(shutil.rmtree, _clone(state, account_id), True)
            await session.commit()
    except BaseException:
        await finish(request, record, False, "The repo could not be saved.")
        raise
    await finish(request, record, True)
    commit_soon(state, None, "Write the code of every state", actor_of(request), account_id)
    return repo_out(repo)


@router.post("/accounts/{account_id}/repo/test")
async def test_repo(account_id: str, request: Request, session: Session) -> dict:
    state = request.app.state
    repo = await _repo_or_404(session, account_id)
    record = await begin(request, "infra_repo_test", "repo", repo.url, {"branch": repo.branch})
    try:
        heads = await git(_home(state), _git_env(state, repo), "ls-remote", "--heads", repo.url)
    except GitFailed as exc:
        await finish(request, record, False, exc.message)
        return {"ok": False, "message": exc.message}
    await finish(request, record, True)
    there = f"refs/heads/{repo.branch}" in heads.split()
    return {
        "ok": True,
        "message": f"Reached the repo. Branch {repo.branch} is there."
        if there
        else f"Reached the repo. Branch {repo.branch} is made on the first commit.",
    }


@router.delete("/accounts/{account_id}/repo", status_code=204)
async def remove_repo(account_id: str, request: Request, session: Session) -> Response:
    """The code stays inside OmniKrux; only the link to the repo and OmniKrux's clone go."""
    state = request.app.state
    repo = await _repo_or_404(session, account_id)
    record = await begin(request, "infra_repo_remove", "repo", repo.url, {})
    try:
        async with _lock(state, account_id):
            await session.delete(repo)
            await session.commit()
            await asyncio.to_thread(shutil.rmtree, _clone(state, account_id), True)
    except BaseException:
        await finish(request, record, False, "The repo could not be removed.")
        raise
    await finish(request, record, True)
    return Response(status_code=204)


def _home(state) -> Path:
    """An empty HOME for git: no user config, no saved logins."""
    home = Path(state.settings.data_dir) / "git" / "home"
    home.mkdir(parents=True, exist_ok=True)
    return home


def _clone(state, account_id: str) -> Path:
    return (
        Path(state.settings.data_dir) / "git" / hashlib.sha256(account_id.encode()).hexdigest()[:16]
    )


def _lock(state, account_id: str) -> asyncio.Lock:
    return state.git_locks.setdefault(account_id, asyncio.Lock())


def _git_env(state, repo: Repo, actor: str | None = None) -> dict[str, str]:
    token = state.box.decrypt(repo.token).decode() if repo.token else None
    return git_env(_home(state), token, state.git_protocols, actor)


def _safe(text: str) -> str:
    return _SAFE.sub("-", text.lower()).strip("-.") or "state"


def folder_of(repo: Repo, environment: Environment) -> str:
    return "/".join(
        filter(None, (repo.folder, _safe(environment.service), _safe(environment.name)))
    )


def accounts_in(environment: Environment) -> set[str]:
    listed = [*environment.definitions, *(environment.applied or [])]
    return set(environment.account_ids or []) | {d["account_id"] for d in listed}


def code_files(state, environment: Environment) -> dict[str, str]:
    """A state's applied code, with its backend block when in a bucket. ValueError when there
    is none yet or a definition can't be written yet."""
    code = environment.code
    if not code:
        if not environment.applied:
            raise ValueError("Nothing is applied yet.")
        translator = state.codegen or importlib.import_module("omnikrux.infra.codegen")
        source = render_input(environment, {}, state.endpoints)
        code = translator.render(source | {"definitions": environment.applied, "removed": []})
    if environment.place:
        code = code | {BACKEND: backend(environment.place)}
    return dict(code)


async def _secret_values(state, session) -> set[str]:
    return {state.box.decrypt(s.value).decode() for s in await session.scalars(select(Secret))}


def commit_soon(state, environment_id: str | None, message: str, actor: str, account_id=None):
    """Commits in the background to the repo of each account the environment uses (or of
    `account_id`); a failure is shown on the repo, never on the change that caused it."""
    task = asyncio.create_task(_commit_each(state, environment_id, account_id, message, actor))
    state.place_tasks.add(task)
    task.add_done_callback(state.place_tasks.discard)


async def _commit_each(state, environment_id, account_id, message: str, actor: str) -> None:
    async with state.sessionmaker() as session:
        if environment_id is not None:
            environment = await session.get(Environment, environment_id)
            ids = sorted(accounts_in(environment)) if environment else []
        else:
            ids = [account_id]
    for one in ids:
        try:
            await commit(state, one, message, actor)
        except Exception:
            log.exception("Committing to the repo of %s failed", one)


def _not_committed(state, code: str, message: str) -> dict:
    """A commit that failed: a good pull does not clear it, and tries it again after an hour."""
    return {"code": code, "message": message, "commit": True, "at": state.clock().isoformat()}


async def commit(state, account_id: str, message: str, actor: str) -> str | None:
    """Writes every state of the account into its folder and pushes one commit; the sha, or
    None when nothing changed. A commit that would hold a secret value is refused whole."""
    async with _lock(state, account_id), state.sessionmaker() as session:
        repo = await session.get(Repo, account_id)
        if repo is None:
            return None
        try:
            record = await state.audit.begin_app(AppAuditEntry(
                actor, "infra", "infra_git_commit", "repo", repo.url, {"message": message}))  # fmt: skip
        except AuditUnavailable:
            repo.error = _not_committed(state, "audit_unavailable", NO_AUDIT)
            await session.commit()
            return None
        sha, outcome, said = None, "failed", None
        try:
            sha = await _write_and_push(state, session, repo, message, actor)
            outcome, said = "succeeded", None if sha else "Nothing changed."
            repo.error = None
        except GitFailed as exc:
            said, repo.error = exc.message, _not_committed(state, exc.code, exc.message)
        except Exception:
            log.exception("Committing to the repo of %s failed", account_id)
            said = "The commit failed. The log says why."
            repo.error = _not_committed(state, "git_failed", said)
        await session.commit()
        await state.audit.finish(record, outcome, said)
        return sha


async def _write_and_push(state, session, repo: Repo, message: str, actor: str, again: bool = True):
    folder, env = _clone(state, repo.account_id), _git_env(state, repo, actor)
    seen = await _sync(folder, env, repo)
    unpulled: list[str] = []
    if repo.seen and seen and seen != repo.seen:
        try:
            unpulled = (await git(folder, env, "diff", "--name-only", repo.seen, seen)).splitlines()
        except GitFailed:
            pass  # history rewritten: the pull looks at every folder
    environments = [
        e for e in await session.scalars(select(Environment)) if repo.account_id in accounts_in(e)
    ]
    values = await _secret_values(state, session)
    pushes = [i.get("plan_id") for e in environments for i in e.incoming or []]
    held = set(await session.scalars(select(Plan.id).where(
        Plan.id.in_([p for p in pushes if p]),
        Plan.status.in_((*GOING, *approvals.STALE, "failed")),
    )))  # fmt: skip
    written: dict[str, dict[str, str]] = {}
    for environment in environments:
        if any(i.get("plan_id") in held for i in environment.incoming or []):
            continue  # never our old code over a pushed change that waits or failed
        try:
            files = code_files(state, environment)
        except ValueError:
            continue  # a definition the translator can't write yet: its folder stays as it was
        if leaked(files, values):
            raise GitFailed(f"The code of {label(environment)} holds a secret value, so nothing "
                            "was committed.", "secret_in_code")  # fmt: skip
        path = folder_of(repo, environment)
        if not any(p.startswith(path + "/") for p in unpulled):  # the pull plans that push first
            written[path] = files
    for path, files in written.items():
        target = folder / path
        target.mkdir(parents=True, exist_ok=True)
        for old in target.glob("*.tf"):
            old.unlink()
        for name, text in files.items():
            (target / name).write_bytes(text.encode())
    await git(folder, env, "add", "-A")
    if not (await git(folder, env, "status", "--porcelain")).strip():
        if seen == repo.seen or repo.seen is None:
            repo.seen = seen
        return None
    await git(folder, env, "commit", "-q", "-m", message)
    try:
        await git(folder, env, "push", "-q", "origin", f"HEAD:refs/heads/{repo.branch}")
    except GitFailed:
        if not again:
            raise
        return await _write_and_push(
            state, session, repo, message, actor, again=False
        )  # pushed meanwhile
    sha = (await git(folder, env, "rev-parse", "HEAD")).strip()
    if seen == repo.seen or repo.seen is None:  # else the pull still has others' pushes to plan
        repo.seen = sha
    repo.last_commit = {"sha": sha, "message": message, "at": state.clock().isoformat()}
    return sha


async def _sync(folder: Path, env: dict[str, str], repo: Repo) -> str | None:
    """The clone as the branch is now: its head, or None while the branch has no commit."""
    if not (folder / ".git").exists():
        await git(folder, env, "init", "-q")
    await git(folder, env, "remote", "remove", "origin", check=False)
    await git(folder, env, "remote", "add", "origin", repo.url)
    branch = repo.branch
    try:
        await git(folder, env, "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")  # fmt: skip
    except GitFailed as exc:
        if "couldn't find remote ref" not in exc.message.lower():
            raise
        await asyncio.to_thread(shutil.rmtree, folder, True)  # an empty repo or a new branch
        await git(folder, env, "init", "-q")
        await git(folder, env, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        await git(folder, env, "remote", "add", "origin", repo.url)
        return None
    await git(folder, env, "checkout", "-q", "-f", "-B", branch, f"refs/remotes/origin/{branch}")
    await git(folder, env, "clean", "-q", "-f", "-d", "-x")
    return (await git(folder, env, "rev-parse", "HEAD")).strip()


# ---------------------------------------------------------------- pushed changes


async def loop(state) -> None:
    while True:
        try:
            await pull_all(state)
        except Exception:
            log.exception("Pulling the repos failed")
        await state.sleep(PULL_SECONDS)


async def pull_all(state) -> None:
    async with state.sessionmaker() as session:
        account_ids = list(await session.scalars(select(Repo.account_id)))
    for account_id in account_ids:
        try:
            await pull(state, account_id)
        except Exception:
            log.exception("Pulling the repo of %s failed", account_id)


async def pull(state, account_id: str) -> None:
    """Fetches the branch; each state folder a push changed gets a plan of the pushed code,
    shown as "Pushed change, waiting for apply". Never applied on its own."""
    async with _lock(state, account_id), state.sessionmaker() as session:
        repo = await session.get(Repo, account_id)
        if repo is None:
            return
        folder, env = _clone(state, account_id), _git_env(state, repo)
        failed = repo.error if (repo.error or {}).get("commit") else None
        try:
            head = await _sync(folder, env, repo)
            repo.error = failed
            pushed = head and repo.seen and head != repo.seen
            if pushed and not await _take_pushed(state, session, repo, folder, env, head):
                head = repo.seen  # a run was going: plan these pushes at the next pull
            if head:
                repo.seen = head
        except GitFailed as exc:
            repo.error = failed or {"code": exc.code, "message": exc.message}
        repo.last_pull_at = state.clock()
        await session.commit()
    if failed and state.clock() - datetime.fromisoformat(failed["at"]) >= COMMIT_AGAIN:
        message = "Write the code of every state"
        commit_soon(state, None, message, history.AUTOMATIC, account_id)


# Pushed code is planned with the read login, the secrets and the state key at hand, so it may
# not run programs, read the server's files or change where providers, state and modules come from.
_TYPED = re.compile(r'(?<![\w."])(resource|data|ephemeral)(?:\s+|\s*(?="))"?([\w-]+)')
_REFUSED = [
    (re.compile(r'(?<![\w."-])(module|provisioner)\s*(?:(?:"[^"]*"|[\w-]+)\s*)?\{'),
     "modules and provisioners"),
    (re.compile(rf"\b(?:{READS})\s*\("), "functions that read files"),
    (PROVIDER_FUNCTION, "provider functions"),
    (ESCAPED_LABEL, "escaped type names"),
]  # fmt: skip
# refused only where the code OmniKrux wrote doesn't have the same line
_REFUSED_LINES = [
    (GLUED, "a comment inside a block's or function's head"),
    (re.compile(rf"(?:^|\{{|\*/)[ \t]*(?:{FILE_ARGS})\s*=", re.MULTILINE), "files to upload"),
]


def unsafe(files: dict[str, str], now: dict[str, str]) -> str | None:
    """Why pushed code is not planned on its own, or None. `now` is the code OmniKrux wrote:
    its terraform and provider blocks are the only ones allowed, unchanged."""
    # the raw text holds every byte OpenTofu reads; the stripped one catches `data /**/ "x"`.
    # Both are checked, so a string the stripper misreads cannot hide code.
    for seen, written in (
        (files, now),
        (
            {k: strip_comments(v) for k, v in files.items()},
            {k: strip_comments(v) for k, v in now.items()},
        ),
    ):
        if why := _unsafe(seen, written):
            return why
    return None


def _unsafe(files: dict[str, str], now: dict[str, str]) -> str | None:
    for pattern, what in _REFUSED:
        if any(pattern.search(text) for text in files.values()):
            return f"The push uses {what}, which OmniKrux never plans on its own."
    for pattern, what in _REFUSED_LINES:
        if found_lines(files, pattern) - found_lines(now, pattern):
            return f"The push uses {what}, which OmniKrux never plans on its own."
    # the same for a whole block: OmniKrux writes some of these itself (an imported Lambda)
    # a `data` of a pushed file type only looks something up in the cloud
    added = file_blocks(files, FILE_TYPES) - file_blocks(now, FILE_TYPES)
    if added or file_blocks(files, PUSHED_FILE_TYPES, "resource") - file_blocks(
        now, PUSHED_FILE_TYPES, "resource"
    ):
        return "The push adds or changes a resource that reads a file, so it is not planned."
    if not settings(files) <= settings(now):
        return "The push changes the terraform or provider settings, so it is not planned."
    names = {
        m.group(2).strip('"')
        for text in now.values()
        for m in SETTINGS.finditer(text)
        if m.group(1) == "provider" and m.group(2)
    }
    for text in files.values():
        for match in _TYPED.finditer(text):
            kind = match.group(2)
            if kind != "terraform_data" and kind.split("_")[0] not in names:
                return f"The push uses {kind}, which no provider of this state gives."
    return None


async def _take_pushed(state, session, repo: Repo, folder: Path, env, head: str) -> bool:
    """False when a run was going in a changed state, so nothing was planned yet."""
    try:
        changed = (await git(folder, env, "diff", "--name-only", repo.seen, head)).splitlines()
    except GitFailed:
        changed = None  # history rewritten: look at every folder
    environments = [
        e for e in await session.scalars(select(Environment)) if repo.account_id in accounts_in(e)
    ]
    found = []
    for environment in environments:
        path = folder_of(repo, environment)
        if changed is not None and not any(p.startswith(path + "/") for p in changed):
            continue
        pushed = {
            p.name: p.read_bytes().decode(errors="replace").replace("\r\n", "\n")  # Windows
            for p in sorted((folder / path).glob("*.tf"))
            if p.name != BACKEND and _TF_NAME.match(p.name) and p.is_file()
        }
        try:
            now = {k: v for k, v in code_files(state, environment).items() if k != BACKEND}
        except ValueError:
            now = None
        if pushed and pushed == now and environment.incoming:
            environment.incoming = []  # pushed back to our code: nothing waits any more
        # shortcut: a deleted folder is not a plan to destroy; the user deletes in OmniKrux
        if not pushed or pushed == now:
            continue
        if environment.id in state.runs.busy:
            return False
        found.append((environment, pushed, path, now))
    if not found:
        return True
    record = await state.audit.begin_app(AppAuditEntry(  # AuditUnavailable: pulled again later
        history.AUTOMATIC, "infra", "infra_git_pull", "repo", repo.url,
        {"commit": head, "states": [label(e) for e, _, _, _ in found]}))  # fmt: skip
    try:
        for environment, pushed, path, now in found:
            sha, author, message, at = (await git(
                folder, env, "log", "-1", "--format=%H%x1f%an%x1f%s%x1f%cI", head, "--", path
            )).strip().split("\x1f")  # fmt: skip
            item = {"sha": sha, "author": author[:200], "message": message[:500], "at": at,
                    "plan_id": None, "base": version_of(environment.code)}  # fmt: skip
            why_not = unsafe(pushed, now or {}) if environment.code else (
                "Built in OmniKrux: change it in Build. The push is not planned.")  # fmt: skip
            if why_not:
                item["why_not"] = why_not
            else:
                item["plan_id"] = await _plan_pushed(state, session, environment, pushed, sha)
            environment.incoming = [item]  # the newest push replaces an older one
            await session.commit()
    except BaseException:
        await state.audit.finish(record, "failed", "The pushed changes could not be planned.")
        raise
    await state.audit.finish(record, "succeeded", None)
    return True


async def _plan_pushed(state, session, environment: Environment, files: dict, sha: str) -> str:
    runs = state.runs
    runs.claim(environment.id)
    try:
        record = await state.audit.begin_app(AppAuditEntry(
            history.AUTOMATIC, "infra", "infra_plan", "environment", label(environment),
            {"environment": environment.id, "commit": sha}))  # fmt: skip
        await session.execute(
            update(Plan)
            .where(Plan.environment_id == environment.id, Plan.status == "ready")
            .values(status="cancelled", planfile=None)
        )
        plan = Plan(
            id=uuid.uuid4().hex, environment_id=environment.id, status="planning",
            definitions=environment.definitions, code=files, changes=[], output=[],
            actor=history.AUTOMATIC, audit_id=record, created_at=state.clock(),
        )  # fmt: skip
        session.add(plan)
        await session.commit()
    except BaseException:
        runs.release(environment.id)
        raise
    runs.start_plan(plan, history.AUTOMATIC)
    return plan.id


@router.get("/environments/{environment_id}/incoming")
async def incoming(environment_id: str, session: Session) -> dict:
    environment = await environment_or_404(session, environment_id)
    return {"items": environment.incoming or []}


async def applied(state, session, environment: Environment, plan: Plan) -> None:
    """After an apply: a pushed change is now the code, and the repo gets a commit."""
    try:
        items = environment.incoming or []
        if any(i.get("plan_id") == plan.id for i in items):
            environment.code = dict(plan.code)
        # a push whose plan failed lets go of its folder only once the code moved on since it:
        # an apply of the same code (drift, rebuild) must not write it over the push
        now = version_of(environment.code)
        failed = set(await session.scalars(select(Plan.id).where(
            Plan.id.in_([i["plan_id"] for i in items
                         if i.get("plan_id") and i.get("base", now) != now]),
            Plan.status == "failed",
        )))  # fmt: skip
        left = [i for i in items if i.get("plan_id") not in failed | {plan.id}]
        if len(left) < len(items):
            environment.incoming = left
            await session.commit()
        commit_soon(state, environment.id, f"Apply {label(environment)}, by {plan.actor}",
                    plan.actor or history.AUTOMATIC)  # fmt: skip
    except Exception:
        log.exception("After applying plan %s", plan.id)


# ---------------------------------------------------------------- where the state lives


class PlaceIn(BaseModel):
    kind: Literal["omnikrux", "s3", "azurerm", "gcs", "oci"]
    bucket: str | None = Field(default=None, max_length=63)
    namespace: str | None = Field(default=None, max_length=63)  # OCI Object Storage
    key: str | None = Field(default=None, max_length=500)
    region: str | None = Field(default=None, max_length=40)
    storage_account: str | None = Field(default=None, max_length=24)
    container: str | None = Field(default=None, max_length=63)
    resource_group: str | None = Field(default=None, max_length=90)


def place_out(place: dict | None) -> dict:
    fields = ("bucket", "key", "region", "storage_account", "container", "resource_group",
              "namespace")  # fmt: skip
    place = place or {"kind": "omnikrux"}
    return {"kind": place["kind"]} | {f: place.get(f) for f in fields} | {"encrypted": True}


def _checked_place(body: PlaceIn, environment: Environment) -> dict | None:
    if body.kind == "omnikrux":
        return None
    key = f"{_safe(environment.service)}/{_safe(environment.name)}"
    key = body.key or (key if body.kind == "gcs" else f"{key}.tfstate")  # gcs: a folder (prefix)
    if not _STATE_KEY.match(key) or ".." in key.split("/"):
        raise fail(422, "invalid_place", "The key takes letters, digits, `.`, `_`, `-` and `/`.")
    if body.kind == "gcs":
        if not (body.bucket and _GCS.match(body.bucket)):
            raise fail(422, "invalid_place", "Give the bucket's name.")
        return {"kind": "gcs", "bucket": body.bucket, "key": key}
    if body.kind == "oci":
        if not (body.namespace and _NAMESPACE.match(body.namespace)):
            raise fail(422, "invalid_place", "Give the Object Storage namespace.")
        if not (body.bucket and _OCI_BUCKET.match(body.bucket)):
            raise fail(422, "invalid_place", "Give the bucket's name.")
        if not (body.region and _REGION.match(body.region)):
            raise fail(422, "invalid_place", "Give the bucket's region.")
        return {"kind": "oci", "namespace": body.namespace, "bucket": body.bucket, "key": key,
                "region": body.region}  # fmt: skip
    if body.kind == "s3":
        if not (body.bucket and _BUCKET.match(body.bucket)):
            raise fail(422, "invalid_place", "Give the bucket's name.")
        if not (body.region and _REGION.match(body.region)):
            raise fail(422, "invalid_place", "Give the bucket's region.")
        return {"kind": "s3", "bucket": body.bucket, "key": key, "region": body.region}
    if not (body.storage_account and _STORAGE.match(body.storage_account)):
        raise fail(422, "invalid_place", "Give the storage account's name.")
    if not (body.container and _CONTAINER.match(body.container)):
        raise fail(422, "invalid_place", "Give the container's name.")
    if not (body.resource_group and _GROUP.match(body.resource_group)):
        raise fail(422, "invalid_place", "Give the storage account's resource group.")
    return {"kind": "azurerm", "storage_account": body.storage_account,
            "container": body.container, "resource_group": body.resource_group, "key": key}  # fmt: skip


@router.get("/environments/{environment_id}/place")
async def get_place(environment_id: str, session: Session) -> dict:
    return place_out((await environment_or_404(session, environment_id)).place)


async def _providers(session, environment: Environment) -> dict[str, str]:
    """Account id to provider of what the state holds."""
    found = accounts_of(environment.definitions, environment.applied)
    for account_id in environment.account_ids or []:
        account = await session.get(Account, account_id)
        if account is not None:
            found.setdefault(account.id, account.provider)
    return found


async def _read(state, environment, accounts, place: dict, key: str, *, push: bytes | None = None):
    """The state a bucket holds (after pushing `push` into it, when given)."""
    runs = state.runs
    with Run(tofu=runs.tofu, cache=runs.cache, files={}) as run:
        logins = await runs.writers(accounts)
        run.env |= await cloud_env(state.hub_cloud, logins, run.folder, place)
        if "aws" in accounts.values():
            from omnikrux.infra.codegen import aws

            run.env |= aws.local_env(state.endpoints)
        run.env |= runs.extra_env
        runs.place_env(run, place, state.box.encrypt(key.encode()), migrate=push is not None)
        try:
            await run.init()
            if push is not None:
                await run.push(push)
                runs.place_env(run, place, state.box.encrypt(key.encode()))  # read back strictly
            return await run.pull()
        except TofuFailed as exc:  # the cloud's own words are kept and shown
            async with state.sessionmaker() as session:
                stored = await history.hidden(state, session, environment.id)
            exc.message = history.redact(exc.message, stored | login_secrets(run.env, run.folder))
            raise


def _empty(state: bytes | None) -> bool:
    if not state:
        return True
    shown = json.loads(state)
    return not shown.get("lineage") and not shown.get("resources")


def _same(a: bytes | None, b: bytes | None) -> bool:
    def held(s):
        shown = json.loads(s or b"{}")
        return shown.get("resources") or [], shown.get("outputs") or {}

    return held(a) == held(b)


@router.post("/environments/{environment_id}/place/plan", status_code=201)
async def plan_move(environment_id: str, body: PlaceIn, request: Request, session: Session):
    """What a move would do and whether it can: no run going, the state readable where it is,
    the new place reachable with the write login and empty. Nothing moves yet."""
    state = request.app.state
    environment = await environment_or_404(session, environment_id)
    target = _checked_place(body, environment)
    if target == environment.place:
        raise fail(409, "same_place", "The state is there already.")
    accounts = await _providers(session, environment)
    for place in filter(None, (target, environment.place)):
        if PROVIDER_OF[place["kind"]] not in accounts.values():
            raise fail(422, "wrong_provider", "Keep the state in a bucket of the cloud it describes.")  # fmt: skip
    if target and target["kind"] == "oci":
        await _state_key_kept(state, accounts)
    checks = [{"name": "no_run", "ok": environment.id not in state.runs.busy,
               "message": "No change is running." if environment.id not in state.runs.busy
               else RUN_GOING}]  # fmt: skip
    checks.append(await _check(state, "from", environment, accounts, environment.place))
    checks.append(await _check(state, "to", environment, accounts, target, empty=True))
    move = PlaceMove(
        id=uuid.uuid4().hex, environment_id=environment.id,
        source=environment.place or {"kind": "omnikrux"}, target=target or {"kind": "omnikrux"},
        checks=checks, status="planned", actor=actor_of(request), created_at=state.clock(),
    )  # fmt: skip
    session.add(move)
    await session.commit()
    return move_out(move)


async def _state_key_kept(state, accounts: dict[str, str]) -> None:
    """A state chosen for an Oracle bucket needs a Customer Secret Key on each Oracle login that
    reads (plans) or writes (applies) it, so nobody gets a move or plan that can only fail."""
    oci = {a: p for a, p in accounts.items() if p == "oci"}
    logins = set(oci)
    try:
        logins |= set(await state.runs.writers(oci))
    except TofuFailed:
        pass  # the checks say why the write login can't be used
    try:
        listed = {a["id"]: a for a in await state.hub_cloud.accounts(fresh=True)}
    except CloudError as exc:
        raise fail(503, "hub_unavailable", exc.message) from None
    if not all(listed.get(login, {}).get("has_state_key") for login in logins):
        raise fail(422, "no_state_key", NO_STATE_KEY)


async def _check(state, name, environment, accounts, place, *, empty=False) -> dict:
    if place is None:
        held = len(json.loads(state.box.decrypt(environment.state)).get("resources") or []) \
            if environment.state else 0  # fmt: skip
        words = (
            "OmniKrux keeps it, encrypted." if empty else f"OmniKrux holds it ({held} resources)."
        )
        return {"name": name, "ok": True, "message": words}
    try:
        # a fresh key reads only an empty place: a state already there fails to decrypt
        key = secrets.token_hex(32) if empty else state.box.decrypt(environment.state_key).decode()
        found = await _read(state, environment, accounts, place, key)
    except TofuFailed as exc:
        # a check shows no output, so say what to look at instead
        hint = "Check that it exists and the login may read and write there."
        return {
            "name": name,
            "ok": False,
            "message": exc.message.replace("The output says why.", hint),
        }
    if empty and found and not json.loads(found).get("resources"):
        # the gcs and azurerm backends write an empty state when a key is first read, and only
        # that write opens with a fresh key: remove it, or the move can't write there (L32)
        try:
            await _remove_old(state, accounts, place)
        except CloudError:
            where = place.get("bucket") or place.get("storage_account")
            said = f"An empty state was left in {where} at {place.get('key')}. Remove it there."
            return {"name": name, "ok": False, "message": said}
        found = None
    if empty and not _empty(found):
        return {"name": name, "ok": False, "message": "A state is already at this key."}
    return {"name": name, "ok": True, "message": "Reached with the write login."}


def move_out(move: PlaceMove) -> dict:
    return {
        "id": move.id,
        "environment_id": move.environment_id,
        "from": place_out(None if move.source["kind"] == "omnikrux" else move.source),
        "to": place_out(None if move.target["kind"] == "omnikrux" else move.target),
        "checks": move.checks,
        "status": move.status,
        "error": move.error,
    }


@router.get("/place-moves/{move_id}")
async def get_move(move_id: str, session: Session) -> dict:
    move = await session.get(PlaceMove, move_id)
    if move is None:
        raise fail(404, "not_found", "This move is gone.")
    return move_out(move)


@router.post("/place-moves/{move_id}/apply", status_code=202)
async def apply_move(move_id: str, request: Request, session: Session) -> dict:
    state = request.app.state
    move = await session.get(PlaceMove, move_id)
    if move is None:
        raise fail(404, "not_found", "This move is gone.")
    if move.status != "planned":
        raise fail(409, "not_planned", "This move ran already. Plan it again.")
    if not all(c["ok"] for c in move.checks):
        raise fail(409, "checks_failed", "A check failed. Fix it and plan the move again.")
    environment = await environment_or_404(session, move.environment_id)
    if (environment.place or {"kind": "omnikrux"}) != move.source:
        raise fail(409, "not_planned", "The state moved since. Plan it again.")
    try:
        state.runs.claim(environment.id)
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None
    try:
        record = await begin(request, "infra_state_move", "environment", label(environment), {
            "from": move.source, "to": move.target})  # fmt: skip
        move.status = "moving"
        await session.commit()
    except BaseException:
        state.runs.release(environment.id)
        raise
    task = asyncio.create_task(_move(state, move.id, record))
    state.place_tasks.add(task)
    task.add_done_callback(state.place_tasks.discard)
    return {"status": "moving"}


async def recover(state) -> None:
    """After a restart: a move that was running never switched places."""
    said = "OmniKrux restarted during the move. The state is where it was. Plan the move again."
    async with state.sessionmaker() as session:
        for move in await session.scalars(select(PlaceMove).where(PlaceMove.status == "moving")):
            message, to = said, move.target
            where = to.get("bucket") or to.get("storage_account")
            if where:  # written with a key that was never saved: no later move can read it
                message += (f" If it cannot read the new place, remove the copy left in {where} "
                            f"at {to.get('key')} first.")  # fmt: skip
            move.status, move.finished_at = "failed", state.clock()
            move.error = {"code": "restarted", "message": message}
        await session.commit()


async def _move(state, move_id: str, record: int) -> None:
    """Copies, reads the copy back, then switches; the old copy is removed only after."""
    outcome, said, started = "failed", None, state.clock()
    async with state.sessionmaker() as session:
        move = await session.get(PlaceMove, move_id)
        environment = await session.get(Environment, move.environment_id)
        try:
            accounts = await _providers(session, environment)
            source = None if move.source["kind"] == "omnikrux" else move.source
            target = None if move.target["kind"] == "omnikrux" else move.target
            box = state.box
            if source is None:
                held = box.decrypt(environment.state) if environment.state else None
            else:
                old_key = box.decrypt(environment.state_key).decode()
                held = await _read(state, environment, accounts, source, old_key)
            held = None if _empty(held) else held
            if target is None:
                environment.state = box.encrypt(held) if held else None
                environment.place, environment.state_key = None, None
                await session.flush()
                await session.refresh(environment)
                back = box.decrypt(environment.state) if environment.state else None
            else:
                key = secrets.token_hex(32)
                if held:
                    back = await _read(state, environment, accounts, target, key, push=held)
                else:
                    back = None
                environment.place, environment.state_key = target, box.encrypt(key.encode())
                environment.state = box.encrypt(back) if back else None
            if not _same(held, back):
                raise TofuFailed("The copy read back differs, so the state stays where it was.")
            move.status, move.finished_at = "done", state.clock()
            await session.execute(  # a saved plan keeps the place it was made with
                update(Plan)
                .where(Plan.environment_id == environment.id, Plan.status.in_(approvals.STALE))
                .values(status="cancelled", planfile=None)
            )
            await session.commit()
            outcome = "succeeded"
            if source is not None:
                try:
                    await _remove_old(state, accounts, source)
                except Exception as exc:  # noqa: BLE001 (the state is safe; an old copy is left)
                    log.warning("Removing the old state copy failed: %s", exc)
                    where = source.get("bucket") or source.get("storage_account")
                    said = f"The old copy is still in {where} at {source['key']}. Remove it there."
                    move.error = {"code": "old_copy_left", "message": said}
                    await session.commit()
        except Exception as exc:
            await session.rollback()
            move = await session.get(PlaceMove, move_id)
            said = exc.message if isinstance(exc, (TofuFailed, CloudError)) else "The move failed."
            if not isinstance(exc, (TofuFailed, CloudError)):
                log.exception("Moving state %s failed", move_id)
            move.status, move.finished_at = "failed", state.clock()
            move.error = {"code": "move_failed", "message": said}
            await session.commit()
        finally:
            try:
                await _moved(state, session, move, started, outcome, said)
            except Exception:
                log.exception("Writing the history of move %s failed", move_id)
            state.runs.release(move.environment_id)
            await state.audit.finish(record, outcome, said)
    if outcome == "succeeded":
        commit_soon(state, move.environment_id, f"Move the state of {label(environment)}",
                    move.actor)  # fmt: skip


async def _moved(state, session, move, started, outcome: str, said: str | None) -> None:
    """The move's line in the environment's History."""
    where = move.target.get("bucket") or move.target.get("storage_account")
    where = f"to {where}" if where else "into OmniKrux"
    ok = outcome == "succeeded"
    message = f"Moved the state {where}." if ok else f"Moving the state {where} failed."
    await history.record(
        state, session, environment_id=move.environment_id, kind="move", actor=move.actor,
        started=started, result="done" if ok else "failed", changes=[], output=[],
        message=f"{message} {said}" if said else message,
    )  # fmt: skip
    await session.commit()


async def _remove_old(state, accounts: dict[str, str], place: dict) -> None:
    provider = PROVIDER_OF[place["kind"]]
    account_id = next(a for a, p in accounts.items() if p == provider)
    logins = await state.runs.writers({account_id: provider})
    if provider == "oci":  # the S3-compatible endpoint, with the run's Customer Secret Key
        key = await oci_state_env(state.hub_cloud, logins)
        keys = AwsKeys(key["AWS_ACCESS_KEY_ID"], key["AWS_SECRET_ACCESS_KEY"], None)
        endpoints = dataclasses.replace(state.endpoints, aws_s3=compat_url(state.endpoints, place))
    else:
        lent = await state.hub_cloud.creds(next(iter(logins)))
        if provider == "aws":
            keys = AwsKeys(
                lent["access_key_id"], lent["secret_access_key"], lent.get("session_token")
            )
            endpoints = state.endpoints
    if provider in ("aws", "oci"):
        await asyncio.to_thread(
            state.aws_call, "s3", "delete_object", "remove the old state copy", place["region"],
            endpoints, keys, Bucket=place["bucket"], Key=place["key"],
        )  # fmt: skip
        return
    if provider == "gcp":  # the gcs backend keeps the state at <prefix>/default.tfstate
        name = quote(f"{place['key']}/default.tfstate", safe="")
        await state.http.text(
            "DELETE", f"{state.endpoints.url('gcp_storage')}/storage/v1/b/{place['bucket']}/o/{name}",
            cloud="Google Cloud", action="remove the old state copy",
            headers={"Authorization": f"Bearer {lent['token']}"},
        )  # fmt: skip
        return
    # shortcut: written from the Storage REST docs, not yet tried against a live Azure; check it
    # on the first real Azure move
    arm, account = state.endpoints.azure_arm, place["storage_account"]
    listed = await state.http.json(
        "POST",
        f"{arm}/subscriptions/{lent['subscription_id']}/resourceGroups/{place['resource_group']}"
        f"/providers/Microsoft.Storage/storageAccounts/{account}/listKeys?api-version=2023-05-01",
        cloud="Azure", action="read the storage account key",
        headers={"Authorization": f"Bearer {lent['token']}"},
    )  # fmt: skip
    path = f"/{place['container']}/{quote(place['key'])}"
    headers = {"x-ms-date": formatdate(usegmt=True), "x-ms-version": "2021-08-06"}
    signed = "DELETE\n" + "\n" * 11 + "".join(f"{k}:{v}\n" for k, v in sorted(headers.items()))
    signed += f"/{account}{path}"
    secret = base64.b64decode(listed["keys"][0]["value"])
    mac = base64.b64encode(hmac.new(secret, signed.encode(), hashlib.sha256).digest()).decode()
    await state.http.text(
        "DELETE", f"https://{account}.blob.core.windows.net{path}", cloud="Azure",
        action="remove the old state copy",
        headers=headers | {"Authorization": f"SharedKey {account}:{mac}"},
    )  # fmt: skip


# ---------------------------------------------------------------- a bucket for states


class StateBucket(BaseModel):
    name: str = Field(min_length=3, max_length=63)
    region: str = Field(min_length=1, max_length=40)
    storage_account: str | None = Field(default=None, max_length=24)  # Azure
    namespace: str | None = Field(default=None, max_length=63)  # OCI


@router.post("/accounts/{account_id}/state-bucket/plan", status_code=201)
async def plan_state_bucket(account_id: str, body: StateBucket, request: Request, session: Session):
    """A normal plan of a private, versioned, encrypted bucket in its own environment. Nothing
    is made until the user applies it (a bucket costs money)."""
    account = await _account_or_404(session, account_id)
    if account.provider not in ("aws", "azure", "gcp", "oci"):
        raise fail(422, "not_yet", "State buckets come for AWS, Azure, Google Cloud and OCI.")
    if not (_BUCKET.match(body.name) and _REGION.match(body.region)):
        raise fail(
            422,
            "invalid_place",
            "Give a region and a bucket name of 3 to 63 lowercase letters, numbers, dots or hyphens.",
        )
    extras = {"bucket": body.name}
    if account.provider == "azure":
        if not (body.storage_account and _STORAGE.match(body.storage_account)):
            raise fail(422, "invalid_place", "Give the storage account's name.")
        extras = {"name": body.storage_account}
    elif account.provider in ("gcp", "oci"):
        if account.provider == "oci" and not (body.namespace and _NAMESPACE.match(body.namespace)):
            raise fail(422, "invalid_place", "Give the Object Storage namespace.")
        extras = {"name": body.name}
    name = slug(body.name)
    environment = await session.scalar(
        select(Environment).where(Environment.service == STATE_SERVICE, Environment.name == name)
    )
    if environment is None:
        environment = Environment(
            id=uuid.uuid4().hex, service=STATE_SERVICE, name=name, region=body.region,
            protected=rules.protected(name), account_ids=[account.id], definitions=[],
            created_at=request.app.state.clock(),
        )  # fmt: skip
        session.add(environment)
        await session.flush()
    block = {
        "key": "states", "type": "bucket", "provider": account.provider,
        "account_id": account.id, "region": body.region, "links": [], "extras": extras,
        "core": {"public": False, "versioning": True, "encryption": True},
    }  # fmt: skip
    async with saving(environment.id):  # only this block changes, whatever else was saved
        await session.refresh(environment)
        held = request.app.state.box.decrypt(environment.state) if environment.state else None
        made = environment.applied or not _empty(held)
        others = []
        for d in environment.definitions or []:
            if d.get("key") != "states":
                others.append(d)
            elif made and any(d.get(k) != block[k] for k in ("account_id", "region", "extras")):
                # replacing the block would plan the removal of the bucket OmniKrux already keeps
                said = f"OmniKrux already keeps a state bucket called {body.name}."
                raise fail(409, "name_taken", said + " Choose another name.")
        environment.definitions = [*others, block]
        await session.commit()
    try:
        plan = await make_plan(request, session, environment)
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None
    place = {"kind": "s3", "bucket": body.name, "region": body.region}
    if account.provider == "gcp":
        place = {"kind": "gcs", "bucket": body.name}
    elif account.provider == "oci":
        place = {"kind": "oci", "namespace": body.namespace, "bucket": body.name,
                 "region": body.region}  # fmt: skip
    elif account.provider == "azure":
        group = slug(f"{STATE_SERVICE}-{name}-{body.region}", 90)
        place = {"kind": "azurerm", "storage_account": body.storage_account, "container": "data",
                 "resource_group": group}  # fmt: skip
    return {"environment_id": environment.id, "plan": plan_out(plan, environment), "place": place}


# ---------------------------------------------------------------- downloads


def _zip(files: dict[str, str]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in sorted(files.items()):
            archive.writestr(name, text)
    return data.getvalue()


def _download(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{_safe(name)}.zip"'})  # fmt: skip


async def _archived(request: Request, session, environments: list[Environment]) -> dict[str, str]:
    state, values, files, left = request.app.state, await _secret_values(request.app.state, session), {}, []  # fmt: skip
    for environment in environments:
        folder = f"{_safe(environment.service)}/{_safe(environment.name)}"
        try:
            code = code_files(state, environment)
        except ValueError as exc:
            left.append(f"{label(environment)}: {exc}")
            continue
        if leaked(code, values):
            raise fail(422, "secret_in_code", f"The code of {label(environment)} holds a secret "
                       "value, so it is not downloaded.")  # fmt: skip
        files |= {f"{folder}/{name}": text for name, text in code.items()}
    if left:
        files["NOT-INCLUDED.txt"] = "OmniKrux can't write this code yet:\n" + "\n".join(left) + "\n"
    return files


@router.get("/environments/{environment_id}/code/archive")
async def environment_archive(environment_id: str, request: Request, session: Session):
    environment = await environment_or_404(session, environment_id)
    files = await _archived(request, session, [environment])
    if not any(name.endswith(".tf") for name in files):
        raise fail(422, "invalid", files.get("NOT-INCLUDED.txt", "There is no code yet."))
    return _download(_zip(files), f"{environment.service}-{environment.name}")


@router.get("/accounts/{account_id}/code/archive")
async def account_archive(account_id: str, request: Request, session: Session):
    account = await _account_or_404(session, account_id)
    environments = [
        e
        for e in await session.scalars(select(Environment).order_by(Environment.service, Environment.name))
        if account.id in accounts_in(e)
    ]  # fmt: skip
    files = await _archived(request, session, environments)
    if not any(name.endswith(".tf") for name in files):
        why = None
        if any(e.applied or e.code for e in environments):
            why = files.get("NOT-INCLUDED.txt")
        raise fail(422, "invalid", why or "There is nothing to download: nothing is applied yet.")
    return _download(_zip(files), account.name)
