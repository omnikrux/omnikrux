"""G6b: the Kubernetes app tells Compliance, per cluster, whether a change waits for a second
person (through the hub relay, read only)."""

from types import SimpleNamespace

from fastapi import HTTPException

from omnikrux.clusters.models import Environment
from omnikrux.kube.tokens import ClusterUnavailable
from omnikrux.kubernetes.main import evidence


def request(on, clusters=(), approvals=True):
    async def compliance_on() -> bool:
        if isinstance(on, Exception):
            raise on
        return on

    async def listed():
        if isinstance(clusters, Exception):
            raise clusters
        return list(clusters)

    state = SimpleNamespace(
        compliance_on=compliance_on,
        registry=SimpleNamespace(list=listed),
        approvals=object() if approvals else None,
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


def cluster(id_, environment):
    return SimpleNamespace(id=id_, name=id_.upper(), environment=environment)


CLUSTERS = [cluster("p", Environment.PRODUCTION), cluster("d", Environment.DEVELOPMENT),
            cluster("u", Environment.UNKNOWN)]  # fmt: skip


async def test_only_production_waits_and_only_while_compliance_mode_is_on():
    got = await evidence(request(True, CLUSTERS))
    rows = {c["id"]: (c["environment"], c["second_approver"]) for c in got["clusters"]}
    assert rows == {"p": ("production", True), "d": ("development", False),
                    "u": ("unknown", False)}  # fmt: skip
    assert got["read_at"]
    off = await evidence(request(False, CLUSTERS))
    assert not any(c["second_approver"] for c in off["clusters"])
    no_store = await evidence(request(True, CLUSTERS, approvals=False))
    assert not any(c["second_approver"] for c in no_store["clusters"])


async def test_an_unknown_switch_or_cluster_list_is_an_error_in_words():
    down = HTTPException(503, {"code": "compliance_unknown", "message": "Not known."})
    assert await evidence(request(down, CLUSTERS)) == {"error": "Not known."}
    got = await evidence(request(True, ClusterUnavailable("down")))
    assert got == {"error": "The cluster list couldn't be read from the hub."}
