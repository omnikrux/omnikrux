"""The four clouds' free public price lists. Never Cost Explorer or another paid call.
Each reader answers `{price key: USD for one unit, or None when the list has no such thing}`."""

import asyncio
import json
import re
from urllib.parse import urlencode

from omnikrux.cloud.endpoints import same_origin
from omnikrux.infra.providers.base import Ctx

_PAGES = 40


async def aws(ctx: Ctx, region: str, keys: list[str]) -> dict[str, float | None]:
    """AWS Price List Query API (`pricing:GetProducts`, free), served from us-east-1."""
    from omnikrux.infra.providers.aws import _call, _keys

    _, secret = await _keys(ctx)
    found = {}
    for key in keys:
        service, filters, wanted = _aws_query(key)
        asked = {
            "ServiceCode": service,
            "MaxResults": 100,
            "Filters": [
                {"Type": "TERM_MATCH", "Field": name, "Value": value}
                for name, value in (filters | {"regionCode": region}).items()
            ],
        }
        for _ in range(_PAGES):
            reply = await _call(
                ctx, secret, "pricing", "get_products", "us-east-1", "read the price list", **asked
            )
            found[key] = _aws_price(reply, wanted)
            asked["NextToken"] = reply.get("NextToken")
            if found[key] is not None or not asked["NextToken"]:
                break
    return found


_ENGINE = {"postgres": "PostgreSQL", "mysql": "MySQL"}


def _aws_query(key: str) -> tuple[str, dict, str]:
    """The service, its filters, and what the usage type must end with."""
    kind, _, rest = key.partition(":")
    if kind == "ec2":
        return "AmazonEC2", {
            "instanceType": rest, "operatingSystem": "Linux", "tenancy": "Shared",
            "preInstalledSw": "NA", "capacitystatus": "Used",
        }, ""  # fmt: skip
    if kind == "ebs":
        return "AmazonEC2", {"productFamily": "Storage", "volumeApiName": rest}, ""
    if kind == "rds":
        engine, _, size = rest.partition(":")
        return "AmazonRDS", {
            "instanceType": size, "databaseEngine": _ENGINE[engine],
            "deploymentOption": "Single-AZ",
        }, ""  # fmt: skip
    if kind == "rds-storage":
        return "AmazonRDS", {
            "productFamily": "Database Storage", "databaseEngine": _ENGINE[rest],
            "deploymentOption": "Single-AZ", "volumeType": "General Purpose",
        }, ""  # fmt: skip
    if kind == "eks":
        return "AmazonEKS", {}, "AmazonEKS-Hours:perCluster"
    if kind == "elb":
        family = "Application" if rest == "application" else "Network"
        return "AWSELB", {"productFamily": f"Load Balancer-{family}"}, "LoadBalancerUsage"
    return "AmazonS3", {"storageClass": "General Purpose", "volumeType": "Standard"}, ""


def _aws_price(reply: dict, ending: str) -> float | None:
    for text in reply.get("PriceList") or []:
        product = json.loads(text)
        if not product["product"]["attributes"].get("usagetype", "").endswith(ending):
            continue
        for term in (product.get("terms", {}).get("OnDemand") or {}).values():
            for tier in term["priceDimensions"].values():
                price = float(tier["pricePerUnit"].get("USD", 0))
                if price > 0 and tier.get("beginRange", "0") == "0":
                    return price
    return None


async def azure(ctx: Ctx, region: str, keys: list[str]) -> dict[str, float | None]:
    """Azure Retail Prices API: public, no login."""
    base = ctx.endpoints.url("azure_prices")
    found = {}
    for key in keys:
        where, matches = _azure_query(key, region)
        url = f"{base}/api/retail/prices?" + urlencode(
            {"$filter": f"{where} and priceType eq 'Consumption'"}
        )
        price = None
        for _ in range(_PAGES):
            reply = await ctx.http.json("GET", url, cloud="Azure", action="read the price list")
            for item in reply.get("Items") or []:
                if price is None and matches(item) and not item.get("tierMinimumUnits"):
                    price = item["retailPrice"]
            url = reply.get("NextPageLink")
            if price is not None or not url or not same_origin(url, base):
                break
        found[key] = price
    return found


def _quoted(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


_FLEXIBLE = {"postgres": "Azure Database for PostgreSQL", "mysql": "Azure Database for MySQL"}


def _azure_query(key: str, region: str):
    """The OData filter, and which of its rows is the price."""
    kind, _, rest = key.partition(":")
    here = f"armRegionName eq {_quoted(region)}"
    if kind == "vm":
        return (
            f"{here} and serviceName eq 'Virtual Machines' and armSkuName eq {_quoted(rest)}",
            lambda i: (
                not i["productName"].endswith("Windows")
                and not re.search(r"Spot|Low Priority", i["skuName"])
            ),
        )
    if kind == "disk":
        return (
            f"{here} and serviceName eq 'Storage' and skuName eq {_quoted(rest)}",
            lambda i: i["meterName"] == f"{rest} Disk" and "Managed Disks" in i["productName"],
        )
    if kind == "lb":
        return (
            "armRegionName eq 'Global' and serviceName eq 'Load Balancer'",
            lambda i: i["meterName"] == "Standard Included LB Rules and Outbound Rules",
        )
    if kind == "blob":
        where = (
            f"{here} and serviceName eq 'Storage' and productName eq 'General Block Blob v2'"
            " and skuName eq 'Hot LRS'"
        )
        return where, lambda i: i["meterName"] == "Hot LRS Data Stored"
    if kind == "db-storage":
        return (
            f"{here} and serviceName eq {_quoted(_FLEXIBLE[rest])}",
            lambda i: i["meterName"] == "Storage Data Stored" and "Flex" in i["productName"],
        )
    engine, _, sku = rest.partition(":")
    where = f"{here} and serviceName eq {_quoted(_FLEXIBLE[engine])}"
    if burst := re.fullmatch(r"B_Standard_(\w+)", sku):
        return (
            where,
            lambda i: (
                "Flexible Server" in i["productName"]
                and (i["meterName"].removesuffix(" vCore").lower() == burst[1].lower())
            ),
        )
    sized = re.fullmatch(r"(?:GP|MO)_Standard_([A-Z])(\d+)([a-z]*)_(v\d)", sku)
    if not sized:
        return where, lambda i: False
    # D4ds_v5 is four vCores of the Ddsv5 series
    series = f" {sized[1]}{sized[3]}{sized[4]} "
    cores = int(sized[2])

    def vcores(i: dict) -> bool:
        """The series lists a price for this many vCores, or for one."""
        if "Flexible Server" not in i["productName"] or series not in i["productName"]:
            return False
        if f"{cores} vCore" in (i["skuName"], i["meterName"]):
            return True
        if i["skuName"] not in ("vCore", "1 vCore"):
            return False
        i["retailPrice"] *= cores
        return True

    return where, vcores


_GCP_SERVICES = {"compute": "6F81-5844-456A", "sql": "9662-B51E-5089",
                 "gke": "CCD8-9BF1-090E", "storage": "95FF-2EF5-5EA1"}  # fmt: skip
_GCP_DISKS = {"pd-standard": "Storage PD Capacity", "pd-balanced": "Balanced PD Capacity",
              "pd-ssd": "SSD backed PD Capacity"}  # fmt: skip


async def gcp(ctx: Ctx, region: str, keys: list[str]) -> dict[str, float | None]:
    """Cloud Billing Catalog API (free), with the lent token."""
    base = ctx.endpoints.url("gcp_billing")
    token = (await ctx.creds())["token"]
    listed: dict[str, list[dict]] = {}
    found = {}
    for key in keys:
        service, pattern = _gcp_query(key)
        if service not in listed:
            rows, page = [], ""
            for _ in range(_PAGES):
                query = urlencode({"pageSize": 5000, "currencyCode": "USD", "pageToken": page})
                reply = await ctx.http.json(
                    "GET", f"{base}/v1/services/{_GCP_SERVICES[service]}/skus?{query}",
                    cloud="Google Cloud", action="read the price list",
                    headers={"Authorization": f"Bearer {token}"},
                )  # fmt: skip
                rows += [
                    s for s in reply.get("skus") or []
                    if s["category"].get("usageType") == "OnDemand"
                    and {region, "global"} & set(s.get("serviceRegions") or [])
                ]  # fmt: skip
                page = reply.get("nextPageToken")
                if not page:
                    break
            listed[service] = rows
        found[key] = next(
            (_gcp_price(s) for s in listed[service] if re.search(pattern, s["description"])), None
        )
    return found


def _gcp_query(key: str) -> tuple[str, str]:
    """The catalog service and what the SKU's description says."""
    kind, _, rest = key.partition(":")
    if kind in ("core", "ram"):
        family = {"n1": "N1 Predefined", "n2d": "N2D AMD"}.get(rest, rest.upper())
        return "compute", rf"^{family} Instance {'Core' if kind == 'core' else 'Ram'} running in"
    if kind == "pd":
        return "compute", rf"^{_GCP_DISKS.get(rest, 'no such disk')}( in |$)"
    if kind == "lb":
        scope = ".*Global" if rest == "global" else "(?!.*Global)"
        return "compute", rf"Forwarding Rule Minimum{scope}"
    if kind == "gke":
        return "gke", r"^(Regional|Zonal) Kubernetes Clusters"
    if kind == "gcs":
        return "storage", r"^Standard Storage (?!.*(Multi|Dual))"
    engine, _, size = rest.partition(":")
    zonal = rf"Cloud SQL for {_ENGINE[engine]}: Zonal - "
    if kind == "sql-shared":
        return "sql", zonal + {"db-f1-micro": "Micro", "db-g1-small": "Small"}[size] + " instance"
    return "sql", zonal + {"sql-core": "vCPU", "sql-ram": "RAM", "sql-disk": "Standard storage"}[
        kind
    ]


def _gcp_price(sku: dict) -> float | None:
    rates = sku["pricingInfo"][0]["pricingExpression"]["tieredRates"]
    for rate in reversed(rates):  # the paid rate, past any free first tier
        price = int(rate["unitPrice"].get("units", 0)) + rate["unitPrice"].get("nanos", 0) / 1e9
        if price > 0:
            return price
    return None


async def oci(ctx: Ctx, region: str, keys: list[str]) -> dict[str, float | None]:
    """Oracle's public price list: one answer for every region, no login."""
    reply = await ctx.http.json(
        "GET", f"{ctx.endpoints.url('oci_prices')}/pls/apex/cetools/api/v1/products/?currencyCode=USD",
        cloud="Oracle Cloud", action="read the price list",
    )  # fmt: skip
    parts = {item["partNumber"]: item for item in reply.get("items") or []}
    found = {}
    for key in keys:
        listed = [
            c["prices"]
            for c in parts.get(key, {}).get("currencyCodeLocalizations") or []
            if c["currencyCode"] == "USD"
        ]
        # the highest tier is the list price: the first tiers are free allowances
        found[key] = max(listed[0], key=lambda p: p.get("rangeMin", 0))["value"] if listed else None
    return found


async def digitalocean(ctx: Ctx, region: str, keys: list[str]) -> dict[str, float | None]:
    """The sizes list of the DigitalOcean API: the login reads it, and it costs nothing."""
    from omnikrux.infra.providers.digitalocean import _get

    prices: dict[str, float | None] = {}
    for page in range(1, _PAGES):
        reply = await _get(ctx, f"sizes?per_page=200&page={page}", "the sizes", "droplet:read")
        for size in reply.get("sizes") or []:
            prices[f"do:{size['slug']}"] = size.get("price_monthly") or None
        if not ((reply.get("links") or {}).get("pages") or {}).get("next"):
            break
    return {key: prices.get(key) for key in keys}


READERS = {"aws": aws, "azure": azure, "gcp": gcp, "oci": oci, "digitalocean": digitalocean}


async def read(provider: str, ctx: Ctx, region: str, keys: list[str]) -> dict[str, float | None]:
    return await asyncio.wait_for(READERS[provider](ctx, region, keys), timeout=60)
