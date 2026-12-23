"""Real spend from recorded billing answers: Azure Cost Management, Oracle Usage, an AWS export."""

import asyncio
import gzip
import io
import json
from datetime import UTC, datetime

import pytest

from omnikrux.cloud.http import CloudError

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
