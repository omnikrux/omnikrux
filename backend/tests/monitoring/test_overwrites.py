"""A save never silently replaces what someone else saved (X150c): a group's project list."""

import asyncio

from tests.monitoring.test_contact_points import BASE as CONTACTS
from tests.monitoring.test_contact_points import add as add_contact
from tests.monitoring.test_contact_points import email_body
from tests.monitoring.test_grafana_api import GRAFANA, by_url
from tests.monitoring.test_grafana_api import add as add_grafana
from tests.monitoring.test_groups_api import API, add_group, set_up
from tests.monitoring.test_sources_api import BASE as SOURCES
from tests.monitoring.test_sources_api import bearer_body


async def test_a_stale_project_list_is_refused_and_the_first_work_stays(monitoring_app):
    http, _ = monitoring_app
    shop, billing, ops = [await set_up(http, n) for n in ("shop", "Billing", "Ops")]
    group = await add_group(http, "Everyone", [shop["id"]])
    url = f"{API}/groups/{group['id']}"
    first = await http.patch(
        url, json={"project_ids": [shop["id"], billing["id"]], "version": group["version"]}
    )
    assert first.status_code == 200 and first.json()["version"] != group["version"]
    late = await http.patch(
        url, json={"project_ids": [shop["id"], ops["id"]], "version": group["version"]}
    )
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    kept = (await http.get(f"{API}/tree")).json()["groups"][0]
    assert sorted(kept["project_ids"]) == sorted([shop["id"], billing["id"]])
    # a rename needs no stamp, and does not move the list's stamp; scripts without a version work
    renamed = await http.patch(url, json={"name": "All of them"})
    assert renamed.status_code == 200 and renamed.json()["version"] == first.json()["version"]
    assert (await http.patch(url, json={"project_ids": [ops["id"]]})).status_code == 200


async def test_two_project_lists_at_once_one_wins(monitoring_app):
    http, _ = monitoring_app
    shop, billing, ops = [await set_up(http, n) for n in ("shop", "Billing", "Ops")]
    group = await add_group(http, "Everyone", [shop["id"]])
    url = f"{API}/groups/{group['id']}"
    a, b = await asyncio.gather(
        http.patch(url, json={"project_ids": [billing["id"]], "version": group["version"]}),
        http.patch(url, json={"project_ids": [ops["id"]], "version": group["version"]}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_two_source_savers_of_different_fields_both_stay(monitoring_app, fake_prometheus):
    http, _ = monitoring_app
    made = (await http.post(SOURCES, json=bearer_body(fake_prometheus.url))).json()
    url = f"{SOURCES}/{made['id']}"
    a, b = await asyncio.gather(
        http.patch(url, json={"name": "Shop metrics"}),
        http.patch(url, json={"headers": [{"name": "X-Other", "value": "v"}]}),
    )
    assert a.status_code == b.status_code == 200, (a.text, b.text)
    got = next(s for s in (await http.get(SOURCES)).json() if s["id"] == made["id"])
    assert got["name"] == "Shop metrics" and got["auth"]["has_token"] is True
    assert [h["name"] for h in got["headers"]] == ["X-Other"]


async def test_two_contact_point_savers_of_different_fields_both_stay(monitoring_app, fake_webhook):
    http, _ = monitoring_app
    made = await add_contact(
        http,
        {
            "name": "Hook",
            "type": "webhook",
            "secrets": {"url": f"{fake_webhook.url}/a/SECRET-A1", "bearer_token": "tok-A2"},
        },
    )
    url = f"{CONTACTS}/{made['id']}"
    a, b = await asyncio.gather(
        http.patch(url, json={"name": "Renamed"}),
        http.patch(url, json={"secrets": {"bearer_token": "tok-NEW"}}),
    )
    assert a.status_code == b.status_code == 200, (a.text, b.text)
    got = next(c for c in (await http.get(CONTACTS)).json() if c["id"] == made["id"])
    assert got["name"] == "Renamed" and got["secrets_set"] == ["bearer_token", "url"]


async def test_two_grafana_savers_of_different_fields_both_stay(monitoring_app, fake_grafana_auth):
    http, _ = monitoring_app
    made = await add_grafana(http, by_url(fake_grafana_auth.url, name="Ops"))
    url = f"{GRAFANA}/{made['id']}"
    a, b = await asyncio.gather(
        http.patch(url, json={"name": "Ops 2"}),
        http.patch(url, json={"auth": {"type": "basic", "username": "ana", "password": "pw-15"}}),
    )
    assert a.status_code == b.status_code == 200, (a.text, b.text)
    got = next(g for g in (await http.get(GRAFANA)).json() if g["id"] == made["id"])
    assert got["name"] == "Ops 2" and got["auth"]["type"] == "basic"


async def test_a_stale_header_list_is_refused_and_the_first_work_stays(
    monitoring_app, fake_prometheus
):
    http, _ = monitoring_app
    made = (await http.post(SOURCES, json=bearer_body(fake_prometheus.url))).json()
    url = f"{SOURCES}/{made['id']}"
    first = await http.patch(
        url,
        json={"headers": [{"name": "X-One", "value": "v1"}], "version": made["version"]},
    )
    assert first.status_code == 200 and first.json()["version"] != made["version"]
    late = await http.patch(
        url,
        json={"headers": [{"name": "X-Two", "value": "v2"}], "version": made["version"]},
    )
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    got = next(s for s in (await http.get(SOURCES)).json() if s["id"] == made["id"])
    assert [h["name"] for h in got["headers"]] == ["X-One"]
    # the stamp is made of names only, never a value; a rename needs none
    assert "v1" not in str(got["version"])
    assert (await http.patch(url, json={"name": "Renamed"})).status_code == 200


async def test_two_header_lists_at_once_one_wins(monitoring_app, fake_prometheus):
    http, _ = monitoring_app
    made = (await http.post(SOURCES, json=bearer_body(fake_prometheus.url))).json()
    url = f"{SOURCES}/{made['id']}"
    a, b = await asyncio.gather(
        http.patch(
            url, json={"headers": [{"name": "X-A", "value": "a"}], "version": made["version"]}
        ),
        http.patch(
            url, json={"headers": [{"name": "X-B", "value": "b"}], "version": made["version"]}
        ),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_stale_address_list_is_refused_and_the_first_work_stays(monitoring_app):
    http, _ = monitoring_app
    made = await add_contact(http, email_body(to=["a@example.test"]))
    url = f"{CONTACTS}/{made['id']}"
    first = await http.patch(
        url,
        json={"settings": {"to": ["a@example.test", "b@example.test"]}, "version": made["version"]},
    )
    assert first.status_code == 200 and first.json()["version"] != made["version"]
    late = await http.patch(
        url,
        json={"settings": {"to": ["a@example.test", "c@example.test"]}, "version": made["version"]},
    )
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    got = next(c for c in (await http.get(CONTACTS)).json() if c["id"] == made["id"])
    assert got["settings"]["to"] == ["a@example.test", "b@example.test"]
    # a rename needs no stamp
    assert (await http.patch(url, json={"name": "Renamed"})).status_code == 200


async def test_two_address_lists_at_once_one_wins(monitoring_app):
    http, _ = monitoring_app
    made = await add_contact(http, email_body(to=["a@example.test"]))
    url = f"{CONTACTS}/{made['id']}"
    a, b = await asyncio.gather(
        http.patch(url, json={"settings": {"to": ["x@example.test"]}, "version": made["version"]}),
        http.patch(url, json={"settings": {"to": ["y@example.test"]}, "version": made["version"]}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]
