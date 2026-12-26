"""Which role each Monitoring route needs. Monitoring grants cover the whole app.

A read needs Viewer and a change needs Admin (sources, projects, tools and setup) unless it is
listed here, so a new route is closed until someone decides otherwise."""

from fastapi import Request

from omnikrux.monitoring.alerts.tool.prometheus_rule import KIND_KEY as RULE_KIND
from omnikrux.security.identity import identity_of, require

_API = "/api/monitoring"

# POSTs that only read.
VIEWER = frozenset(
    ("POST", _API + path) for path in ("/query", "/query/batch", "/query/why-empty", "/export")
)
# Dashboards, alert rules and silences.
OPERATOR = frozenset(
    (method, _API + path)
    for method, path in (
        ("POST", "/dashboards"),
        ("POST", "/dashboards/copy"),
        # The assistant's dry runs: the write's own role, since they run its checks.
        ("POST", "/dashboards/plan"),
        ("POST", "/dashboards/{id}/plan"),
        ("POST", "/alerts/rules/plan"),
        ("POST", "/alerts/rules/{id}/plan"),
        ("POST", "/alerts/silences/plan"),
        ("POST", "/dashboards/{from_id}/copy/plan"),
        ("POST", "/dashboards/{id}/versions/{v}/restore/plan"),
        ("POST", "/dashboards/{id}/delete/plan"),
        ("POST", "/alerts/rules/{id}/pause/plan"),
        ("POST", "/alerts/rules/{id}/resume/plan"),
        ("POST", "/alerts/rules/{id}/delete/plan"),
        ("POST", "/alerts/silences/{kind}/{id}/end/plan"),
        ("PUT", "/dashboards/{id}"),
        ("DELETE", "/dashboards/{id}"),
        ("POST", "/dashboards/{id}/versions/{v}/restore"),
        ("POST", "/dashboards/{id}/update-from-source/preview"),
        ("POST", "/dashboards/{id}/update-from-source"),
        ("POST", "/alerts/rules"),
        ("PUT", "/alerts/rules/{id}"),
        ("DELETE", "/alerts/rules/{id}"),
        ("POST", "/alerts/rules/{id}/pause"),
        ("POST", "/alerts/rules/{id}/resume"),
        ("POST", "/alerts/rules/{id}/attach"),
        ("POST", "/alerts/targets/{target_id}/sync"),
        ("POST", "/alerts/dry-run"),
        ("POST", "/alerts/silences/preview"),
        ("POST", "/alerts/silences"),
        ("DELETE", "/alerts/silences/{kind}/{id}"),
        ("POST", "/import/preview"),  # a Grafana as entered also needs Admin (importing.py)
        ("POST", "/import/commit"),
        # Incidents (X196): open by hand, take, note, how bad, close. Settings stay Admin.
        ("POST", "/incidents"),
        ("POST", "/incidents/{id}/take"),
        ("POST", "/incidents/{id}/notes"),
        ("PUT", "/incidents/{id}/severity"),
        ("POST", "/incidents/{id}/close"),
        ("PUT", "/incidents/{id}/status-page"),  # M25 (the page itself is Admin)
        ("PUT", "/checks/report"),  # the monthly uptime mail (M29)
        ("POST", "/checks/report/send"),
        ("POST", "/checks/{id}/run"),  # a check now (a change of one is Admin: it calls an address)
        # Plain servers (M26): they only send to OmniKrux, nothing is called.
        ("POST", "/servers"),
        ("PUT", "/servers/{id}"),
        ("DELETE", "/servers/{id}"),
        ("POST", "/servers/{id}/key"),
    )
)
# Reads that probe a cluster for tools: part of setup.
ADMIN_READS = frozenset(
    {
        ("GET", _API + "/discovery/{cluster_id}"),
        ("GET", _API + "/assistant/pod-data/{cluster_id}"),
        ("GET", _API + "/incidents/channels"),  # the settings page picks from them
    }
)


def role_for(method: str, path: str) -> str:
    key = (method, path)
    if key in OPERATOR:
        return "operator"
    if key in VIEWER or (method in ("GET", "HEAD") and key not in ADMIN_READS):
        return "viewer"
    return "admin"


def _no_sign_in(request: Request) -> bool:
    """The all-in-one process (tests, running from source) has no hub, so no one to check. A
    Monitoring app behind a hub has a join key, and there a missing identity is refused."""
    return identity_of(request) is None and not request.app.state.settings.join_key


def need(request: Request, role: str) -> None:
    if not _no_sign_in(request):
        require(request, "monitoring", role)


async def check_role(request: Request) -> None:
    need(request, role_for(request.method, request.scope["route"].path))


async def check_action_role(request: Request) -> None:
    """The reviews applied at /api/actions/monitoring-...: an alert rule's is the Operator's,
    installing, removing and contact points are the Admin's."""
    if request.method == "DELETE":  # closes the caller's own review
        return need(request, "viewer")
    plan_id = request.path_params.get("plan_id")
    stored = request.app.state.plans.peek(plan_id) if plan_id else None
    if plan_id and (stored is None or stored.target.kind_key == RULE_KIND):
        return need(request, "operator")  # an unknown or expired plan then answers 404
    need(request, "admin")
