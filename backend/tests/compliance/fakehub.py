"""A hub that serves the internal routes Compliance calls, on loopback, and records them."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request

from omnikrux.security.identity import HEADER as PERSON


@dataclass
class FakeHub:
    heartbeats: list[dict] = field(default_factory=list)
    audit: list[dict] = field(default_factory=list)
    finished: list[dict] = field(default_factory=list)
    notices: list[dict] = field(default_factory=list)
    clusters: list[dict] = field(default_factory=list)
    audit_down: bool = False
    facts: dict | None = None  # GET /internal/compliance; None: a hub that does not share them
    facts_refused: tuple[int, dict] | None = None
    fact_reads: list[bool] = field(default_factory=list)  # each read: was a person named
    turned_on: list[dict] = field(default_factory=list)
    on_refused: tuple[int, dict] | None = None
    holds: list[dict] = field(default_factory=list)  # audit-period starts told to the hub
    hold_down: bool = False
    audit_refused: bool = False  # the person may not read the audit records
    # The relay to the Kubernetes app: cluster id to its summary, or (status, detail) refused;
    # a cluster missing here is answered as the relay does when the app is not installed.
    security: dict = field(default_factory=dict)
    cloud: dict | tuple | None = None  # the relay to the Cloud app; None: not installed
    channel: str | None = None  # the default delivery channel's name; None: only the bell
    notify_down: bool = False
    relayed: list[tuple[str, bool]] = field(default_factory=list)  # each relay: path, person
    # GET /internal/compliance/access; None: nobody, with a directory read just now
    access: dict | tuple | None = None
    # The relay to each cluster's RBAC bindings; a cluster missing here has none
    bindings: dict = field(default_factory=dict)
    iam: dict | tuple | None = None  # the relay to the Cloud app's IAM principals
    # GET /internal/compliance/changes: the records, or (status, detail) refused
    changes: list[dict] | tuple = field(default_factory=list)
    changes_page: int = 0  # how many records a page holds; 0: one page
    changes_fail_after: int | None = None  # this page number and later answer 503
    asked_changes: list[dict] = field(default_factory=list)  # each read's query
    kube_evidence: dict | tuple | None = None  # the relay to Kubernetes; None: not installed
    cloud_evidence: dict | tuple | None = None  # the relay to Cloud; None: not installed
    asked_plans: list[list[str]] = field(default_factory=list)
    # The relays to Monitoring's and Calendar's evidence; None: not installed
    alerting: dict | tuple | None = None
    on_call: dict | tuple | None = None
    secops: dict | tuple | None = None  # the relay to Security's evidence; None: not installed
    team: list[dict] = field(default_factory=lambda: [
        {"id": "u-ada", "name": "Ada Admin", "email": "ada@example.com"},
        {"id": "u-bob", "name": "Bob Builder", "email": "bob@example.com"},
        {"id": "u-bo2", "name": "Bob Builder", "email": "bob2@example.com"},
    ])  # GET /internal/team, who can be given work  # fmt: skip
    team_down: bool = False

    def now(self) -> str:
        return datetime.now(UTC).isoformat()

    def _relay(self, request: Request, answer):
        self.relayed.append((request.url.path, PERSON in request.headers))
        if answer is None:
            raise HTTPException(
                404, {"code": "app_not_installed", "message": "That app is not installed."}
            )
        if isinstance(answer, tuple):
            raise HTTPException(*answer)
        return answer

    def app(self) -> FastAPI:
        api = FastAPI()
        hub = self

        @api.post("/internal/apps/heartbeat")
        async def beat(request: Request) -> dict:
            hub.heartbeats.append(await request.json())
            return {"hub_version": "0.2.0", "state": "running"}

        @api.get("/internal/clusters")
        async def clusters() -> list[dict]:
            return hub.clusters

        @api.get("/internal/team")
        async def team() -> dict:
            if hub.team_down:
                raise HTTPException(503)
            return {"people": hub.team}

        @api.get("/internal/compliance")
        async def compliance(request: Request) -> dict:
            hub.fact_reads.append(PERSON in request.headers)
            if hub.facts_refused:
                raise HTTPException(*hub.facts_refused)
            if hub.facts is None:
                raise HTTPException(404)
            return hub.facts

        @api.get("/internal/relay/kubernetes/security/{cluster_id}")
        async def cluster_security(cluster_id: str, request: Request) -> dict:
            return hub._relay(request, hub.security.get(cluster_id))

        @api.get("/internal/relay/infra/security")
        async def cloud_security(request: Request) -> dict:
            return hub._relay(request, hub.cloud)

        @api.get("/internal/compliance/access")
        async def access() -> dict:
            if isinstance(hub.access, tuple):
                raise HTTPException(*hub.access)
            if hub.access is not None:
                return hub.access
            directory = {"provider": "entra", "read_at": hub.now(), "error": None, "failed_at": None,
                         "groups": {}, "people": []}  # fmt: skip
            return {"users": [], "grants": [], "tokens": [], "directory": directory}

        @api.get("/internal/relay/kubernetes/access/{cluster_id}")
        async def cluster_access(cluster_id: str, request: Request) -> dict:
            empty = {"read_at": hub.now(), "items": [], "truncated": False}
            return hub._relay(request, hub.bindings.get(cluster_id, empty))

        @api.get("/internal/relay/infra/access")
        async def cloud_access(request: Request) -> dict:
            return hub._relay(request, hub.iam)

        @api.get("/internal/compliance/changes")
        async def changes(request: Request) -> dict:
            hub.asked_changes.append(dict(request.query_params))
            if hub.audit_refused and PERSON in request.headers:
                raise HTTPException(403)
            if isinstance(hub.changes, tuple):
                raise HTTPException(*hub.changes)
            at = int(request.query_params.get("after") or 0)
            if (
                hub.changes_fail_after is not None
                and at >= hub.changes_fail_after * hub.changes_page
            ):
                raise HTTPException(503)
            size = hub.changes_page or len(hub.changes) or 1
            more = at + size < len(hub.changes)
            return {"read_at": hub.now(), "changes": hub.changes[at : at + size], "sessions": [],
                    "next": str(at + size) if more else None, "truncated": more}  # fmt: skip

        @api.get("/internal/relay/kubernetes/evidence")
        async def kube_evidence(request: Request) -> dict:
            return hub._relay(request, hub.kube_evidence)

        @api.post("/internal/relay/infra/evidence")
        async def cloud_evidence(request: Request) -> dict:
            hub.asked_plans.append((await request.json())["plans"])
            return hub._relay(request, hub.cloud_evidence)

        @api.get("/internal/relay/monitoring/evidence")
        async def alerting_evidence(request: Request) -> dict:
            return hub._relay(request, hub.alerting)

        @api.get("/internal/relay/secops/evidence")
        async def secops_evidence(request: Request) -> dict:
            return hub._relay(request, hub.secops)

        @api.get("/internal/relay/calendar/evidence")
        async def calendar_evidence(request: Request) -> dict:
            return hub._relay(request, hub.on_call)

        @api.post("/internal/compliance/on")
        async def turn_on(request: Request) -> dict:
            hub.turned_on.append(
                {"body": await request.json(), "person": PERSON in request.headers}
            )
            if hub.on_refused:
                raise HTTPException(*hub.on_refused)
            assert hub.facts is not None
            hub.facts["on"] = True
            return {"on": True}

        @api.post("/internal/compliance/audit-hold")
        async def hold(request: Request) -> dict:
            if hub.hold_down:
                raise HTTPException(503)
            hub.holds.append(await request.json())
            return {"ok": True}

        @api.get("/internal/compliance/audit")
        async def period_audit() -> dict:
            if hub.audit_refused:
                raise HTTPException(403)
            return {"records": [{"id": 1}], "chain": {"intact": True}, "next": None}

        @api.post("/internal/audit")
        async def begin(request: Request) -> dict:
            if hub.audit_down:
                raise HTTPException(503, {"reason": "the audit log is full"})
            hub.audit.append(await request.json())
            return {"id": len(hub.audit)}

        @api.post("/internal/audit/{record_id}/finish")
        async def finish(record_id: int, request: Request) -> dict:
            hub.finished.append({"id": record_id, **await request.json()})
            return {"finished": True}

        @api.get("/internal/channels")
        async def channels() -> dict:
            found = [{"id": "omnikrux", "kind": "omnikrux", "name": "Bell", "is_default": True}]
            if hub.channel:
                found[0]["is_default"] = False
                found.append({"id": "c1", "kind": "email", "name": hub.channel, "is_default": True})
            return {"channels": found, "default_id": found[-1]["id"]}

        @api.post("/internal/notify")
        async def notify(request: Request) -> dict:
            if hub.notify_down:
                raise HTTPException(503)
            hub.notices.append(await request.json())
            return {"sent": True}

        return api
