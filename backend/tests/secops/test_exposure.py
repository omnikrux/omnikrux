"""Exposure (S5c): KEV and EPSS data, entry points from live and Cloud reads, Fix first and
Public on purpose."""

import asyncio
import gzip
import json

import pytest

from omnikrux.secops import exploits
from tests.secops.conftest import connect
from tests.secops.test_clusters import scan_all, serve_cluster

KEV = json.dumps({"dateReleased": "2026-12-01", "vulnerabilities": [{"cveID": "CVE-2026-1001"}]})
EPSS = gzip.compress(b"#model_version:v1,score_date:2026-12-02\ncve,epss,percentile\n"
                     b"CVE-2026-1001,0.5,0.9\nCVE-2026-1002,0.2,0.8\nCVE-2026-1003,0.01,0.1\n")  # fmt: skip


def image(vuln, name="api"):
    return {"image": f"ghcr.io/acme/{name}:1.0", "registry": "ghcr.io", "repository": f"acme/{name}",
            "tag": "1.0", "digest": "sha256:aa", "updated": None, "vuln_report": True,
            "workloads": [{"namespace": "shop", "workload": name, "container": name}],
            "vulns": [{"id": vuln, "severity": "high", "package": "p", "installed": "1",
                       "fixed": "2", "title": "t"}],
            "packages": []}  # fmt: skip


def workload(name="api"):
    return {"apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": name, "namespace": "shop"},
            "spec": {"template": {"metadata": {"labels": {"app": name}},
                                  "spec": {"containers": [{"name": name, "image": f"ghcr.io/acme/{name}:1.0"}]}}}}  # fmt: skip


def service(name="api", **spec):
    return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "namespace": "shop"},
            "spec": {"selector": {"app": name}, "ports": [{"port": 80}], **spec}}  # fmt: skip


def ingress(name="api"):
    return {"apiVersion": "networking.k8s.io/v1", "kind": "Ingress",
            "metadata": {"name": name, "namespace": "shop"},
            "spec": {"rules": [{"host": "api.example.test", "http": {"paths": [
                {"path": "/", "backend": {"service": {"name": name, "port": {"number": 80}}}}]}}]}}  # fmt: skip


@pytest.fixture
def downloads(sec):
    calls = []

    async def fetch(url, cap):
        calls.append(url)
        if fetch.fail:
            raise exploits.Failed("down")
        return KEV.encode() if "known_exploited" in url else EPSS

    fetch.fail = False
    fetch.calls = calls
    sec.state.fetch = fetch
    return fetch


async def idle(sec):
    for _ in range(300):  # a scan that connecting started can still be running
        if not sec.state.scans:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("scans never finished")


async def setup(sec, app_for, objects, vuln="CVE-2026-1001"):
    serve_cluster(sec, objects)
    sec.hub.relay["c1"] = {"installed": True, "page": 0, "more": False, "truncated": False,
                           "images": [image(vuln)]}  # fmt: skip
    client = await app_for()
    await connect(client)
    await scan_all(client)
    await idle(sec)
    return client


def test_parsers_reject_bad_files():
    assert exploits.parse_kev(KEV.encode()) == ({"CVE-2026-1001"}, "2026-12-01")
    scores, day = exploits.parse_epss(EPSS)
    assert scores["CVE-2026-1002"] == 0.2 and day == "2026-12-02"
    for bad in (b"nope", b'{"vulnerabilities": []}'):
        with pytest.raises(exploits.Failed):
            exploits.parse_kev(bad)
    with pytest.raises(exploits.Failed):
        exploits.parse_epss(b"not gzip")


async def test_known_exploited_behind_an_ingress_is_rank_one(sec, app_for, downloads):
    client = await setup(sec, app_for, [workload(), service(), ingress()])
    fix = (await client.get("/api/secops/fix-first")).json()
    assert [i["rank"] for i in fix["items"]].count(1) == 1 and fix["items"][0]["rank"] == 1
    assert fix["items"][0]["why"] == ["internet_facing", "known_exploited"]
    assert fix["items"][0]["check"] == "exposure.known-exploited"
    assert fix["exploit_data"]["kev_date"] == "2026-12-01" and fix["exploit_data"]["error"] is None
    ex = (await client.get("/api/secops/exposure")).json()
    point = ex["entry_points"][0]
    assert point["reach"] == "internet" and point["rank"] == 1 and point["public"] is None
    assert point["worst"]["vuln_id"] == "CVE-2026-1001" and point["worst"]["kev"] is True
    assert point["behind"][0]["workload"] == "api"
    assert fix["items"][0]["id"] in point["finding_ids"]
    assert ex["sources"]["clusters"] == [{"id": "c1", "name": "kind", "read": True, "reason": None}]
    listed = (await client.get("/api/secops/findings", params={"area": "exposure"})).json()
    assert [f["check"] for f in listed["findings"]] == ["exposure.known-exploited"]


async def test_epss_is_likely_exploited_and_public_on_purpose_drops_it(sec, app_for, downloads):
    client = await setup(sec, app_for, [workload(), service(), ingress()], vuln="CVE-2026-1002")
    fix = (await client.get("/api/secops/fix-first")).json()
    assert fix["items"][0]["rank"] == 2 and fix["items"][0]["epss"] == 0.2
    assert fix["items"][0]["check"] == "exposure.likely-exploited"
    entry = (await client.get("/api/secops/exposure")).json()["entry_points"][0]["id"]
    assert (
        await client.post(f"/api/secops/exposure/{entry}/public", json={"reason": " "})
    ).status_code == 422
    sec.hub.audit_down = True
    down = await client.post(f"/api/secops/exposure/{entry}/public", json={"reason": "docs site"})
    assert down.status_code == 503
    sec.hub.audit_down = False
    done = await client.post(f"/api/secops/exposure/{entry}/public", json={"reason": "docs site"})
    assert done.status_code == 200, done.text
    assert [a["action"] for a in sec.hub.audit][-1] == "secops_exposure_public"
    point = (await client.get("/api/secops/exposure")).json()["entry_points"][0]
    assert point["public"]["reason"] == "docs site" and point["rank"] != 2
    assert all(i["rank"] != 2 for i in (await client.get("/api/secops/fix-first")).json()["items"])
    assert (await client.delete(f"/api/secops/exposure/{entry}/public")).status_code == 204
    assert (await client.delete(f"/api/secops/exposure/{entry}/public")).status_code == 404
    assert (
        await client.post("/api/secops/exposure/ep_nope/public", json={"reason": "x"})
    ).status_code == 404
    assert [a["action"] for a in sec.hub.audit][-1] == "secops_exposure_public_undo"


async def test_public_on_purpose_does_not_hide_a_known_exploited_one(sec, app_for, downloads):
    client = await setup(sec, app_for, [workload(), service(), ingress()])
    entry = (await client.get("/api/secops/exposure")).json()["entry_points"][0]["id"]
    await client.post(f"/api/secops/exposure/{entry}/public", json={"reason": "docs site"})
    assert (await client.get("/api/secops/fix-first")).json()["items"][0]["rank"] == 1


async def test_node_port_may_be_reachable_and_cluster_ip_is_not_listed(sec, app_for, downloads):
    client = await setup(
        sec, app_for, [workload(), service(type="NodePort"), service("quiet", type="ClusterIP")]
    )
    points = (await client.get("/api/secops/exposure")).json()["entry_points"]
    assert [p["reach"] for p in points] == ["may_be_reachable"]
    items = (await client.get("/api/secops/fix-first")).json()["items"]
    assert items[0]["rank"] == 4 and "may_be_reachable" in items[0]["why"]


async def test_cloud_exposure_is_rank_three_and_a_missing_cloud_is_quiet(sec, app_for, downloads):
    client = await setup(sec, app_for, [workload()])
    assert (await client.get("/api/secops/exposure")).json()["sources"]["clouds"] == []
    sec.hub.infra = {"accounts": [{"id": "a1", "name": "prod", "provider": "aws", "error": None,
                                   "graded_at": "2026-12-02T00:00:00Z", "findings": [
        {"rule": "open-admin-ports", "title": "SSH open", "severity": "high", "resource": "sg-1",
         "type": "security_group", "region": "eu",
         "exposure": {"address": "203.0.113.7", "ports": [22], "resource_kind": "vm"}}]}]}  # fmt: skip
    await scan_all(client)
    await idle(sec)
    ex = (await client.get("/api/secops/exposure")).json()
    assert ex["sources"]["clouds"][0]["read"] is True
    cloud = next(p for p in ex["entry_points"] if p["place"]["kind"] == "cloud")
    assert cloud["address"] == "203.0.113.7" and cloud["rank"] == 3
    assert cloud["severity"] == "high" and "bastion" in cloud["advice"]["steps"]
    items = (await client.get("/api/secops/fix-first")).json()["items"]
    assert any(i["rank"] == 3 and i["why"] == ["admin_port"] for i in items)


async def test_failed_download_keeps_old_data_and_falls_back(sec, app_for, downloads):
    client = await setup(sec, app_for, [workload(), service(), ingress()])
    downloads.fail = True
    await exploits.refresh(sec.state, force=True)
    data = (await client.get("/api/secops/fix-first")).json()["exploit_data"]
    assert data["error"] and data["kev_date"] == "2026-12-01"
    async with sec.state.sessionmaker() as s:
        assert (await exploits.lookup(s, ["CVE-2026-1001"]))["CVE-2026-1001"][0] is True


async def test_no_exploit_data_still_lists_by_severity(sec, app_for, downloads):
    downloads.fail = True
    client = await setup(sec, app_for, [workload(), service(), ingress()])
    fix = (await client.get("/api/secops/fix-first")).json()
    assert fix["exploit_data"]["loaded_at"] is None and fix["exploit_data"]["error"]
    assert all(i["rank"] == 6 for i in fix["items"])


async def test_cut_off_scores_and_plain_http_are_refused():
    with pytest.raises(exploits.Failed):
        exploits.parse_epss(EPSS[:-12])
    with pytest.raises(exploits.Failed):
        await exploits.download("http://example.test/x", 10)


async def test_a_viewer_cannot_mark_public_and_a_removed_ingress_closes_the_finding(
    sec, app_for, downloads
):
    client = await setup(sec, app_for, [workload(), service(), ingress()])
    entry = (await client.get("/api/secops/exposure")).json()["entry_points"][0]["id"]
    viewer = await app_for("viewer", "u-vi")
    assert (
        await viewer.post(f"/api/secops/exposure/{entry}/public", json={"reason": "x"})
    ).status_code == 403
    assert (await viewer.get("/api/secops/fix-first")).status_code == 200
    serve_cluster(sec, [workload(), service()])
    await scan_all(client)
    await idle(sec)
    listed = (await client.get("/api/secops/findings", params={"area": "exposure"})).json()
    assert listed["findings"] == []


async def test_fix_first_counts_equal_findings_as_one_row_and_keeps_every_one(
    sec, app_for, monkeypatch
):
    from omnikrux.secops import exposureapi

    def one(n, ns="app", title="Falco: Warning and up", cl="kind-a", why=()):
        return {"id": f"f{n}", "check": "det.falco", "title": title, "severity": "high", "why": list(why),
                "place": f"{cl}, {ns} / pod-{n}", "rank": 6, "epss": None}  # fmt: skip

    equal = [one(n, ns=f"ns{n % 3}") for n in range(12)]
    others = [one(20, title="Other"), one(21, cl="kind-b"), one(22, why=["internet_facing"])]
    other_rows = [{"id": "img", "check": "img.vulnerable", "title": "Image", "severity": "high", "why": [],
                   "place": "docker.io/library/nginx", "rank": 4, "epss": None}]  # fmt: skip

    async def fake(request):
        return [*equal, *others, *other_rows], {}

    monkeypatch.setattr(exposureapi, "ranked", fake)
    client = await app_for("admin")
    viewer = await app_for("viewer", "u-vi")
    for who in (client, viewer):
        items = (await who.get("/api/secops/fix-first")).json()["items"]
        assert len(items) == 5 and len(items[0]["members"]) == 12  # 12 equal + 3 + 1 image = 5 rows
        assert all("members" not in i for i in items[1:])
        assert {m["id"] for m in items[0]["members"]} == {f"f{n}" for n in range(12)}


def test_grouping_leaves_images_and_cloud_alone():
    from omnikrux.secops.exposureapi import grouped

    img = lambda n: {"id": f"i{n}", "check": "img.vulnerable", "title": "Same", "severity": "high", "why": [], "place": "ghcr.io/org/team/app" + str(n)}  # fmt: skip
    assert len(grouped([img(1), img(2)])) == 2


def test_grouping_by_cluster_for_cluster_checks():
    from omnikrux.secops.exposureapi import grouped

    def pod(n, cl="kind-a"):
        return {"id": f"p{n}", "check": "clusters.workloads.host-path", "title": "Mounts the host", "severity": "high", "why": [], "place": f"{cl}/ns{n % 3}/Pod/web-{n}"}  # fmt: skip

    rows = grouped([*(pod(n) for n in range(12)), pod(20, cl="kind-b")])
    assert [len(r.get("members", [])) for r in rows] == [12, 0]  # another cluster id is another row
    assert {m["id"] for m in rows[0]["members"]} == {f"p{n}" for n in range(12)}


async def test_an_exposed_image_is_not_called_fixed_while_its_new_digest_has_no_report(
    sec, app_for, downloads
):
    client = await setup(sec, app_for, [workload(), service(), ingress()])

    async def listed(status="all"):
        params = {"area": "exposure", "status": status}
        return (await client.get("/api/secops/findings", params=params)).json()["findings"]

    assert [f["status"] for f in await listed()] == ["open"]
    redeployed = image("CVE-2026-1001") | {"digest": "sha256:bb", "vuln_report": False, "vulns": []}
    sec.hub.relay["c1"]["images"] = [redeployed]
    await scan_all(client)
    await idle(sec)
    assert [f["status"] for f in await listed()] == ["open"]  # held: the new digest is not judged
    sec.hub.relay["c1"]["images"] = [redeployed | {"vuln_report": True}]
    await scan_all(client)
    await idle(sec)
    assert [f["status"] for f in await listed()] == ["fixed"]  # the report arrived clean
