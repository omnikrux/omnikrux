"""The hub's internal routes (its internal port only, with the join key): apps register, read
the clusters, borrow a cluster's credentials and write the audit log here."""

import json
import logging
import re
from dataclasses import asdict, replace
from typing import Annotated, Any, Literal
from urllib.parse import unquote

import aiohttp
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from omnikrux.audit.store import (
    Action,
    AppAuditEntry,
    AuditEntry,
    AuditLog,
    AuditUnavailable,
    Outcome,
)
from omnikrux.backup import note_backup
from omnikrux.cloud.http import CloudError
from omnikrux.clusters.registry import info_json
from omnikrux.hub import CLOUD_APPS, HUB_VERSION
from omnikrux.hub.address import public_address, saved_address
from omnikrux.hub.apps import (
    CLUSTER_APPS,
    AnswerTooLarge,
    AppDirectory,
    Heartbeat,
    HeartbeatRefused,
)
from omnikrux.hub.backups import after_finish
from omnikrux.joinkey import caller
from omnikrux.kube.connections import ClusterConnections, cloud_kube_error
from omnikrux.kube.tokens import CloudClusterUnavailable, ClusterUnavailable
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import Identity

log = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", include_in_schema=False)

AppId = str  # checked by pattern where it is taken
_APP_ID = r"^[a-z][a-z0-9-]{0,31}$"


def not_yours(message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": "not_your_app", "message": message})


@router.post("/apps/heartbeat")
async def heartbeat(beat: Heartbeat, request: Request) -> dict[str, str]:
    directory: AppDirectory = request.app.state.directory
    if beat.id != caller(request):
        log.warning("Refused a heartbeat for %s sent with %s's join key", beat.id, caller(request))
        raise HTTPException(status_code=409, detail="This join key belongs to another app.")
    try:
        app = await directory.heartbeat(beat)
    except HeartbeatRefused as exc:
        log.warning("Refused %s's heartbeat: %s", beat.id, exc.message)
        raise HTTPException(status_code=409, detail=exc.message) from None
    return {"hub_version": HUB_VERSION, "state": app.state(directory.now())}


class RefsIn(BaseModel):
    refs: list[Annotated[str, Field(max_length=4096)]] = Field(max_length=1000)
    ids: list[Annotated[str, Field(max_length=64)]] = Field(default=[], max_length=1000)
    standing: bool = False  # `ids` only, see `PeopleStore.by_id`


@router.post("/people/check")
async def check_people(body: RefsIn, request: Request) -> dict[str, dict[str, list | None]]:
    """For each `Identity.ref` the calling app was sent: that caller's grants on the app now, or
    None once they signed out or were revoked (an app's long-lived things, such as port-forwards,
    end then). `by_id`: for each user or token id, the same, signed in or not, None once the
    account or token is gone (a change request's requester is checked again at approval)."""
    app, people = caller(request), request.app.state.people

    def granted(identity: Identity | None) -> list | None:
        return None if identity is None else [asdict(g) for g in identity.for_app(app).grants]

    grants = {ref: granted(await people.by_ref(ref)) for ref in body.refs}
    by_id = {}
    for id_ in body.ids:  # users and tokens both have uuid4 ids, so one list holds either
        who = await people.by_id(Identity("user", id_, "", "", "sso"), standing=body.standing)
        by_id[id_] = granted(who or await people.by_id(Identity("token", id_, "", "", "token")))
    return {"grants": grants, "by_id": by_id}


@router.get("/team")
async def team(request: Request) -> dict[str, list[dict[str, str | None]]]:
    """For the apps that give work to a person or keep their days off: id, name, email and kind
    ("sso", "local" or "break_glass") of everyone not removed. The app checks an owner id against
    this and may match an old typed owner by name or email; it never passes an email on to a
    person who is not an administrator."""
    if caller(request) not in ("compliance", "secops", "calendar", "monitoring"):
        raise HTTPException(403, {"code": "not_your_app", "message": "This app does not ask this."})
    users = await request.app.state.people.users()
    return {"people": [{k: u[k] for k in ("id", "name", "email", "kind")}
                       for u in users if u["kind"] != "removed"]}  # fmt: skip


@router.get("/public-address")
async def internal_public_address(request: Request) -> dict[str, str | bool]:
    state = request.app.state
    # `saved`: the address was set in Settings, not guessed; `ping`: this hub takes job calls;
    # `servers`: it takes server reports and serves the program (M26)
    return {
        "address": await public_address(state),
        "saved": bool(await saved_address(state.sessionmaker)),
        "ping": True,
        "servers": True,
    }


@router.get("/clusters")
async def clusters(request: Request) -> list[dict]:
    return [info_json(info) for info in await request.app.state.registry.list()]


@router.get("/clusters/{cluster_id}")
async def cluster(cluster_id: str, request: Request) -> dict:
    try:
        return info_json(await request.app.state.registry.get(cluster_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown_cluster") from None


class UnlockedIn(BaseModel):
    ref: str = Field(max_length=4096)


@router.post("/clusters/{cluster_id}/unlocked")
async def unlocked(cluster_id: str, body: UnlockedIn, request: Request) -> dict[str, bool]:
    """Whether the person behind this ref, still signed in, unlocked this read-only cluster."""
    if caller(request) not in CLUSTER_APPS:
        raise not_yours("This app doesn't change clusters.")
    who = await request.app.state.people.by_ref(body.ref)
    return {"unlocked": request.app.state.unlocks.until(who, cluster_id) is not None}


class CredentialsIn(BaseModel):
    reject: str | None = Field(default=None, max_length=65536)  # a token the cluster refused


@router.post("/clusters/{cluster_id}/credentials")
async def credentials(cluster_id: str, body: CredentialsIn, request: Request) -> dict[str, Any]:
    """The cluster's kubeconfig and, when it signs in through a cloud or a login command, a
    fresh bearer token in place of that login. The app keeps it in memory only."""
    if caller(request) not in CLUSTER_APPS:
        raise not_yours("This app doesn't read clusters.")
    connections: ClusterConnections = request.app.state.connections
    cloud = await request.app.state.registry.is_cloud(cluster_id)
    try:
        kubeconfig, token, cloud_token = await connections.lend(cluster_id, reject=body.reject)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown_cluster") from None
    except ClusterUnavailable as exc:
        raise _unavailable(exc.message, cloud or isinstance(exc, CloudClusterUnavailable))
    except Exception as exc:  # noqa: BLE001 (said in plain words, never the exception's text)
        if cloud:
            raise _unavailable(cloud_kube_error("sign in to the cluster", exc=exc).message, True)
        log.warning("Couldn't sign in to cluster %s (%s)", cluster_id, type(exc).__name__)
        raise _unavailable(
            f"Couldn't sign in to the cluster ({type(exc).__name__}).", False
        ) from None
    return {
        "kubeconfig": kubeconfig,
        "token": token.value if token else None,
        "expires_at": token.expires_at.isoformat() if token and token.expires_at else None,
        "cloud": cloud or cloud_token,
    }


def _cloud_app(request: Request) -> None:
    if caller(request) not in CLOUD_APPS:
        raise not_yours("This app doesn't read cloud accounts.")


@router.get("/cloud/accounts")
async def cloud_accounts(request: Request) -> list[dict]:
    """The cloud logins, without any secret."""
    _cloud_app(request)
    return [
        {
            "id": a.id,
            "provider": a.provider,
            "name": a.name,
            "scope": a.scope,
            "added_at": a.created_at.isoformat(),
            "has_state_key": a.has_state_key,
        }
        for a in await request.app.state.cloud.store.list()
    ]


async def _cloud_config(request: Request, account_id: str):
    try:
        return await request.app.state.cloud.store.config(account_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_account", "message": "This cloud login was removed."},
        ) from None


def _cloud_refused(exc: CloudError) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"code": "cloud_login", "message": exc.message, "status": exc.status},
    )


@router.post("/cloud/accounts/{account_id}/credentials")
async def cloud_credentials(account_id: str, request: Request) -> dict[str, Any]:
    """Credentials for one cloud login: short-lived (an hour at most), OCI's tenancy and regions
    with `sign` for each request, or a token cloud's own API token, which the app keeps for a few
    minutes. The app keeps them in memory only; never logged."""
    _cloud_app(request)
    account = await _cloud_config(request, account_id)
    try:
        return await request.app.state.cloud.adapters[account.provider].lend(account)
    except CloudError as exc:
        raise _cloud_refused(exc) from None


class SignIn(BaseModel):
    method: Literal["GET", "POST"]
    url: str = Field(max_length=4096)
    body: str = Field(default="", max_length=65536)


@router.post("/cloud/accounts/{account_id}/sign")
async def cloud_sign(account_id: str, body: SignIn, request: Request) -> dict[str, Any]:
    """Signed headers for one Oracle Cloud read; the private key stays in the hub."""
    _cloud_app(request)
    account = await _cloud_config(request, account_id)
    if account.provider != "oci":
        raise HTTPException(
            status_code=400,
            detail={"code": "not_signed", "message": "Only Oracle Cloud requests are signed."},
        )
    adapter = request.app.state.cloud.adapters["oci"]
    try:
        headers = await adapter.sign(account, body.method, body.url, body.body.encode())
    except CloudError as exc:
        raise _cloud_refused(exc) from None
    return {"headers": headers}


@router.post("/cloud/accounts/{account_id}/session")
async def cloud_session(account_id: str, request: Request) -> dict[str, Any]:
    """An Oracle Cloud session token for one Cloud run, with the throwaway key it is bound to.
    The login's API key stays in the hub; never logged."""
    _cloud_app(request)
    account = await _cloud_config(request, account_id)
    if account.provider != "oci":
        raise HTTPException(
            status_code=400,
            detail={"code": "not_oci", "message": "Only Oracle Cloud logins make session tokens."},
        )
    try:
        return await request.app.state.cloud.adapters["oci"].session(account)
    except CloudError as exc:
        raise _cloud_refused(exc) from None


@router.post("/cloud/accounts/{account_id}/state-key")
async def cloud_state_key(account_id: str, request: Request) -> dict[str, Any]:
    """An Oracle login's Customer Secret Key, for one Cloud run whose state is in an Oracle
    bucket (OpenTofu reaches it through the S3-compatible endpoint). Never logged."""
    _cloud_app(request)
    try:
        account = await request.app.state.cloud.store.get(account_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_account", "message": "This cloud login was removed."},
        ) from None
    if account.provider != "oci":
        raise HTTPException(
            status_code=400,
            detail={"code": "not_oci", "message": "Only Oracle Cloud logins have this key."},
        )
    try:
        key = await request.app.state.cloud.store.state_key(account_id)
    except KeyError:
        key = None  # removed meanwhile: the run fails the same way
    if key is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_state_key",
                "message": "This Oracle login has no Customer Secret Key.",
            },
        )
    return key


def _unavailable(message: str, cloud: bool) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"code": "cluster_unavailable", "message": message, "cloud": cloud},
    )


class AuditIn(BaseModel):
    by: str = Field(pattern=_APP_ID)  # the app that will finish the record: the caller
    scope: Literal["cluster", "app"]
    actor: str = Field(max_length=200)
    action: Action
    kind: str = Field(max_length=200)
    name: str | None = Field(default=None, max_length=1000)
    cluster_id: str | None = Field(default=None, max_length=200)
    namespace: str | None = Field(default=None, max_length=1000)
    details: dict | None = None
    diff: str | None = Field(default=None, max_length=200_000)
    cluster_name: str | None = Field(default=None, max_length=200)
    provider: str | None = Field(default=None, max_length=200)
    app: (
        Literal[
            "monitoring",
            "email",
            "calendar",
            "infra",
            "compliance",
            "secops",
            "assistant",
            "agents",
        ]
        | None
    ) = None  # for scope "app"

    @field_validator("details")
    @classmethod
    def _small_details(cls, value: dict | None) -> dict | None:
        if value is not None and len(json.dumps(value, default=str)) > 20_000:
            raise ValueError("details are too large")
        return value


@router.post("/audit")
async def audit_begin(body: AuditIn, request: Request) -> dict[str, int]:
    audit: AuditLog = request.app.state.audit
    if body.by != caller(request) or body.app not in (None, caller(request)):
        raise not_yours("An app writes audit records only as itself.")
    if body.scope == "cluster" and body.by not in CLUSTER_APPS:
        raise not_yours("Only the apps that read clusters write cluster audit records.")
    try:
        if body.scope == "cluster":
            if body.cluster_id is None:
                raise HTTPException(status_code=422, detail="cluster_id is needed")
            record = await audit.begin(
                AuditEntry(
                    actor=body.actor,
                    action=body.action,
                    cluster_id=body.cluster_id,
                    namespace=body.namespace,
                    kind=body.kind,
                    name=body.name,
                    details=body.details,
                    diff=body.diff,
                    cluster_name=body.cluster_name,
                    provider=body.provider,
                ),
                opened_by=body.by,
            )
        else:
            if body.app is None:
                raise HTTPException(status_code=422, detail="app is needed")
            record = await audit.begin_app(
                AppAuditEntry(
                    actor=body.actor,
                    app=body.app,
                    action=body.action,
                    kind=body.kind,
                    name=body.name,
                    details=body.details,
                    diff=body.diff,
                ),
                opened_by=body.by,
            )
    except AuditUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": "audit_unavailable", "reason": exc.reason}
        ) from None
    return {"id": record}


class FinishIn(BaseModel):
    outcome: Outcome
    message: str | None = None


@router.post("/audit/{record_id}/finish")
async def audit_finish(record_id: int, body: FinishIn, request: Request) -> dict[str, bool]:
    audit: AuditLog = request.app.state.audit
    try:
        opener = await audit.opener(record_id)
    except Exception as exc:  # noqa: BLE001 (the app logs a failed finish; never a 500 here)
        log.warning("Could not read audit record %s (%s)", record_id, type(exc).__name__)
        return {"finished": False}
    if opener != caller(request):
        raise not_yours("An app finishes only the audit records it opened.")
    finished = await audit.finish(record_id, body.outcome, body.message)
    if finished:
        await note_backup(request.app.state.sessionmaker, record_id)
        await after_finish(request.app.state, record_id)
    return {"finished": finished}


class FinishOpenIn(BaseModel):
    action: Action
    cluster_id: str
    namespace: str | None
    name: str
    outcome: Outcome
    message: str | None = None


@router.post("/audit/finish-open")
async def audit_finish_open(body: FinishOpenIn, request: Request) -> dict[str, bool]:
    audit: AuditLog = request.app.state.audit
    return {"found": await audit.finish_open(**body.model_dump(), opened_by=caller(request))}


RELAY_SECONDS = 8  # under the callers' own 10 s, so the hub's clean 503 arrives first
RELAY_MAX_BODY = 1_500_000
# What one app may ask of another: only these first path segments, and only from these
# callers, so a relay never reaches an app's hub-only routes (forget, removed streams).
RELAY_ALLOWED = {
    # Read only, for Compliance: the on-call rota and alerting summaries (G6a)
    # X196: who is on call now, for Monitoring's incidents (names only, never an address)
    "calendar": {
        "invites": ("email",),
        "evidence": ("compliance",),
        "oncall": ("monitoring",),
        "windows": ("monitoring",),  # M24: quiet maintenance windows, names and times only
        "managed-dates": ("monitoring",),  # X231: a certificate's end date, as a key date
    },
    # M24: may this person keep things quiet, and which names does Monitoring know
    "monitoring": {"evidence": ("compliance",), "quiet": ("calendar",)},
    "secops": {"evidence": ("compliance",)},  # S8: Security's counts as evidence
    # Read only, for Compliance: cluster security summaries, RBAC bindings (G3, G4) and each
    # cluster's second-approver policy (G6b)
    "kubernetes": {
        "security": ("compliance", "secops"),  # S4a: Security reads certificates and Secret ages
        "access": ("compliance", "secops"),
        "evidence": ("compliance",),
        "images": ("secops",),  # S3a: running images, for the Security app
        "posture": ("secops",),  # S4a: cluster objects for the Clusters checks
        "wazuh": ("secops",),  # S6a: the Wazuh OmniKrux installs, its reads and plans
        "falco": ("secops",),  # S7a: Falco state, alerts and install plans
        "events": ("secops",),  # S7a: Kubernetes events for detections
    },
    # Read only, for Compliance: the Cloud grade's security findings, IAM principals, and each
    # environment's second-approver policy with the applied plans (G6b)
    "infra": {
        "security": ("compliance", "secops"),  # S5a: exposure details for Security
        "identity": ("secops",),
        "machines": ("secops",),  # S6b: VMs with their OS, for Wazuh agent coverage
        "agents": ("secops",),  # S6b: Wazuh agent install plans through run command
        "audit-events": ("secops",),  # S7b: cloud audit events for detections
        "access": ("compliance",),
        "evidence": ("compliance",),
    },
}
_RELAY_PATH = re.compile(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*$")


def _relay_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


@router.api_route("/relay/{app_id}/{path:path}", methods=["GET", "POST"])
async def relay(app_id: str, path: str, request: Request) -> Response:
    """One app's call for another (Email asks Calendar): forwarded to that app's /internal/
    path with the join key, answered with the app's status and body. Apps never call each
    other directly. Never forwards to the hub itself or outside /internal/."""
    if app_id == "hub" or not re.fullmatch(_APP_ID, app_id):
        raise _relay_error(400, "bad_relay_path", "That app can't be called this way.")
    if not _RELAY_PATH.fullmatch(path) or ".." in path.split("/"):
        raise _relay_error(400, "bad_relay_path", "That path can't be relayed.")
    callers = RELAY_ALLOWED.get(app_id, {}).get(path.split("/")[0])
    if callers is None:
        raise _relay_error(400, "bad_relay_path", "That path can't be relayed.")
    if caller(request) not in callers:
        raise _relay_error(403, "relay_not_allowed", "That app can't make this call.")
    directory: AppDirectory = request.app.state.directory
    app = directory.get(app_id)
    if app is None:
        raise _relay_error(404, "app_not_installed", "That app is not installed.")
    if app.state(directory.now()) != "running":
        raise _relay_error(503, "app_not_responding", f"{app.title} is not responding.")
    raw = await request.body()
    if len(raw) > RELAY_MAX_BODY:
        raise _relay_error(413, "relay_too_large", "That call is too large to relay.")
    try:
        body = json.loads(raw) if raw else None
    except ValueError:
        raise _relay_error(400, "bad_relay_body", "The call body is not JSON.") from None
    # the person the calling app acts for goes along, so the other app answers only for them;
    # rebuilt from the hub's records, as the calling app only knows its own grants
    extra = None
    if person := request.headers.get(IDENTITY_HEADER):
        try:
            named = Identity.decode(person)
        except (ValueError, TypeError, KeyError):
            named = None
        if named is not None and named.kind == "assistant":  # stays the Assistant downstream too
            # proved by the wrapped ref the hub gave the Assistant, not by a kind an app claims
            if not named.ref:
                raise _relay_error(400, "bad_identity", "The caller's identity can't be read.")
            who = await request.app.state.people.by_assistant_ref(named.ref)
            if who is None or who.person != (named.owner or named.id):
                raise _relay_error(401, "signed_out", "The caller is signed out.")
            who = who and replace(
                who.for_app(app_id),
                kind="assistant",
                actor=f"assistant:{who.actor}",
                owner=who.person,
            )
        else:
            # the person is proved by their own sealed ref, never by an id the app names: a
            # compromised app cannot speak for someone else or claim another sign-in method
            if named is not None and not named.ref:
                raise _relay_error(400, "bad_identity", "The caller's identity can't be read.")
            who = named and await request.app.state.people.by_ref(named.ref)
            if named is not None and (who is None or who.id != named.id):
                raise _relay_error(401, "signed_out", "The caller is signed out.")
            # with their ref: the Kubernetes app asks whether they unlocked the cluster
            who = who and replace(who.for_app(app_id), ref=named.ref)
        if who is None:
            raise _relay_error(400, "bad_identity", "The caller's identity can't be read.")
        extra = {IDENTITY_HEADER: who.encode()}
    try:
        status, answer = await directory.relay(
            app, request.method, f"/internal/{path}", body, RELAY_SECONDS, extra
        )
    except (aiohttp.ClientError, TimeoutError, ValueError):  # ValueError: not JSON back
        raise _relay_error(503, "app_not_responding", f"{app.title} is not responding.") from None
    if answer is None:
        return Response(status_code=status)
    return JSONResponse(answer, status_code=status)


ASSISTANT_MAX_ANSWER = 4_000_000  # an export or a big log stays out of the hub's memory
ASSISTANT_SECONDS = 35  # longer than an app's own waits (email search 20 s, a plan read 15 s)
_RAW_SEGMENT = re.compile(r"^[A-Za-z0-9._~%\-]+$")  # one path segment, quoted as it came
ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def _assistant_refused(message: str) -> HTTPException:
    return _relay_error(403, "assistant_not_allowed", message)


@router.api_route("/assistant/{app_id}/{path:path}", methods=ALL_METHODS)
async def assistant(app_id: str, path: str, request: Request) -> Response:
    """The Assistant reads, or plans a change, in another app for one person (spec D20): sent to
    that app's own browser path with the person's grants there now, as kind "assistant", which
    no app lets apply, approve, reject or withdraw. Only GET, and POST to a plan step (a path
    ending in /plan, a dry run); never the hub's, the Assistant's own or another app's paths."""
    if caller(request) != "assistant":
        raise _assistant_refused("Only the Assistant calls this way.")
    if app_id in ("hub", "assistant") or not re.fullmatch(_APP_ID, app_id):
        raise _relay_error(400, "bad_relay_path", "That app can't be called this way.")
    # The path as it came, so a quoted value stays one segment for the app too.
    raw = (request.scope.get("raw_path") or request.scope["path"].encode()).decode("latin-1")
    rest = raw.split("/", 4)[4] if raw.count("/") >= 4 else ""
    decoded = [unquote(s) for s in rest.split("/")]
    if not all(_RAW_SEGMENT.fullmatch(s) for s in rest.split("/")) or any(
        s in (".", "..") or "/" in s or "\\" in s for s in decoded
    ):
        raise _relay_error(400, "bad_relay_path", "That path can't be called.")
    if not (request.method == "GET" or (request.method == "POST" and decoded[-1] == "plan")):
        raise _assistant_refused("The Assistant only reads and prepares changes.")
    directory: AppDirectory = request.app.state.directory
    app = directory.get(app_id)
    if app is None:
        raise _relay_error(404, "app_not_installed", "That app is not installed.")
    if directory.owner("/api/" + "/".join(decoded)) is not app:
        raise _assistant_refused(f"That path is not one of {app.title}'s.")
    if app.state(directory.now()) != "running":
        raise _relay_error(503, "app_not_responding", f"{app.title} is not responding.")
    body = await request.body()
    if len(body) > RELAY_MAX_BODY:
        raise _relay_error(413, "relay_too_large", "That call is too large to relay.")
    try:
        sent = json.loads(body) if body else None
    except ValueError:
        raise _relay_error(400, "bad_relay_body", "The call body is not JSON.") from None
    # The person comes from the hub's own records through the sealed credential the hub gave
    # the Assistant with their call, so it acts only for someone signed in who asked it.
    try:
        named = Identity.decode(request.headers.get(IDENTITY_HEADER) or "")
    except (ValueError, TypeError, KeyError, AttributeError):  # not one: no one
        named = None
    if named is None or not named.ref:
        raise _relay_error(400, "bad_identity", "The caller's identity can't be read.")
    who = await request.app.state.people.for_agent(named.ref)
    if who is None or who.id != named.id:
        raise _relay_error(401, "signed_out", "Sign in to continue.")
    acting = replace(
        who.for_app(app_id),
        kind="assistant",
        actor=f"assistant:{who.actor}",
        owner=who.person,
        ref=request.app.state.people.assistant_ref(named.ref),
    )
    target = "/api/" + rest + (f"?{request.url.query}" if request.url.query else "")
    try:
        status, answer = await directory.relay(
            app,
            request.method,
            target,
            sent,
            ASSISTANT_SECONDS,
            {IDENTITY_HEADER: acting.encode()},
            limit=ASSISTANT_MAX_ANSWER,
        )
    except AnswerTooLarge:
        raise _relay_error(413, "answer_too_large", "That answer is too large to read.") from None
    except (aiohttp.ClientError, TimeoutError, ValueError):  # ValueError: not JSON back
        raise _relay_error(503, "app_not_responding", f"{app.title} is not responding.") from None
    if answer is None:
        return Response(status_code=status)
    return JSONResponse(answer, status_code=status)
