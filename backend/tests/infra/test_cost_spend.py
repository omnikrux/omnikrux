"""Real spend from recorded billing answers: Azure Cost Management, Oracle Usage, an AWS export."""

import asyncio
import gzip
import io
import json
from datetime import UTC, datetime, timedelta

import pytest

from omnikrux.cloud.http import CloudError
from tests.infra.conftest import NOW

AWS = {"kind": "aws_keys", "access_key_id": "AK", "secret_access_key": "s"}
OCI = {"kind": "oci", "tenancy": "ocid1.tenancy.oc1..t", "regions": ["eu-frankfurt-1"]}
EXPORT = "cur/exp/data/BILLING_PERIOD=2026-12/exp-00001.csv.gz"
OLD_EXPORT = "cur/exp-old/data/BILLING_PERIOD=2026-12/exp-00001.csv.gz"


def _csv(*lines: tuple[str, float, dict]) -> bytes:
    out = io.StringIO()
    out.write(
        "line_item_usage_start_date,line_item_unblended_cost,line_item_currency_code,resource_tags\n"
    )
    for day, cost, tags in lines:
        out.write(f'{day},{cost},USD,"{json.dumps(tags).replace(chr(34), chr(34) * 2)}"\n')
    return gzip.compress(out.getvalue().encode())


class Bills:
    """Stands in for CloudHttp's `json` and `json_page` and for `aws_call`."""

    def __init__(self) -> None:
        self.oci_down = False
        self.asked: list[str] = []
        self.files = {
            EXPORT: _csv(
                ("2026-12-02T00:00:00Z", 4.0, {"user_service": "Shop", "user_environment": "prod"}),
                ("2026-12-03T00:00:00Z", 1.5, {}),
                ("2026-10-30T00:00:00Z", 99.0, {"user_service": "shop"}),  # before the window
            ),
            OLD_EXPORT: _csv(("2026-12-02T00:00:00Z", 1000.0, {})),  # an older version of the month
        }

    async def json(self, method, url, *, cloud, action, headers=None, json_body=None):
        self.asked.append(url)
        if url.endswith("/subscriptions?api-version=2022-12-01"):
            return {
                "value": [
                    {"subscriptionId": "s1", "state": "Enabled"},
                    {"subscriptionId": "s0", "state": "Disabled"},
                ]
            }
        assert (
            "/subscriptions/s1/providers/Microsoft.CostManagement/query" in url and method == "POST"
        )
        by = (json_body["dataset"].get("grouping") or [{}])[0].get("name")
        columns = [
            {"name": n}
            for n in ("Cost", "UsageDate", *(("TagKey", "TagValue") if by else ()), "Currency")
        ]
        tail = {None: [None], "service": ["shop", ""], "environment": ["Prod", ""]}[by]
        costs = {None: [(20261120, 10.0), (20261205, 5.0)], "service": [(20261120, 7.0, 0), (20261205, 5.0, 0), (20261120, 3.0, 1)],
                 "environment": [(20261120, 10.0, 0), (20261205, 5.0, 0)]}[by]  # fmt: skip
        rows = [[1.0, 20261101, *([by, "shop"] if by else []), "EUR"]]  # outside the window
        for c in costs:
            rows.append([c[1], c[0], *([by, tail[c[2]]] if by else []), "EUR"])
        return {"properties": {"columns": columns, "rows": rows}}

    async def json_page(self, method, url, *, cloud, action, headers=None, data=None):
        self.asked.append(url)
        if self.oci_down:
            raise CloudError("Access denied.", status=403, code="NotAuthorized")
        body = json.loads(data)
        key = (body.get("groupByTag") or [{}])[0].get("key")
        tag = lambda v: [{"key": key, "namespace": "", "value": v}]
        items = {None: [("2026-12-01T00:00:00Z", 20.0, None)], "service": [("2026-12-01T00:00:00Z", 20.0, "db")],
                 "environment": [("2026-12-01T00:00:00Z", 12.0, "dev"), ("2026-12-01T00:00:00Z", 8.0, None)]}[key]  # fmt: skip
        out = [
            {
                "timeUsageStarted": d,
                "computedAmount": a,
                "currency": "USD",
                "tags": tag(v) if v else [],
            }
            for d, a, v in items
        ]
        return {"items": out}, None

    def aws_call(self, service, op, action, region, endpoints, keys, **params):
        assert service == "s3" and region == "eu-west-1" and params["Bucket"] == "bills"
        if op == "list_objects_v2":
            assert params["Prefix"] == "cur"
            old = datetime(2026, 12, 1, tzinfo=UTC)
            return {"Contents": [
                {"Key": EXPORT, "LastModified": datetime(2026, 12, 6, tzinfo=UTC), "Size": 10},
                {"Key": OLD_EXPORT, "LastModified": old, "Size": 10},
                {"Key": "cur/exp/data/BILLING_PERIOD=2026-09/x.csv.gz", "LastModified": old, "Size": 10},
            ]}  # fmt: skip
        assert op == "get_object"
        return {"Body": io.BytesIO(self.files[params["Key"]])}


@pytest.fixture
async def billed(infra):
    infra.hub.accounts = [
        {"id": "az1", "provider": "azure", "name": "Contoso", "scope": "t"},
        {"id": "aws1", "provider": "aws", "name": "Shop AWS", "scope": "t"},
        {"id": "oci1", "provider": "oci", "name": "Tenancy", "scope": "t"},
        {"id": "gcp1", "provider": "gcp", "name": "Project", "scope": "t"},
        {"id": "hz1", "provider": "hetzner", "name": "Hetzner", "scope": "t"},
    ]
    infra.hub.lend |= {"aws1": AWS, "oci1": OCI}
    infra.bills = Bills()
    infra.app.state.http.json = infra.bills.json
    infra.app.state.http.json_page = infra.bills.json_page
    infra.app.state.aws_call = infra.bills.aws_call
    return infra


async def refresh(infra) -> dict:
    assert (await infra.client.post("/api/infra/spend/refresh")).status_code == 202
    await asyncio.gather(*infra.app.state.spend_tasks.values())
    answer = await infra.client.get("/api/infra/spend")
    assert answer.status_code == 200, answer.text
    return {a["id"]: a for a in answer.json()["accounts"]} | {"_": answer.json()}


async def test_azure_and_oracle_spend_by_service_and_environment(billed):
    got = await refresh(billed)
    az = got["az1"]
    # 1 November is before the 30 days; the month so far is December only
    assert (az["state"], az["currency"], az["last30"], az["month"]) == ("ok", "EUR", 15.0, 5.0)
    assert az["services"] == [
        {"name": "shop", "last30": 12.0, "month": 5.0},
        {"name": "Untagged", "last30": 3.0, "month": 0.0},
    ]
    assert az["environments"] == [{"name": "prod", "last30": 15.0, "month": 5.0}]
    oci = got["oci1"]
    assert (oci["state"], oci["currency"], oci["last30"], oci["month"]) == ("ok", "USD", 20.0, 20.0)
    assert oci["environments"] == [
        {"name": "dev", "last30": 12.0, "month": 12.0},
        {"name": "Untagged", "last30": 8.0, "month": 8.0},
    ]
    # money of two currencies is never added together
    assert got["_"]["totals"] == [
        {"currency": "EUR", "last30": 15.0, "month": 5.0},
        {"currency": "USD", "last30": 20.0, "month": 20.0},
    ]
    assert got["_"]["accounts"][0]["updated_at"]


async def test_google_hetzner_and_unconfigured_aws_say_why(billed):
    got = await refresh(billed)
    assert got["gcp1"]["state"] == "unavailable" and "BigQuery" in got["gcp1"]["message"]
    assert got["hz1"]["state"] == "unavailable"
    assert got["aws1"]["state"] == "setup" and "never creates the export" in got["aws1"]["fix"]
    assert not any("s3" in u for u in billed.bills.asked)


async def test_a_failing_source_shows_its_error_and_no_old_numbers(billed):
    assert (await refresh(billed))["oci1"]["state"] == "ok"
    billed.bills.oci_down = True
    failed = (await refresh(billed))["oci1"]
    assert (
        failed["state"] == "failed"
        and failed["message"]
        and "last30" not in failed
        and "services" not in failed
    )
    assert (await refresh(billed))["_"]["totals"][-1][
        "currency"
    ] == "EUR"  # only Azure's numbers are left


async def test_aws_reads_the_newest_export_of_a_month_and_only_the_window(billed):
    bad = await billed.client.put(
        "/api/infra/spend/accounts/aws1/aws", json={"bucket": "Bills!", "region": "eu-west-1"}
    )
    assert bad.status_code == 422
    assert (
        await billed.client.put(
            "/api/infra/spend/accounts/az1/aws", json={"bucket": "bills", "region": "eu-west-1"}
        )
    ).status_code == 404
    saved = await billed.client.put(
        "/api/infra/spend/accounts/aws1/aws",
        json={"bucket": "bills", "prefix": "/cur/", "region": "eu-west-1"},
    )
    assert saved.status_code == 200
    await asyncio.gather(*billed.app.state.spend_tasks.values())
    aws = (await refresh(billed))["aws1"]
    assert (aws["state"], aws["last30"], aws["month"]) == (
        "ok",
        5.5,
        5.5,
    )  # not 1000, not the 99 of October
    assert aws["services"] == [
        {"name": "shop", "last30": 4.0, "month": 4.0},
        {"name": "Untagged", "last30": 1.5, "month": 1.5},
    ]
    assert aws["environments"][0] == {"name": "prod", "last30": 4.0, "month": 4.0}
    assert aws["aws"] | {"version": 0} == {
        "bucket": "bills",
        "prefix": "cur",
        "region": "eu-west-1",
        "version": 0,
    }


async def test_aws_without_csv_files_says_how_to_export(billed):
    billed.bills.files.clear()
    billed.bills.aws_call = lambda *a, **k: {"Contents": []}
    billed.app.state.aws_call = billed.bills.aws_call
    await billed.client.put(
        "/api/infra/spend/accounts/aws1/aws", json={"bucket": "bills", "region": "eu-west-1"}
    )
    await asyncio.gather(*billed.app.state.spend_tasks.values())
    aws = (await refresh(billed))["aws1"]
    assert aws["state"] == "failed" and "CSV" in aws["message"]


async def test_aws_early_march_still_reads_february(billed):
    billed.app.state.clock = lambda: datetime(
        2027, 3, 1, 10, tzinfo=UTC
    )  # the window starts on 29 January
    read = []

    def calls(service, op, action, region, endpoints, keys, **params):
        if op == "list_objects_v2":
            key = "cur/exp/data/BILLING_PERIOD=2027-02/x.csv.gz"
            return {
                "Contents": [
                    {"Key": key, "LastModified": datetime(2027, 3, 1, tzinfo=UTC), "Size": 10}
                ]
            }
        read.append(params["Key"])
        return {
            "Body": io.BytesIO(
                gzip.compress(
                    b"line_item_usage_start_date,line_item_unblended_cost,line_item_currency_code\n"
                )
            )
        }

    billed.app.state.aws_call = calls
    await billed.client.put(
        "/api/infra/spend/accounts/aws1/aws",
        json={"bucket": "bills", "prefix": "cur", "region": "eu-west-1"},
    )
    await asyncio.gather(*billed.app.state.spend_tasks.values())
    assert read == ["cur/exp/data/BILLING_PERIOD=2027-02/x.csv.gz"]


async def test_a_wrong_bucket_is_said_in_words_and_can_be_removed(billed):
    def missing(*a, **k):
        raise CloudError("NoSuchBucket", status=404, code="NoSuchBucket")

    billed.app.state.aws_call = missing
    put = {"bucket": "typo-bills", "region": "eu-west-1"}
    await billed.client.put("/api/infra/spend/accounts/aws1/aws", json=put)
    await asyncio.gather(*billed.app.state.spend_tasks.values())
    got = (await billed.client.get("/api/infra/spend")).json()
    aws = {a["id"]: a for a in got["accounts"]}["aws1"]
    assert aws["message"] == "That bucket was not found."
    assert aws["fix"] == "Check the bucket name and region."

    assert (await billed.client.delete("/api/infra/spend/accounts/aws1/aws")).status_code == 200
    got = (await billed.client.get("/api/infra/spend")).json()
    aws = {a["id"]: a for a in got["accounts"]}["aws1"]
    assert aws["state"] == "setup" and aws["aws"]["bucket"] is None


async def test_aws_source_set_and_remove_are_audited(billed):
    put = await billed.client.put(
        "/api/infra/spend/accounts/aws1/aws", json={"bucket": "bills", "region": "eu-west-1"}
    )
    assert put.status_code == 200
    await asyncio.gather(*billed.app.state.spend_tasks.values())
    assert (await billed.client.delete("/api/infra/spend/accounts/aws1/aws")).status_code == 200
    got = [a for a in billed.hub.audit if a["action"].startswith("infra_spend_source")]
    assert [a["action"] for a in got] == ["infra_spend_source_set", "infra_spend_source_remove"]
    assert all(a["name"] == "aws1" for a in got)


# -- why the bill changed (L58) ----------------------------------------------------------------


async def _keep(infra, account, currency, days, *, error=None):
    """Stores billing days as a read would: days is {day: {(kind, name): amount}}."""
    from omnikrux.infra.models import Spend, SpendSource

    async with infra.app.state.sessionmaker() as s:
        s.add(SpendSource(account_id=account, currency=currency, tried_at=NOW, error=error,
                          fetched_at=None if error else NOW))  # fmt: skip
        for day, items in days.items():
            s.add_all(Spend(account_id=account, day=day, kind=k, name=n, amount=a)
                      for (k, n), a in items.items())  # fmt: skip
        await s.commit()


def _days(start, count, per_day):
    first = datetime.fromisoformat(start)
    return {(first + timedelta(days=i)).date().isoformat(): per_day(i) for i in range(count)}


def _bill(total, **services):
    return {("total", ""): total} | {("service", k): v for k, v in services.items()}


async def _change(infra, **query):
    answer = await infra.client.get("/api/infra/spend/change", params=query)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_the_week_against_the_week_before_names_new_and_stopped(billed):
    # data ends on 5 December: the billing data is two days late, so that day ends the period
    days = _days("2026-11-01", 35, lambda i: _bill(10.0, shop=6.0, db=4.0))
    for day in (
        "2026-11-22",
        "2026-11-23",
        "2026-11-24",
        "2026-11-25",
        "2026-11-26",
        "2026-11-27",
        "2026-11-28",
    ):
        days[day] = _bill(10.0, shop=6.0, cache=4.0)  # the week before ran cache, not db
    for day in ("2026-12-03", "2026-12-04", "2026-12-05"):
        days[day] = _bill(16.0, shop=12.0, db=4.0)
    await _keep(billed, "az1", "EUR", days)
    out = await _change(billed, period="week")
    assert (out["from"], out["to"]) == ("2026-11-29", "2026-12-05")
    assert (out["before_from"], out["before_to"]) == ("2026-11-22", "2026-11-28")
    assert out["kept_since"] == "2026-11-01"
    assert [x["id"] for x in out["skipped"]] == ["aws1", "oci1"]  # nothing read yet
    [eur] = out["currencies"]
    assert (eur["currency"], eur["now"], eur["before"]) == ("EUR", 88.0, 70.0)
    by = {s["name"]: s for s in eur["services"]}
    assert by["shop"]["state"] == "up" and by["shop"]["change"] == 18.0
    assert by["db"]["state"] == "new" and by["cache"]["state"] == "stopped"
    assert by["cache"]["now"] == 0 and by["db"]["before"] == 0


async def test_it_compares_only_the_days_it_has(billed):
    await _keep(billed, "az1", "EUR", _days("2026-11-25", 11, lambda i: _bill(10.0)))  # to 5 Dec
    out = await _change(billed, period="week")
    assert out["kept_since"] == "2026-11-25"
    # the week before is cut to 25 to 28 November and this week to the same number of days
    assert (out["before_from"], out["before_to"]) == ("2026-11-25", "2026-11-28")
    assert (out["from"], out["to"]) == ("2026-12-02", "2026-12-05")
    assert out["currencies"][0]["now"] == out["currencies"][0]["before"] == 40.0
    await _keep(
        billed, "oci1", "USD", _days("2026-12-01", 5, lambda i: _bill(1.0))
    )  # no week before
    nothing = await _change(billed, period="week", account="oci1")
    assert nothing["from"] is None and nothing["currencies"] == []
    assert nothing["kept_since"] == "2026-12-01"


async def test_this_month_so_far_against_the_same_days_of_last_month(billed):
    await _keep(
        billed, "az1", "EUR", _days("2026-11-01", 35, lambda i: _bill(1.0 if i < 30 else 3.0))
    )
    out = await _change(billed, period="month")
    assert (out["from"], out["to"]) == ("2026-12-01", "2026-12-05")
    assert (out["before_from"], out["before_to"]) == ("2026-11-01", "2026-11-05")
    assert (out["currencies"][0]["now"], out["currencies"][0]["before"]) == (15.0, 5.0)


async def test_two_currencies_are_never_added_and_a_failed_account_is_left_out(billed):
    await _keep(billed, "az1", "EUR", _days("2026-11-20", 16, lambda i: _bill(2.0)))
    await _keep(billed, "oci1", "USD", _days("2026-11-20", 16, lambda i: _bill(5.0)))
    await _keep(billed, "aws1", "USD", _days("2026-11-20", 16, lambda i: _bill(100.0)),
                error={"code": "x", "message": "That bucket was not found."})  # fmt: skip
    out = await _change(billed, period="week")
    assert [(c["currency"], c["now"]) for c in out["currencies"]] == [("EUR", 14.0), ("USD", 35.0)]
    assert out["skipped"] == [
        {"id": "aws1", "name": "Shop AWS", "message": "That bucket was not found."}
    ]
    assert all(c["now"] < 100 for c in out["currencies"])


async def test_applies_in_the_same_days_are_listed_without_a_cause(billed):
    from omnikrux.infra.models import Environment, History

    await _keep(billed, "az1", "EUR", _days("2026-11-20", 16, lambda i: _bill(2.0)))
    async with billed.app.state.sessionmaker() as s:
        s.add(Environment(id="e1", service="shop", name="prod", definitions=[], created_at=NOW))
        for kind, day in (("apply", 3), ("apply", 20), ("plan", 3)):
            at = NOW.replace(month=12 if day < 10 else 11, day=day)
            s.add(History(id=f"h{kind}{day}", environment_id="e1", kind=kind, actor="Ana",
                          started_at=at, finished_at=at, result="done"))  # fmt: skip
        await s.commit()
    [eur] = (await _change(billed, period="week"))["currencies"]
    assert [(c["who"], c["what"]) for c in eur["changes"]] == [
        ("Ana", "Applied changes to shop/prod")
    ]
    assert eur["changes"][0]["link"] == "#/infra/canvas/service/shop/prod"


async def test_a_read_replaces_the_days_it_read_keeps_older_ones_and_costs_no_extra_call(billed):
    old_day, window_day = "2026-10-01", "2026-12-02"
    await _keep(billed, "az1", "EUR", {old_day: _bill(9.0), window_day: _bill(999.0)})
    await refresh(billed)  # the Azure read corrects 2 December and does not touch 1 October
    from sqlalchemy import select

    from omnikrux.infra.models import Spend

    async with billed.app.state.sessionmaker() as s:
        rows = {
            (r.day, r.kind): r.amount
            for r in await s.scalars(select(Spend).where(Spend.account_id == "az1"))
        }
    assert rows[old_day, "total"] == 9.0 and ("2026-12-02", "total") not in rows
    assert rows["2026-12-05", "total"] == 5.0
    asked = len(billed.bills.asked)
    await _change(billed, period="week")
    await _change(billed, period="month")
    assert len(billed.bills.asked) == asked  # the page reads kept days, never the billing address


async def test_a_new_currency_drops_the_days_kept_in_the_old_one(billed):
    old_day = "2026-10-01"
    await _keep(
        billed, "az1", "USD", {old_day: _bill(9.0)}
    )  # kept in dollars, the cloud now says EUR
    await refresh(billed)
    from sqlalchemy import select

    from omnikrux.infra.models import Spend

    async with billed.app.state.sessionmaker() as s:
        days = {r.day for r in await s.scalars(select(Spend).where(Spend.account_id == "az1"))}
    assert old_day not in days and "2026-12-05" in days


async def test_one_account_whose_billing_stopped_does_not_freeze_the_others(billed):
    await _keep(billed, "az1", "EUR", _days("2026-11-20", 17, lambda i: _bill(2.0)))  # to 6 Dec
    await _keep(billed, "oci1", "USD", _days("2026-08-01", 20, lambda i: _bill(5.0)))  # stopped
    out = await _change(billed, period="week")
    assert out["to"] == "2026-12-03"  # never more than 4 days before today
    eur = next(c for c in out["currencies"] if c["currency"] == "EUR")
    assert eur["now"] == 14.0
