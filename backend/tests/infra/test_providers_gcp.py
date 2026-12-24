import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers import gcp
from omnikrux.infra.providers.base import Stored
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

CRM = "https://cloudresourcemanager.googleapis.com/v1/projects?filter=lifecycleState:ACTIVE"
ASSET = (
    "https://cloudasset.googleapis.com/v1/projects/{}:searchAllResources?pageSize=500&readMask=*"
)
IAM = "https://cloudasset.googleapis.com/v1/projects/{}:searchAllIamPolicies?pageSize=500&query=policy%3A%28allUsers%20OR%20allAuthenticatedUsers%29"
OWNERS = "https://cloudasset.googleapis.com/v1/projects/{}:searchAllIamPolicies?pageSize=500&query=policy%3Aroles/owner"
CREDS = {"kind": "bearer", "token": "tok", "project": "p1"}
COMPUTE = "https://compute.googleapis.com/compute/v1/projects/p2"
OFF = CloudError("off", status=403, code="SERVICE_DISABLED")


def projects(*ids):
    return {"projects": [{"projectId": i} for i in ids]}


async def test_asset_search_maps_kinds_states_pages_and_public_buckets():
    page1 = {"results": [{"name": "//compute.googleapis.com/projects/p1/zones/z/instances/web",
                          "assetType": "compute.googleapis.com/Instance", "displayName": "web",
                          "location": "z", "state": "TERMINATED", "labels": {"env": "prod"},
                          "additionalAttributes": {"internalIPs": ["10.0.0.2"]}}],
             "nextPageToken": "t2"}  # fmt: skip
    page2 = {"results": [{"name": "//storage.googleapis.com/logs", "assetType": "storage.googleapis.com/Bucket"},
                         {"name": "//x.googleapis.com/things/1", "assetType": "x.googleapis.com/Thing"}]}  # fmt: skip
    http = FakeHttp({CRM: projects("p1"), ASSET.format("p1"): page1, ASSET.format("p1") + "&pageToken=t2": page2,
                     IAM.format("p1"): {"results": [{"resource": "//storage.googleapis.com/logs"}]},
                     OWNERS.format("p1"): {"results": []}})  # fmt: skip
    got = await gcp.collect(make_ctx(CREDS, http))
    by = {r.name: r for r in got.resources}
    assert by["web"].kind == "vm" and by["web"].state == "stopped" and by["web"].ips == ["10.0.0.2"]
    assert by["logs"].facts == {"public": True} and by["logs"].scope == "p1"
    assert by["1"].kind is None and got.scopes == 1 and not got.notices
    assert http.calls[0][2]["Authorization"] == "Bearer tok"


async def test_asset_api_off_gives_notice_and_lists_core_types_directly():
    routes = {CRM: projects("p2"), ASSET.format("p2"): OFF,
              f"{COMPUTE}/aggregated/instances": {"items": {"zones/europe-west1-b": {"instances": [
                  {"name": "vm1", "status": "RUNNING", "disks": [{}, {}],
                   "networkInterfaces": [{"networkIP": "10.0.0.3", "accessConfigs": [{"natIP": "1.2.3.4"}]}]}]}}},
              f"{COMPUTE}/aggregated/disks": {"items": {"zones/eu-a": {"warning": {}}}},
              f"{COMPUTE}/global/networks": {"items": [{"name": "default"}]},
              f"{COMPUTE}/global/firewalls": {"items": [{"name": "open", "sourceRanges": ["0.0.0.0/0"],
                                                        "allowed": [{"IPProtocol": "6", "ports": ["22"]}]}]},
              f"{COMPUTE}/global/sslCertificates": {},
              f"{COMPUTE}/aggregated/forwardingRules": {"items": {}},
              "https://sqladmin.googleapis.com/v1/projects/p2/instances": {},
              "https://container.googleapis.com/v1/projects/p2/locations/-/clusters": {"clusters": [{"name": "k", "location": "eu-a", "status": "RUNNING"}]},
              "https://dns.googleapis.com/dns/v1/projects/p2/managedZones": {},
              "https://storage.googleapis.com/storage/v1/b?project=p2": {"items": [{"name": "bkt"}]}}  # fmt: skip
    got = await gcp.collect(make_ctx(CREDS, FakeHttp(routes)))
    assert [n.code for n in got.notices] == ["search_off"] and "project p2" in got.notices[
        0
    ].message
    by = {r.name: r for r in got.resources}
    assert (
        by["vm1"].native_id
        == "//compute.googleapis.com/projects/p2/zones/europe-west1-b/instances/vm1"
    )
    assert all(r.cells["project"] == "p2" for r in got.resources)  # the split groups by it
    assert by["open"].facts == {"open_ports": [22]} and by["open"].cells["open_to_internet"] == "22"
    assert (
        by["vm1"].facts == {"disks": 2}
        and by["vm1"].ips == ["10.0.0.3", "1.2.3.4"]
        and by["vm1"].region == "europe-west1"
    )
    assert (
        by["default"].kind == "network"
        and by["k"].kind == "kubernetes"
        and by["bkt"].kind == "bucket"
    )


async def test_forbidden_project_is_a_problem():
    http = FakeHttp({CRM: projects("p3"), ASSET.format("p3"): CloudError("no", status=403)})
    got = await gcp.collect(make_ctx(CREDS, http))
    assert got.problems == ["Project p3: Grant Viewer (or Cloud Asset Viewer) on project p3."]
    http = FakeHttp({CRM: projects("p3"), ASSET.format("p3"): CloudError("boom", status=500)})
    with pytest.raises(CloudError):
        await gcp.collect(make_ctx(CREDS, http))


async def test_firewall_detail_and_bucket_public():
    fw = {
        "direction": "INGRESS",
        "sourceRanges": ["0.0.0.0/0"],
        "allowed": [{"IPProtocol": "tcp", "ports": ["80", "443"]}],
    }
    http = FakeHttp({f"{COMPUTE}/global/firewalls/allow-web": fw})
    name = "//compute.googleapis.com/projects/p2/global/firewalls/allow-web"
    got = await gcp.detail(
        make_ctx(CREDS, http),
        Stored(name, "allow-web", "compute.googleapis.com/Firewall", "firewall", "p2", "global"),
    )
    assert got.sections[0]["rows"] == [["In", "Allow TCP 80, 443 from 0.0.0.0/0"]]
    b = "https://storage.googleapis.com/storage/v1/b/logs"
    http = FakeHttp({b: {"location": "EU"}, b + "/iam": {"bindings": [{"members": ["allUsers"]}]}})
    got = await gcp.detail(
        make_ctx(CREDS, http),
        Stored(
            "//storage.googleapis.com/logs",
            "logs",
            "storage.googleapis.com/Bucket",
            "bucket",
            "p2",
            None,
        ),
    )
    assert got.facts == {"public": True}


async def test_fallback_skips_an_api_that_is_off_and_lists_the_rest():
    def routes(compute_answer):
        r = {CRM: projects("p4"), ASSET.format("p4"): OFF,
             "https://storage.googleapis.com/storage/v1/b?project=p4": {"items": [{"name": "bkt"}]}}  # fmt: skip
        for kind in ("aggregated/instances", "aggregated/disks", "global/networks",
                     "global/firewalls", "global/sslCertificates", "aggregated/forwardingRules"):  # fmt: skip
            r[f"{COMPUTE.replace('p2', 'p4')}/{kind}"] = compute_answer
        for url in ("https://sqladmin.googleapis.com/v1/projects/p4/instances",
                    "https://container.googleapis.com/v1/projects/p4/locations/-/clusters",
                    "https://dns.googleapis.com/dns/v1/projects/p4/managedZones"):  # fmt: skip
            r[url] = {}
        return r

    got = await gcp.collect(make_ctx(CREDS, FakeHttp(routes(OFF))))
    assert [r.name for r in got.resources] == ["bkt"] and got.problems == []
    got = await gcp.collect(make_ctx(CREDS, FakeHttp(routes(CloudError("no", status=403)))))
    assert [r.name for r in got.resources] == ["bkt"]
    assert got.problems == ["Project p4: Grant Viewer (or Cloud Asset Viewer) on project p4."]


async def test_every_page_of_an_aggregated_list_is_read():
    def disk(name):
        return {"items": {"zones/europe-west1-b": {"disks": [{"name": name}]}}}

    disks = f"{COMPUTE}/aggregated/disks"
    routes = {CRM: projects("p2"), ASSET.format("p2"): OFF,
              disks: {**disk("one"), "nextPageToken": "t2"},
              f"{disks}?pageToken=t2": disk("two")}  # fmt: skip
    for kind in ("aggregated/instances", "global/networks", "global/firewalls",
                 "global/sslCertificates", "aggregated/forwardingRules"):  # fmt: skip
        routes[f"{COMPUTE}/{kind}"] = OFF
    for url in ("https://storage.googleapis.com/storage/v1/b?project=p2",
                "https://sqladmin.googleapis.com/v1/projects/p2/instances",
                "https://container.googleapis.com/v1/projects/p2/locations/-/clusters",
                "https://dns.googleapis.com/dns/v1/projects/p2/managedZones"):  # fmt: skip
        routes[url] = {}
    got = await gcp.collect(make_ctx(CREDS, FakeHttp(routes)))
    assert sorted(r.name for r in got.resources) == ["one", "two"]


@pytest.mark.parametrize("uniform,public", [(False, None), (True, False)])
async def test_a_bucket_is_not_public_only_with_uniform_access(uniform, public):
    conf = {"uniformBucketLevelAccess": {"enabled": uniform}}
    asset = {"name": "//storage.googleapis.com/logs", "assetType": "storage.googleapis.com/Bucket",
             "versionedResources": [{"version": "v1", "resource": {"iamConfiguration": conf}}]}  # fmt: skip
    http = FakeHttp({CRM: projects("p1"), ASSET.format("p1"): {"results": [asset]},
                     IAM.format("p1"): {"results": []}, OWNERS.format("p1"): {"results": []}})  # fmt: skip
    [logs] = (await gcp.collect(make_ctx(CREDS, http))).resources
    assert logs.facts["public"] is public and logs.cells.get("public") is public
    assert "uniform_access" not in logs.facts
    b = "https://storage.googleapis.com/storage/v1/b/logs"
    http = FakeHttp({b: {"iamConfiguration": conf}, b + "/iam": {}})
    got = await gcp.detail(
        make_ctx(CREDS, http),
        Stored(logs.native_id, "logs", "storage.googleapis.com/Bucket", "bucket", "p1", None),
    )
    assert got.facts["public"] is public  # present, so it replaces an older answer
