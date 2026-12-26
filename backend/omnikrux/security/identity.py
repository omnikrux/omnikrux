"""Who is calling and what they may do: the one helper the hub and every app use.

The hub signs the caller in (cookie or bearer token) and puts an `Identity` in the request
scope. On every request it forwards to an app it sends the same identity in `HEADER` (base64url
JSON) next to the join key, after dropping any copy the browser sent; the app's
`IdentityFromHub` reads it back into the scope. Code reads the caller only through
`identity_of`, `require`, `can` and `scopes`, never the header itself."""

import base64
import json
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, fields

from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse
from starlette.routing import compile_path
from starlette.types import ASGIApp, Receive, Scope, Send

HEADER = "x-omnikrux-identity"
SCOPE_KEY = "omnikrux.identity"

HUB_APP = "omnikrux"  # the hub's own entry in the grants list
APP_TITLES = {
    HUB_APP: "OmniKrux",
    "kubernetes": "Kubernetes",
    "monitoring": "Monitoring",
    "email": "Email",
    "calendar": "Calendar",
    "infra": "Cloud",
    "compliance": "Compliance",
    "secops": "Security",
}
ROLES = ("admin", "operator", "viewer", "auditor", "member")
# What each held role satisfies in the same app and scope: a higher role includes the lower ones.
SATISFIES = {
    "admin": set(ROLES),
    "operator": {"operator", "viewer", "member"},
    "auditor": {"auditor", "viewer", "member"},
    "viewer": {"viewer", "member"},
    "member": {"member"},
}
SCOPE_FIELDS = ("cluster", "namespace", "environment")


@dataclass(frozen=True)
class Grant:
    """`role` on `app`; no scope covers the whole app, `cluster` (and `namespace`) or
    `environment` narrow it."""

    role: str
    app: str
    cluster: str | None = None
    namespace: str | None = None
    environment: str | None = None

    def covers(self, cluster: str | None, namespace: str | None, environment: str | None) -> bool:
        if self.cluster is not None and (cluster != self.cluster):
            return False
        if self.namespace is not None and namespace != self.namespace:
            return False
        return self.environment is None or environment == self.environment

    def out(self) -> dict:
        scope = {k: v for k in SCOPE_FIELDS if (v := getattr(self, k)) is not None}
        return {"role": self.role, "app": self.app, "scope": scope or None}


@dataclass(frozen=True)
class Identity:
    kind: str  # "user", "token", or "assistant" (the hub's `/internal/assistant`, for a person)
    id: str
    name: str
    actor: str  # what the audit log records
    method: str  # "sso", "break_glass", "token" or "read_token" (reads only, X230)
    grants: tuple[Grant, ...] = ()
    email: str | None = None
    # The hub's own handle on the credential ("session", hash) or ("token", id); never sent.
    credential: tuple[str, str] | None = field(default=None, compare=False, repr=False)
    # That credential sealed by the hub, sent to apps: what an app hands back to ask whether its
    # caller is still signed in (a port-forward outlives the request that started it).
    ref: str | None = field(default=None, compare=False, repr=False)
    # A token's maker: the person a token's calls stand for. None for a person.
    owner: str | None = None

    @property
    def person(self) -> str:
        """Who is behind the call: a person's own id, or the id of the person who made the token."""
        return self.owner or self.id

    def for_app(self, app: str) -> "Identity":
        """The same caller with only `app`'s grants: what an app is told."""
        return Identity(
            self.kind,
            self.id,
            self.name,
            self.actor,
            self.method,
            tuple(g for g in self.grants if g.app == app),
            self.email,
            owner=self.owner,
        )

    def encode(self) -> str:
        body = asdict(self)
        body.pop("credential")
        return base64.urlsafe_b64encode(json.dumps(body, separators=(",", ":")).encode()).decode()

    @classmethod
    def decode(cls, value: str) -> "Identity":
        body = json.loads(base64.urlsafe_b64decode(value.encode()))
        grants = tuple(Grant(**g) for g in body.pop("grants"))
        known = {f.name for f in fields(cls)}  # a newer hub may send fields this app predates
        return cls(**{k: v for k, v in body.items() if k in known}, grants=grants)


# Who an app's request or socket is for, also where the request itself isn't passed along: a
# locked cluster is checked deep in the action pipeline, for every app that uses it.
ACTING: ContextVar[Identity | None] = ContextVar("omnikrux_caller", default=None)


def identity_of(conn: HTTPConnection) -> Identity | None:
    """The caller, or None when no one signed in (an internal call, or the all-in-one process)."""
    return conn.scope.get(SCOPE_KEY)


def can(
    identity: Identity | None,
    app: str,
    role: str,
    *,
    cluster: str | None = None,
    namespace: str | None = None,
    environment: str | None = None,
) -> bool:
    """`identity` holds `role` (or a role above it) on `app` for this scope. A cluster without a
    namespace needs a grant on the whole cluster; a namespace is covered by its cluster's."""
    return identity is not None and any(
        g.app == app and role in SATISFIES[g.role] and g.covers(cluster, namespace, environment)
        for g in identity.grants
    )


def signed_out() -> HTTPException:
    return HTTPException(
        status_code=401, detail={"code": "signed_out", "message": "Sign in to continue."}
    )


def forbidden(app: str, role: str, where: str | None = None) -> HTTPException:
    place = where or APP_TITLES.get(app, app)
    return HTTPException(
        status_code=403,
        detail={
            "code": "forbidden",
            "message": f"You need {role.title()} on {place}.",
            "app": app,
            "role": role,
        },
    )


def require(
    conn: HTTPConnection,
    app: str,
    role: str,
    *,
    cluster: str | None = None,
    namespace: str | None = None,
    environment: str | None = None,
    where: str | None = None,
) -> Identity:
    """The caller when they hold `role` on `app` here; else 401 (no one) or 403, whose message
    names the role and `where` ("prod-eu"; the app's title when not given)."""
    identity = identity_of(conn)
    if identity is None:
        raise signed_out()
    if not can(identity, app, role, cluster=cluster, namespace=namespace, environment=environment):
        raise forbidden(app, role, where)
    return identity


def role_check(
    app: str, *, reads: frozenset[str] = frozenset(), admin: frozenset[str] = frozenset()
):
    """A router dependency for an app with the plain role table: Viewer reads (GET, and the
    route paths in `reads`), Admin changes the app's settings (`admin`), Operator does the rest.
    Paths are route templates, as declared ("/api/email/templates/{template_id}")."""

    # matched against the request path: a nested router's route only knows its own part
    reads_at = [compile_path(p)[0] for p in reads]
    admin_at = [compile_path(p)[0] for p in admin]

    def check(request: Request) -> Identity:
        path = request.scope["path"]
        if request.method in ("GET", "HEAD") or any(r.fullmatch(path) for r in reads_at):
            return require(request, app, "viewer")
        needed = "admin" if any(r.fullmatch(path) for r in admin_at) else "operator"
        return require(request, app, needed)

    return check


@dataclass(frozen=True)
class Scopes:
    """What a caller may see in one app: everything, or these clusters (each wholly, `None`, or
    only some namespaces) and these environments."""

    all: bool
    clusters: dict[str, frozenset[str] | None]
    environments: frozenset[str]

    def sees_cluster(self, cluster: str) -> bool:
        return self.all or cluster in self.clusters

    def sees_namespace(self, cluster: str, namespace: str) -> bool:
        if self.all:
            return True
        names = self.clusters.get(cluster, frozenset())
        return names is None or namespace in names

    def sees_environment(self, environment: str) -> bool:
        return self.all or environment in self.environments


def scopes(identity: Identity | None, app: str, role: str = "viewer") -> Scopes:
    """Where `identity` holds `role` on `app`: for filtering lists, counts, search and links."""
    held = [
        g
        for g in (identity.grants if identity else ())
        if g.app == app and role in SATISFIES[g.role]
    ]
    clusters: dict[str, set[str] | None] = {}
    for g in held:
        if g.cluster is None:
            continue
        if g.namespace is None:
            clusters[g.cluster] = None
        elif (names := clusters.setdefault(g.cluster, set())) is not None:
            names.add(g.namespace)
    return Scopes(
        all=any(g.cluster is None and g.environment is None for g in held),
        clusters={c: None if n is None else frozenset(n) for c, n in clusters.items()},
        environments=frozenset(g.environment for g in held if g.environment is not None),
    )


ASSISTANT_REFUSED = {
    "code": "assistant_not_allowed",
    "message": "The OmniKrux assistant only reads and prepares changes. A person applies them.",
}


def refuse_assistant(request: Request) -> None:
    """The Assistant plans but never applies, approves, rejects, withdraws or cancels (spec D20).
    The hub already lets it reach plan routes only; this holds even if that rule slips."""
    identity = identity_of(request)
    if identity is not None and identity.kind == "assistant":
        raise HTTPException(status_code=403, detail=ASSISTANT_REFUSED)


def _api_routes(routes):
    """Every APIRoute, routers' own included (newer FastAPI keeps an included router whole)."""
    for route in routes:
        if (inner := getattr(route, "original_router", None)) is not None:
            yield from _api_routes(inner.routes)
        elif isinstance(route, APIRoute):
            yield route


def assistant_may(app, method: str, path: str) -> bool:
    """The Assistant may call `path` with `method`: a read, or a route whose own template ends in
    /plan (a dry run). A parameter that happens to say "plan" never counts; no route, no call."""
    if method in ("GET", "HEAD"):
        return True
    # the route that answers is the first that matches, as Starlette dispatches: a POST /x/{id}
    # declared before POST /x/plan takes /x/plan, so its own template decides
    route = next(
        (
            r
            for r in _api_routes(app.router.routes)
            if method in r.methods and r.path_regex.match(path)
        ),
        None,
    )
    return route is not None and route.path.endswith("/plan")


class IdentityFromHub:
    """An app's middleware, inside `JoinKeyGuard`: the identity the hub sent, into the scope.
    Only the hub reaches an app (the join key), and the hub drops the browser's own copy."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            scope.pop(SCOPE_KEY, None)
            for name, value in scope.get("headers", ()):
                if name == HEADER.encode():
                    scope[SCOPE_KEY] = Identity.decode(value.decode("latin-1"))
                    break
            who = scope.get(SCOPE_KEY)
            ACTING.set(who)
            # The hub lets the Assistant reach plan paths only; each app holds that line too.
            if (
                who is not None
                and who.kind == "assistant"
                and (
                    scope["type"] == "websocket"
                    or not assistant_may(scope["app"], scope["method"], scope["path"])
                )
            ):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"detail": ASSISTANT_REFUSED}, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
