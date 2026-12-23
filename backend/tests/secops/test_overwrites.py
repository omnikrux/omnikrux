"""A save never silently replaces what someone else saved (X150c), Security: the signing list is
stamped, the other forms send and keep only what was changed."""

import asyncio
import json

from omnikrux.secops.api import signing_stamp
from omnikrux.stamp import stamp
from tests.secops import fakes
from tests.secops.conftest import connect
from tests.secops.test_images_code import FakeRegistry
from tests.secops.test_siem import body, link, wazuh  # noqa: F401  (the fixture)
from tests.secops.test_siem_sending import add, receiver, splunk  # noqa: F401  (the fixture)

SIGNING = "/api/secops/settings/signing"
ID = {
    "name": "ci",
    "issuer": "https://token.actions.githubusercontent.com",
    "identity": "^https://github.com/acme/.*$",
}


async def test_a_stale_signing_list_is_refused_and_the_first_work_stays(sec, app_for):
    admin = await app_for("admin")
    opened = (await admin.get(SIGNING)).json()
    first = await admin.put(SIGNING, json={"identities": [ID], "version": opened["version"]})
    assert first.status_code == 200 and first.json()["version"] != opened["version"]
    late = await admin.put(
        SIGNING, json={"identities": [ID | {"name": "late"}], "version": opened["version"]}
    )
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    kept = (await admin.get(SIGNING)).json()["identities"]
    assert [i["name"] for i in kept] == ["ci"]
    audit = [a["action"] for a in sec.hub.audit if a["action"] == "secops_signing_change"]
    assert len(audit) == 1  # none for the refused one
    # the same content with an old stamp is fine, and a script without a version still works
    assert (
        await admin.put(SIGNING, json={"identities": [ID], "version": first.json()["version"]})
    ).status_code == 200
    assert (await admin.put(SIGNING, json={"identities": [ID]})).status_code == 200


async def test_two_signing_saves_at_once_one_wins(sec, app_for):
    admin = await app_for("admin")
    opened = (await admin.get(SIGNING)).json()["version"]
    a, b = await asyncio.gather(
        admin.put(SIGNING, json={"identities": [ID], "version": opened}),
        admin.put(SIGNING, json={"identities": [ID | {"name": "b"}], "version": opened}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_the_signing_stamp_is_made_of_the_public_list_only(sec, app_for):
    admin = await app_for("admin")
    await admin.put(SIGNING, json={"identities": [ID]})
    read = (await admin.get(SIGNING)).json()
    assert read["version"] == stamp([("identity", ID["name"], "", ID["issuer"], ID["identity"])])
    assert signing_stamp.__doc__ and "secret" in signing_stamp.__doc__.lower()


async def test_two_rule_savers_of_different_settings_both_stay(sec, app_for):
    admin = await app_for("admin")
    rid = "det.omnikrux-exec-night"
    url = f"/api/secops/detections/rules/{rid}"
    a, b = await asyncio.gather(
        admin.put(url, json={"settings": {"production_only": False}}),
        admin.put(url, json={"settings": {"night": {"from": "21:00", "to": "05:00"}}}),
    )
    assert a.status_code == b.status_code == 200
    assert (
        await admin.put(url, json={"on": False})
    ).status_code == 200  # a switch keeps the settings
    rule = next(
        r for r in (await admin.get("/api/secops/detections/rules")).json() if r["id"] == rid
    )
    assert rule["on"] is False
    assert rule["settings"]["production_only"] is False and rule["settings"]["night"] == {
        "from": "21:00",
        "to": "05:00",
    }


async def test_two_link_savers_of_different_fields_both_stay(sec, app_for, wazuh):  # noqa: F811
    admin = await app_for("admin")
    assert (await admin.put("/api/secops/siem/link", json=body(wazuh))).status_code == 200
    a, b = await asyncio.gather(
        admin.put("/api/secops/siem/link", json={"manager_user": "other-manager"}),
        admin.put("/api/secops/siem/link", json={"indexer_user": "other-indexer"}),
    )
    assert a.status_code == b.status_code == 200, (a.text, b.text)
    got = (await admin.get("/api/secops/siem/link")).json()["link"]
    assert (got["manager_user"], got["indexer_user"]) == ("other-manager", "other-indexer")
    assert got["manager_password_set"] and got["indexer_password_set"]  # passwords untouched


async def test_two_destination_savers_of_different_fields_both_stay(sec, app_for, receiver):  # noqa: F811
    admin = await app_for("admin")
    kind, config, secret = splunk(receiver)
    made = await add(admin, kind, config, secret)
    url = f"/api/secops/siem/destinations/{made['id']}"
    a, b, c = await asyncio.gather(
        admin.patch(url, json={"name": "Renamed"}),
        admin.patch(url, json={"send": {"audit": True}}),
        admin.patch(url, json={"config": {"index": "other"}}),
    )
    assert a.status_code == b.status_code == c.status_code == 200
    [got] = (await admin.get("/api/secops/siem/destinations")).json()["items"]
    assert (
        got["name"] == "Renamed"
        and got["send"]["audit"] is True
        and got["config"]["index"] == "other"
    )
    assert got["send"]["findings"] is True and got["config"]["sourcetype"] == "omnikrux:event"
    assert "sp-secret-1" not in json.dumps(got)


async def test_two_connection_and_registry_savers_of_different_fields_both_stay(sec, app_for):
    sec.platform.files = {"acme/web": {}}
    admin = await app_for("admin")
    conn = await connect(admin)
    url = f"/api/secops/connections/{conn['id']}"
    a, b = await asyncio.gather(
        admin.patch(url, json={"name": "Renamed"}),
        admin.patch(url, json={"mode": "chosen", "chosen": ["acme/web"]}),
    )
    assert a.status_code == b.status_code == 200
    [got] = (await admin.get("/api/secops/connections")).json()["connections"]
    assert got["name"] == "Renamed" and got["mode"] == "chosen"

    sec.state.make_registry = lambda *a, **k: FakeRegistry({})
    reg = (
        await admin.post(
            "/api/secops/registries", json={"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
        )
    ).json()
    url = f"/api/secops/registries/{reg['id']}"
    a, b = await asyncio.gather(
        admin.patch(url, json={"name": "Renamed"}),
        admin.patch(url, json={"mode": "chosen", "chosen": ["acme/lib"]}),
    )
    assert a.status_code == b.status_code == 200
    [got] = (await admin.get("/api/secops/registries")).json()["registries"]
    assert got["name"] == "Renamed" and got["mode"] == "chosen"


async def test_two_night_half_savers_both_stay(sec, app_for):
    admin = await app_for("admin")
    rid = "det.omnikrux-exec-night"
    url = f"/api/secops/detections/rules/{rid}"
    a, b = await asyncio.gather(
        admin.put(url, json={"settings": {"night": {"from": "21:00"}}}),
        admin.put(url, json={"settings": {"night": {"to": "05:00"}}}),
    )
    assert a.status_code == b.status_code == 200
    rule = next(
        r for r in (await admin.get("/api/secops/detections/rules")).json() if r["id"] == rid
    )
    assert rule["settings"]["night"] == {"from": "21:00", "to": "05:00"}


async def test_a_stale_chosen_list_is_refused_and_the_first_work_stays(sec, app_for):
    sec.platform.files = {"acme/web": {}}
    admin = await app_for("admin")
    conn = await connect(admin)
    url = f"/api/secops/connections/{conn['id']}"
    first = await admin.patch(
        url, json={"mode": "chosen", "chosen": ["acme/web"], "version": conn["version"]}
    )
    assert first.status_code == 200 and first.json()["version"] != conn["version"]
    late = await admin.patch(
        url, json={"mode": "chosen", "chosen": ["acme/other"], "version": conn["version"]}
    )
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    [got] = (await admin.get("/api/secops/connections")).json()["connections"]
    assert got["chosen"] == ["acme/web"]
    assert (await admin.patch(url, json={"name": "Renamed"})).status_code == 200  # no stamp


async def test_two_chosen_lists_at_once_one_wins(sec, app_for):
    sec.platform.files = {"acme/web": {}}
    admin = await app_for("admin")
    conn = await connect(admin)
    url = f"/api/secops/connections/{conn['id']}"
    a, b = await asyncio.gather(
        admin.patch(url, json={"chosen": ["acme/web"], "version": conn["version"]}),
        admin.patch(url, json={"chosen": ["acme/lib"], "version": conn["version"]}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_stale_registry_list_is_refused_and_two_at_once_one_wins(sec, app_for):
    sec.state.make_registry = lambda *a, **k: FakeRegistry({})
    admin = await app_for("admin")
    reg = (
        await admin.post(
            "/api/secops/registries", json={"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
        )
    ).json()
    url = f"/api/secops/registries/{reg['id']}"
    first = await admin.patch(
        url, json={"mode": "chosen", "chosen": ["acme/lib"], "version": reg["version"]}
    )
    assert first.status_code == 200
    late = await admin.patch(url, json={"excluded": ["acme/x"], "version": reg["version"]})
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    [got] = (await admin.get("/api/secops/registries")).json()["registries"]
    assert got["chosen"] == ["acme/lib"] and got["excluded"] == []
    fresh = got["version"]
    a, b = await asyncio.gather(
        admin.patch(url, json={"chosen": ["acme/a"], "version": fresh}),
        admin.patch(url, json={"chosen": ["acme/b"], "version": fresh}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_settings_only_rule_save_leaves_on_out_of_the_audit_entry(sec, app_for):
    admin = await app_for("admin")
    url = "/api/secops/detections/rules/det.omnikrux-exec-night"
    assert (await admin.put(url, json={"settings": {"production_only": False}})).status_code == 200
    entry = next(
        a for a in reversed(sec.hub.audit) if a["action"] == "secops_detection_rule_change"
    )
    assert "on" not in entry["details"] and "settings" in entry["details"]
