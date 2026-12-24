"""The hub with its apps in separate servers: registration, forwarding, states, the internal
port's key, credentials lent, uses and audit through the hub."""

from datetime import UTC, datetime, timedelta

import aiohttp
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from omnikrux.appkit import HubClient, RemoteAudit
from omnikrux.audit.store import AppAuditEntry, AuditUnavailable
from omnikrux.hub import HUB_VERSION
from omnikrux.joinkey import HEADER
from omnikrux.security.identity import Grant, Identity
from tests.fakekube import kubeconfig_for
from tests.hub.split import KEY, KEYS, bind, serving, split


async def get(url: str, **kwargs) -> tuple[int, object]:
    async with aiohttp.ClientSession() as http, http.get(url, **kwargs) as r:
        return r.status, await r.json(content_type=None)


async def call(method: str, url: str, **kwargs) -> tuple[int, object]:
    async with aiohttp.ClientSession() as http, http.request(method, url, **kwargs) as r:
        return r.status, await r.json(content_type=None)


def heartbeat(app_id: str, base_url: str, **changes) -> dict:
    return {
        "id": app_id,
        "title": app_id.title(),
        "version": "0.1.0",
        "needs_hub": "0.1.0",
        "base_url": base_url,
        "prefixes": [f"/api/{app_id}"],
        "ui_entry": f"/apps/{app_id}/entry.js",
        "started_at": "2026-12-01T10:00:00+00:00",
        **changes,
    }


async def test_apps_register_and_their_paths_go_through_the_hub(tmp_path, fake_api):
    async with split(tmp_path, kubeconfig_for(fake_api)) as s:
        status, body = await get(f"{s.public}/api/hub/apps")
        assert status == 200
        assert body["hub"] == {"version": HUB_VERSION}
        assert [(a["id"], a["state"]) for a in body["apps"]] == [
            ("kubernetes", "running"),
            ("monitoring", "running"),
        ]
        assert body["available"] == [
            {"id": "email", "title": "Email"},
            {"id": "calendar", "title": "Calendar"},
            {"id": "infra", "title": "Cloud"},
            {"id": "compliance", "title": "Compliance"},
            {"id": "secops", "title": "Security"},
            {"id": "assistant", "title": "OmniKrux assistant"},
        ]

        status, clusters = await get(f"{s.public}/api/clusters")
        assert status == 200 and len(clusters) == 1
        cluster_id = clusters[0]["id"]
        # Kubernetes reads the pod through the cluster credentials the hub lends.
        status, pod = await get(f"{s.public}/api/clusters/{cluster_id}/pods/demo/web-1/yaml")
        assert status == 200, pod
        assert (await get(f"{s.public}/api/monitoring/sources"))[0] == 200
        assert (await get(f"{s.public}/api/port-forwards"))[0] == 200

        # A socket goes through too: the watch answers with its first snapshot.
        origin = s.public
        async with (
            aiohttp.ClientSession() as http,
            http.ws_connect(f"{s.public}/api/watch?kind=pods", headers={"Origin": origin}) as ws,
        ):
            message = await ws.receive_json(timeout=10)
            assert isinstance(message, dict)

        # Same-origin checks still hold behind the hub.
        status, _ = await call(
            "DELETE", f"{s.public}/api/port-forwards/x", headers={"Origin": "https://evil.example"}
        )
        assert status == 403


async def test_only_kubernetes_lists_monitoring_as_available(tmp_path):
    async with split(tmp_path, apps=("kubernetes",)) as s:
        status, body = await get(f"{s.public}/api/hub/apps")
        assert [a["id"] for a in body["apps"]] == ["kubernetes"]
        assert body["available"] == [
            {"id": "monitoring", "title": "Monitoring"},
            {"id": "email", "title": "Email"},
            {"id": "calendar", "title": "Calendar"},
            {"id": "infra", "title": "Cloud"},
            {"id": "compliance", "title": "Compliance"},
            {"id": "secops", "title": "Security"},
            {"id": "assistant", "title": "OmniKrux assistant"},
        ]
        status, _ = await get(f"{s.public}/apps/monitoring/entry.js")
        assert status == 404  # the hub serves the UI itself; nothing is proxied under /apps


async def test_an_app_that_stops_answering_reads_503_and_can_be_removed(tmp_path):
    async with split(tmp_path) as s:
        directory = s.hub.state.directory
        directory.get("monitoring").last_answer_at -= timedelta(seconds=31)
        status, body = await get(f"{s.public}/api/hub/apps")
        states = {a["id"]: a["state"] for a in body["apps"]}
        assert states == {"kubernetes": "running", "monitoring": "not_responding"}
        status, body = await get(f"{s.public}/api/monitoring/sources")
        assert status == 503
        assert body["detail"] == {
            "code": "app_not_responding",
            "message": "Monitoring is not responding.",
        }
        assert (await get(f"{s.public}/api/port-forwards"))[0] == 200  # Kubernetes unaffected

        status, body = await call("DELETE", f"{s.public}/api/hub/apps/kubernetes")
        assert status == 409
        audit_log = s.hub.state.audit
        left_open = await audit_log.begin_app(
            AppAuditEntry(
                actor="local", app="monitoring", action="create", kind="Source", name="x"
            ),
            opened_by="monitoring",
        )
        status, _ = await call("DELETE", f"{s.public}/api/hub/apps/monitoring")
        assert status in (200, 204)
        # A removed app sends no heartbeat that would close what it left open: removing closes it.
        _, audit = await get(f"{s.public}/api/audit")
        outcome = {r["id"]: r["outcome"] for r in audit["records"]}
        assert outcome[left_open] == "unknown"
        assert [(r["action"], r["name"]) for r in audit["records"]][:1] == [
            ("app_remove", "monitoring")
        ]
        _, body = await get(f"{s.public}/api/hub/apps")
        assert body["available"] == [
            {"id": "monitoring", "title": "Monitoring"},
            {"id": "email", "title": "Email"},
            {"id": "calendar", "title": "Calendar"},
            {"id": "infra", "title": "Cloud"},
            {"id": "compliance", "title": "Compliance"},
            {"id": "secops", "title": "Security"},
            {"id": "assistant", "title": "OmniKrux assistant"},
        ]

        # The next heartbeat brings it back without restarting the hub.
        beat = heartbeat("monitoring", s.apps["monitoring"], prefixes=["/api/monitoring"])
        status, body = await call(
            "POST",
            f"{s.internal}/internal/apps/heartbeat",
            json=beat,
            headers={HEADER: KEYS["monitoring"]},
        )
        assert status == 200 and body["state"] == "running"
        assert (await get(f"{s.public}/api/monitoring/sources"))[0] == 200


async def test_an_app_that_needs_a_newer_hub_gets_no_traffic(tmp_path):
    async with split(tmp_path, apps=()) as s:
        beat = heartbeat("monitoring", "http://127.0.0.1:9", needs_hub="9.0.0")
        status, body = await call(
            "POST",
            f"{s.internal}/internal/apps/heartbeat",
            json=beat,
            headers={HEADER: KEYS["monitoring"]},
        )
        assert status == 200 and body["state"] == "needs_newer_hub"
        status, body = await get(f"{s.public}/api/monitoring/sources")
        assert status == 503 and body["detail"]["code"] == "app_needs_newer_hub"


async def test_internal_routes_need_the_join_key(tmp_path):
    async with split(tmp_path, apps=("kubernetes",)) as s:
        beat = heartbeat("kubernetes", s.apps["kubernetes"])
        assert (await call("POST", f"{s.internal}/internal/apps/heartbeat", json=beat))[0] == 401
        wrong = {HEADER: "x" * 40}
        assert (await call("GET", f"{s.internal}/internal/clusters", headers=wrong))[0] == 401
        assert (await call("GET", f"{s.public}/internal/clusters", headers={HEADER: KEY}))[0] == 404
        # The internal port serves nothing else, even with the key.
        assert (await get(f"{s.internal}/api/clusters", headers={HEADER: KEY}))[0] == 404
        # An app answers only the hub.
        assert (await get(f"{s.apps['kubernetes']}/api/port-forwards"))[0] == 401
        assert (await get(f"{s.apps['kubernetes']}/api/health"))[0] == 200


async def test_credentials_are_lent_to_apps(tmp_path, fake_api):
    async with split(tmp_path, kubeconfig_for(fake_api), apps=()) as s:
        _, clusters = await get(f"{s.public}/api/clusters")
        url = f"{s.internal}/internal/clusters/{clusters[0]['id']}/credentials"
        status, body = await call("POST", url, json={"reject": None}, headers={HEADER: KEY})
        assert status == 200
        assert body["kubeconfig"]["clusters"][0]["cluster"]["server"] == fake_api.url
        assert body["cloud"] is False
        status, _ = await call(
            "POST",
            f"{s.internal}/internal/clusters/nope/credentials",
            json={"reject": None},
            headers={HEADER: KEY},
        )
        assert status == 404


async def test_cluster_uses_names_apps_that_did_not_answer(tmp_path, fake_api):
    async with split(tmp_path, kubeconfig_for(fake_api)) as s:
        _, clusters = await get(f"{s.public}/api/clusters")
        cluster_id = clusters[0]["id"]
        status, body = await get(f"{s.public}/api/clusters/{cluster_id}/uses")
        assert status == 200 and body == {"uses": [], "unanswered": []}
        s.hub.state.directory.get("monitoring").base_url = "http://127.0.0.1:9"
        status, body = await get(f"{s.public}/api/clusters/{cluster_id}/uses")
        assert body == {"uses": [], "unanswered": ["monitoring"]}
        assert (await get(f"{s.public}/api/clusters/nope/uses"))[0] == 404


async def test_cluster_uses_needs_admin(tmp_path, fake_api):
    async with split(tmp_path, kubeconfig_for(fake_api)) as s:
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "v1", "v@example.com", "Vi", [])
        await people.add_grant("user", user.id, Grant("viewer", "kubernetes"))
        maker = Identity("user", user.id, "Vi", "v@example.com", "sso")
        made, _ = await people.create_token(
            "ro", maker, datetime.now(UTC) + timedelta(days=1), [Grant("viewer", "kubernetes")]
        )
        headers = {"authorization": f"Bearer {made}"}
        status, _ = await get(f"{s.public}/api/clusters/any/uses", headers=headers)
        assert status == 403


async def test_audit_goes_through_the_hub_and_refuses_without_it(tmp_path):
    async with split(tmp_path, apps=()) as s:
        hub = HubClient(s.internal, KEYS["monitoring"])
        audit = RemoteAudit(hub, "monitoring")
        entry = AppAuditEntry(
            actor="local", app="monitoring", action="create", kind="Source", name="prom"
        )
        record = await audit.begin_app(entry)
        assert await audit.finish(record, "succeeded")
        _, body = await get(f"{s.public}/api/audit")
        assert [
            (r["kind"], r["name"], r["outcome"])
            for r in body["records"]
            if r["action"] != "audit_chain_start"
        ] == [("Source", "prom", "succeeded")]
        await hub.close()
    gone = HubClient("http://127.0.0.1:9", KEY)
    with pytest.raises(AuditUnavailable):
        await RemoteAudit(gone, "monitoring").begin_app(entry)
    await gone.close()


async def test_an_app_with_no_cluster_data_is_not_reported_as_unanswered(tmp_path, fake_api):
    async with split(tmp_path, kubeconfig_for(fake_api), apps=("monitoring", "calendar")) as s:
        _, clusters = await get(f"{s.public}/api/clusters")
        status, body = await get(f"{s.public}/api/clusters/{clusters[0]['id']}/uses")
        assert status == 200 and body == {"uses": [], "unanswered": []}


async def test_finishing_an_audit_record_is_tried_again_after_a_hub_hiccup(tmp_path, monkeypatch):
    monkeypatch.setattr("omnikrux.appkit.FINISH_RETRY_SECONDS", (0.01, 0.01))
    async with split(tmp_path, apps=()) as s:
        hub = HubClient(s.internal, KEYS["monitoring"])
        audit = RemoteAudit(hub, "monitoring")
        entry = AppAuditEntry(
            actor="local", app="monitoring", action="create", kind="Source", name="prom"
        )
        record = await audit.begin_app(entry)
        real, calls = hub.call, []

        async def flaky(method, path, body=None, **kw):
            calls.append(path)
            if len(calls) == 1:
                raise RuntimeError("hub restarting")
            return await real(method, path, body, **kw)

        hub.call = flaky
        assert await audit.finish(record, "succeeded")
        assert len(calls) == 2
        _, body = await get(f"{s.public}/api/audit")
        assert [r["outcome"] for r in body["records"] if r["action"] != "audit_chain_start"] == [
            "succeeded"
        ]
        await hub.close()


async def test_cloud_reads_the_hubs_logins_through_its_own_key(tmp_path):
    async with split(tmp_path, apps=("infra",)) as s:
        _, body = await get(f"{s.public}/api/hub/apps")
        assert [(a["id"], a["state"]) for a in body["apps"]] == [("infra", "running")]
        status, overview = await get(f"{s.public}/api/infra/overview")
        assert status == 200 and overview["has_logins"] is False and overview["accounts"] == []


async def test_an_answer_cut_by_the_app_is_cut_for_the_browser(tmp_path):
    app = FastAPI()

    @app.get("/api/monitoring/export")
    async def export():
        async def body():
            yield b"first half,"
            raise RuntimeError("the app went away")

        return StreamingResponse(body(), media_type="text/csv")

    async with split(tmp_path, apps=("kubernetes",)) as s:
        sock = bind()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        async with serving(app, [sock]):
            status, _ = await call(
                "POST",
                f"{s.internal}/internal/apps/heartbeat",
                json=heartbeat("monitoring", url),
                headers={HEADER: KEYS["monitoring"]},
            )
            assert status == 200
            with pytest.raises(aiohttp.ClientError):
                await get(f"{s.public}/api/monitoring/export")
