import json

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers import oci
from omnikrux.infra.providers.base import Found, Stored
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

CREDS = {"kind": "oci", "tenancy": "ocid1.tenancy.x", "regions": ["eu-frankfurt-1", "uk-london-1"]}
QUERY = "https://query.{}.oci.oraclecloud.com/20180409/resources?limit=1000"
IAAS = "https://iaas.eu-frankfurt-1.oraclecloud.com"
OBJ = "https://objectstorage.eu-frankfurt-1.oraclecloud.com"


def item(kind, ident, name, state="AVAILABLE", comp="ocid1.compartment.a", **extra):
    return {"resourceType": kind, "identifier": ident, "displayName": name, "lifecycleState": state,
            "compartmentId": comp, **extra}  # fmt: skip


async def test_search_maps_kinds_states_tags_scopes_and_signs_every_request():
    items = [
        item("Instance", "i1", "web", "RUNNING", freeformTags={"env": "prod"},
             definedTags={"ns": {"owner": "me"}}, timeCreated="2026-01-01T00:00:00Z"),
        item("Bucket", "b1", "logs", "ACTIVE", comp="ocid1.compartment.b"),
        item("ClustersCluster", "c1", "k8s"), item("Widget", "w1", "w")]  # fmt: skip
    http = FakeHttp(
        {
            QUERY.format("eu-frankfurt-1"): {"items": items},
            QUERY.format("uk-london-1"): {"items": []},
            f"{OBJ}/n/": '"ns1"',
            f"{OBJ}/n/ns1/b/logs": {"publicAccessType": "NoPublicAccess"},
        }
    )
    got = await oci.collect(make_ctx(CREDS, http))
    by = {r.name: r for r in got.resources}
    assert (
        by["web"].kind == "vm"
        and by["web"].state == "running"
        and by["web"].region == "eu-frankfurt-1"
    )
    assert by["web"].tags == {"env": "prod", "ns.owner": "me"}
    assert by["logs"].scope == "ocid1.compartment.b" and by["k8s"].kind == "kubernetes"
    assert by["w"].kind is None and got.scopes == 2
    assert all(c[2] == {"authorization": "signed"} for c in http.calls)
    assert json.loads(http.calls[0][3])["query"] == "query all resources"


async def test_search_follows_every_page():
    first = QUERY.format("eu-frankfurt-1")
    http = FakeHttp(
        {
            first: ({"items": [item("Vcn", "v1", "a")]}, "tok/2"),
            first + "&page=tok%2F2": {"items": [item("Vcn", "v2", "b")]},
            QUERY.format("uk-london-1"): {"items": []},
        }
    )
    got = await oci.collect(make_ctx(CREDS, http))
    assert [r.name for r in got.resources] == ["a", "b"]
    pages = [c for c in http.calls if c[0] == "POST"]
    assert len(pages) == 3 and all(c[2] for c in http.calls)  # each page signed on its own


async def test_region_denied_is_a_problem_all_denied_raises():
    ok = {"items": [item("Vcn", "v1", "net")]}
    http = FakeHttp(
        {
            QUERY.format("eu-frankfurt-1"): ok,
            QUERY.format("uk-london-1"): CloudError("no", status=403),
        }
    )
    got = await oci.collect(make_ctx(CREDS, http))
    assert got.problems == ["Region uk-london-1: grant read access to this tenancy in uk-london-1."]
    assert got.unread_regions == {"uk-london-1"}  # its stored rows are kept
    http = FakeHttp({QUERY.format("eu-frankfurt-1"): CloudError("no", status=403), QUERY.format("uk-london-1"): CloudError("no", status=401)})  # fmt: skip
    with pytest.raises(CloudError):
        await oci.collect(make_ctx(CREDS, http))


async def test_security_list_detail_and_bucket_public():
    sl = {"lifecycleState": "AVAILABLE", "ingressSecurityRules": [
        {"protocol": "6", "source": "0.0.0.0/0", "tcpOptions": {"destinationPortRange": {"min": 22, "max": 22}}}],
        "egressSecurityRules": [{"protocol": "all", "destination": "0.0.0.0/0"}]}  # fmt: skip
    http = FakeHttp({f"{IAAS}/20160918/securityLists/sl1": sl})
    got = await oci.detail(
        make_ctx(CREDS, http),
        Stored("sl1", "sl", "SecurityList", "firewall", "c", "eu-frankfurt-1"),
    )
    assert got.sections[0]["rows"] == [
        ["In", "Allow TCP 22 from 0.0.0.0/0"],
        ["Out", "Allow all to 0.0.0.0/0"],
    ]
    base = "https://objectstorage.eu-frankfurt-1.oraclecloud.com"
    http = FakeHttp(
        {f"{base}/n/": '"ns1"', f"{base}/n/ns1/b/logs": {"publicAccessType": "ObjectRead"}}
    )
    got = await oci.detail(
        make_ctx(CREDS, http), Stored("b1", "logs", "Bucket", "bucket", "c", "eu-frankfurt-1")
    )
    assert got.facts == {"public": True}
    assert (await oci.detail(make_ctx(CREDS, http), Stored("n", "n", "NetworkLoadBalancer", "lb", "c", "eu-frankfurt-1"))).rich is False  # fmt: skip


def test_compartments_that_share_a_name_are_told_apart_by_their_path():
    from omnikrux.infra.providers.oci import _compartments

    def comp(ocid, name, parent):
        return Found(ocid, name, "Compartment", "other", parent, None, None, {})

    out = [comp("c.shop", "shop", "t"), comp("c.data", "data", "t"),
           comp("c.sd", "dev", "c.shop"), comp("c.dd", "dev", "c.data")]  # fmt: skip
    assert _compartments(out) == {"c.shop": "shop", "c.data": "data", "c.sd": "shop/dev",
                                  "c.dd": "data/dev"}  # fmt: skip


async def test_an_identity_domain_list_that_stops_short_is_not_read(monkeypatch):
    pages = {1: {"Resources": [{"id": "u1"}], "totalResults": 3}, 2: {"totalResults": 3}}

    async def send(ctx, method, url, action, body=b""):
        return pages[int(url.rsplit("=", 1)[1])]

    monkeypatch.setattr(oci, "_send", send)
    with pytest.raises(CloudError, match="stopped after 1 of 3"):
        await oci._scim(None, "https://d/admin/v1/Users?count=500", "read Users")
    pages[2] = {"Resources": [{"id": "u2"}, {"id": "u3"}], "totalResults": 3}
    assert [r["id"] for r in await oci._scim(None, "https://d/x?count=500", "read")] == [
        "u1",
        "u2",
        "u3",
    ]
    pages[2] = {"Resources": [{"id": "u3"}], "totalResults": 2}  # one was deleted between pages
    with pytest.raises(CloudError, match="changed the list"):
        await oci._scim(None, "https://d/x?count=500", "read")
