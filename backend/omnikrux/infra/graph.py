"""The graph inside a state (L22): every resource of an environment's state a node, a line from
each to what it depends on, as the state file records it. Read only."""

import re
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from omnikrux.infra import decisions
from omnikrux.infra.engine.tofu import key_of
from omnikrux.infra.environments import environment_dict, environment_or_404, of_state, state_of
from omnikrux.infra.models import Drift, Resource, SplitMember
from omnikrux.infra.routes import Session, fail

router = APIRouter()

FOLD_ABOVE = 300
COLUMNS = ("outside", "network", "blocks", "running", "users")
# the inventory's neutral kind decides first, then the resource type's prefix; the rest is "blocks"
BY_KIND = {
    "network": "network", "firewall": "network", "dns_zone": "network",
    "disk": "blocks", "database": "blocks", "bucket": "blocks", "certificate": "blocks",
    "vm": "running", "kubernetes": "running", "load_balancer": "users",
}  # fmt: skip
BY_TYPE = (
    ("users", re.compile(
        r"aws_(lb|alb|elb|api_gateway|apigatewayv2|cloudfront)(_|$)"
        r"|azurerm_(lb|application_gateway|cdn|frontdoor|api_management)(_|$)"
        r"|google_compute_(global_)?(forwarding_rule|url_map|target_)"
        r"|oci_(load_balancer|apigateway)_|hcloud_load_balancer|digitalocean_loadbalancer")),
    ("running", re.compile(
        r"aws_(instance|spot_instance_request|autoscaling_group|lambda_function|ecs_|eks_)"
        r"|azurerm_(linux_|windows_)?(virtual_machine|function_app|web_app)"
        r"|azurerm_(kubernetes_cluster|container_(app|group))"
        r"|google_(compute_instance|container_(cluster|node_pool)|cloudfunctions|cloud_run)"
        r"|oci_(core_instance|containerengine|functions)|hcloud_server"
        r"|proxmox_virtual_environment_(vm|container)(_|$)"
        r"|vsphere_virtual_machine(_|$)"
        r"|digitalocean_(droplet(_autoscale)?|kubernetes|app)(_|$)")),
    ("network", re.compile(
        r"aws_(vpc|subnet|security_group|iam_|route|internet_gateway|nat_gateway|eip"
        r"|egress_only|network_)"
        r"|azurerm_(virtual_network|subnet|network_|public_ip|nat_gateway|route|dns_"
        r"|private_(dns|endpoint)|role_|user_assigned_identity|resource_group)"
        r"|google_(compute_(network|subnetwork|firewall|router|address|global_address)"
        r"|dns_|service_account|project_iam)"
        r"|oci_(core_(vcn|subnet|network_security|route_table|internet_gateway|nat_gateway"
        r"|security_list)|dns_|identity_)"
        r"|hcloud_(network|firewall|floating_ip|primary_ip|ssh_key|placement_group)"
        r"|proxmox_(sdn_|network_|virtual_environment_(cluster_)?firewall)"
        r"|vsphere_(distributed_(virtual_switch|port_group)|host_(port_group|virtual_switch))"
        r"|digitalocean_(vpc|firewall|domain|record|reserved_ip|ssh_key|certificate)(_|$)"
        r"|cloudflare_(zone|dns_record|certificate_pack)(_|$)")),
)  # fmt: skip


def column_of(type_: str, kind: str | None) -> str:
    if kind in BY_KIND:
        return BY_KIND[kind]
    return next((column for column, words in BY_TYPE if words.match(type_)), "blocks")


def read_state(state: dict) -> tuple[dict[str, dict], dict[str, set[str]], int]:
    """Address to node, what each address depends on, and how many dependencies point outside."""
    nodes: dict[str, dict] = {}
    deps: dict[str, set[str]] = {}
    for resource in state.get("resources") or []:
        # instance keys (`module.a["x"]`) are left off: dependencies name resources without them
        module = re.sub(r"\[[^\]]*\]", "", resource.get("module") or "")
        external = resource.get("mode") == "data"
        address = ".".join(
            part
            for part in (module, "data" if external else "", resource["type"], resource["name"])
            if part
        )
        node = nodes.setdefault(address, {
            "id": address, "type": resource["type"], "name": resource["name"], "count": 0,
            "external": external, "native": set(),
        })  # fmt: skip
        for instance in resource.get("instances") or []:
            node["count"] += 1
            attributes = instance.get("attributes") or {}
            node["native"].update(
                value.lower()
                for value in (attributes.get("id"), attributes.get("arn"))
                if isinstance(value, str) and value
            )
            deps.setdefault(address, set()).update(instance.get("dependencies") or [])
    outside = 0
    for address, found in deps.items():
        outside += len(found - nodes.keys())
        deps[address] = (found & nodes.keys()) - {address}
    return nodes, deps, outside


def fold(nodes: list[dict], edges: set[tuple[str, str]]) -> tuple[list[dict], set]:
    """Same-type siblings as one node with a count."""
    groups: dict[tuple, list[dict]] = {}
    for node in nodes:
        groups.setdefault((node["type"], node["column"], node["external"]), []).append(node)
    out, renamed = [], {}
    for (type_, column, external), group in groups.items():
        if len(group) == 1:
            out.append(group[0])
            continue
        id_ = f"{'data.' if external else ''}{type_}.* ({column})"
        renamed |= {node["id"]: id_ for node in group}
        out.append(group[0] | {
            "id": id_, "name": type_, "resource_id": None,
            "count": sum(node["count"] for node in group),
            "drift": sum(node["drift"] for node in group),
        })  # fmt: skip
    edges = {(renamed.get(a, a), renamed.get(b, b)) for a, b in edges}
    return out, {(a, b) for a, b in edges if a != b}


def mark_drift(nodes: dict[str, dict], rows: list[Drift]) -> None:
    """Each pending decision counts on the resource its field names, else on one block of its key:
    its own (`web`, not `web__subnets`); of several with that name, the one of the drifted kind,
    then the one the inventory knows."""
    for row in rows:
        named = [n for n in nodes.values()
                 if row.field and row.field.startswith(n["id"] + ".")]  # fmt: skip
        keyed = [n for n in nodes.values() if not n["external"] and key_of(n["id"]) == row.key]
        main = [n for n in keyed if "__" not in n["name"]]
        column = BY_KIND.get(row.resource_type)
        best = sorted(
            main or keyed, key=lambda n: (n["column"] != column, n["resource_id"] is None)
        )
        for node in named or best[:1]:
            node["drift"] += 1


async def resource_ids(session, environment, nodes: dict[str, dict]) -> dict[str, str]:
    """Address to the inventory row: where Write the code put it, else by its id in the state."""
    members = await session.execute(of_state(environment.id, SplitMember))
    found = {member.address: member.resource_id for member in members.scalars() if member.address}
    exact: dict[str, str] = {}
    tails: dict[str, str | None] = {}  # None: two rows end the same way, so it names neither
    rows = await session.execute(
        select(Resource.id, Resource.native_id).where(
            Resource.account_id.in_(environment_dict(environment)["account_ids"])
        )
    )
    for id_, native in rows:
        parts = native.lower().split("/")
        exact[native.lower()] = id_
        for start in range(1, len(parts)):
            tail = "/".join(parts[start:])
            tails[tail] = id_ if tails.get(tail, id_) == id_ else None
    for address, node in nodes.items():
        if address not in found and not node["external"]:
            values = sorted(node["native"], key=len, reverse=True)  # the ARN before the short id
            hit = next((exact[v] for v in values if v in exact), None)
            # a resource with an ARN is known by it: its short name also ends other rows' ids
            if not hit and not any(v.startswith("arn:") for v in values):
                hit = next((tails[v] for v in values if tails.get(v)), None)
            if hit:
                found[address] = hit
    return found


@router.get("/environments/{environment_id}/graph")
async def get_graph(
    environment_id: str,
    request: Request,
    session: Session,
    how: Annotated[Literal["auto", "on", "off"], Query(alias="fold")] = "auto",
) -> dict:
    environment = await environment_or_404(session, environment_id)
    found, deps, outside = read_state(state_of(request, environment))
    if not found:
        raise fail(409, "no_state", "This environment has no state yet.")
    ids = await resource_ids(session, environment, found)
    kinds = dict(
        (
            await session.execute(
                select(Resource.id, Resource.kind).where(Resource.id.in_(set(ids.values())))
            )
        ).all()
    )
    for address, node in found.items():
        node["resource_id"] = ids.get(address) if ids.get(address) in kinds else None
        node["column"] = (
            "outside" if node["external"] else column_of(node["type"], kinds.get(ids.get(address)))
        )
        node["drift"] = 0
    # what uses the running things: nothing refers to it, and it refers to one, even the long way
    referred = set().union(*deps.values())
    for a, to in deps.items():
        node = found[a]
        if a in referred or node["external"] or node["column"] == "running":
            continue
        if any(found[b]["column"] == "running" for b in to):
            node["column"] = "users"
    # The state lists every ancestor, not only what the code names: leave out what is already
    # reached through another line, as `tofu graph` does.
    # shortcut: a direct reference that is also reached the long way loses its own line; read the
    # code's references if users miss one
    edges = {
        (a, b) for a, to in deps.items() for b in to - set().union(*(deps.get(d, ()) for d in to))
    }
    if decisions.showing(environment):
        rows = await session.scalars(
            select(Drift).where(Drift.environment_id == environment.id, Drift.outcome == "pending")
        )
        mark_drift(found, list(rows))
    folded = how == "on" or (how == "auto" and len(found) > FOLD_ABOVE)
    nodes = list(found.values())
    if folded:
        nodes, edges = fold(nodes, edges)
    nodes.sort(key=lambda n: (COLUMNS.index(n["column"]), n["type"], n["name"], n["id"]))
    notes = []
    if outside:
        notes.append(
            f"{outside} {'reference points' if outside == 1 else 'references point'} to something "
            "that is not in this state, so no line is drawn for it."
        )
    return {
        "nodes": [{k: v for k, v in node.items() if k != "native"} for node in nodes],
        "edges": [{"from": a, "to": b} for a, b in sorted(edges)],
        "folded": folded,
        "notes": notes,
    }
