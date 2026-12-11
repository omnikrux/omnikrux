"""The four price lists as they answer, cut down to the rows the tests read. Shapes are those of
the real APIs; netguard keeps the real ones out of reach."""

import json
import re
from urllib.parse import parse_qs, unquote_plus, urlsplit

from omnikrux.cloud.http import CloudError


def _aws_product(usagetype: str, usd: float) -> str:
    dimension = {"unit": "Hrs", "beginRange": "0", "pricePerUnit": {"USD": f"{usd:.10f}"}}
    return json.dumps(
        {
            "product": {"productFamily": "x", "attributes": {"usagetype": usagetype}},
            "terms": {"OnDemand": {"a": {"priceDimensions": {"b": dimension}}}},
        }
    )


# (service, the filter that names the thing) -> (usage type, USD)
_AWS = {
    ("AmazonEC2", "t3.medium"): ("EUW1-BoxUsage:t3.medium", 0.0416),
    ("AmazonEC2", "gp2"): ("EUW1-EBS:VolumeUsage.gp2", 0.11),
    ("AmazonEC2", "gp3"): ("EUW1-EBS:VolumeUsage.gp3", 0.08),
    ("AmazonRDS", "db.t3.micro"): ("EUW1-InstanceUsage:db.t3.micro", 0.018),
    ("AmazonRDS", "General Purpose"): ("EUW1-RDS:GP2-Storage", 0.115),
    ("AmazonEKS", None): ("EUW1-AmazonEKS-Hours:perCluster", 0.10),
}

_AZURE = [
    # (what the filter must hold, rows)
    ("armSkuName eq 'Standard_B2s'", [
        {"productName": "Virtual Machines BS Series Windows", "skuName": "B2s", "retailPrice": 0.06},
        {"productName": "Virtual Machines BS Series", "skuName": "B2s Spot", "retailPrice": 0.01},
        {"productName": "Virtual Machines BS Series", "skuName": "B2s", "retailPrice": 0.048},
    ]),
    ("skuName eq 'E10 LRS'", [
        {"productName": "Standard SSD Managed Disks", "skuName": "E10 LRS", "meterName": "E10 LRS Disk Mount", "retailPrice": 1.0},
        {"productName": "Standard SSD Managed Disks", "skuName": "E10 LRS", "meterName": "E10 LRS Disk", "retailPrice": 9.6},
    ]),
    ("Azure Database for PostgreSQL", [
        {"productName": "Azure Database for PostgreSQL Flexible Server Burstable BS Series Compute", "skuName": "B1MS", "meterName": "B1MS", "retailPrice": 0.0199},
        {"productName": "Azure Database for PostgreSQL Flex Server Storage", "skuName": "Storage", "meterName": "Storage Data Stored", "retailPrice": 0.1369},
        {"productName": "Azure Database for PostgreSQL Flexible Server General Purpose Ddsv5 Series Compute", "skuName": "vCore", "meterName": "vCore", "retailPrice": 0.106},
        {"productName": "Azure Database for PostgreSQL Flexible Server General Purpose Dsv3 Series Compute", "skuName": "1 vCore", "meterName": "vCore", "retailPrice": 0.1015},
    ]),
    ("serviceName eq 'Azure Database for MySQL'", [
        {"productName": "Azure Database for MySQL Flexible Server Memory Optimized Edsv5 Series Compute", "skuName": "Standard_E4d_v5", "meterName": "4 vCore", "retailPrice": 0.572},
        {"productName": "Azure Database for MySQL Flex Server Storage", "skuName": "Storage", "meterName": "Storage Data Stored", "retailPrice": 0.1369},
    ]),
]  # fmt: skip

_GCP = {
    "6F81-5844-456A": [
        ("E2 Instance Core running in Netherlands", 0, 21811000),
        ("E2 Instance Ram running in Netherlands", 0, 2923000),
        ("Balanced PD Capacity in Netherlands", 0, 100000000),
    ],
    "9662-B51E-5089": [
        ("Cloud SQL for PostgreSQL: Zonal - Micro instance in Netherlands", 0, 10500000),
        ("Cloud SQL for PostgreSQL: Zonal - Standard storage in Netherlands", 0, 170000000),
    ],
}

_OCI = {
    "B93113": [(0.025, None)],
    "B93114": [(0.0015, None)],
    "B108030": [(0.0366, None)],
    "B92426": [(0.04, None)],
    "B91961": [(0.0255, None)],
    "B91962": [(0.0017, None)],
    "B91628": [(0, 0), (0.0255, 10)],  # the first 10 GB are free
}


class Lists:
    """Stands in for `CloudHttp` and `aws_call`. `down` fails the public lists as unreachable,
    `refused` names the clouds that answer 403."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.down = False
        self.refused: set[str] = set()

    def _check(self, cloud: str, what: str) -> None:
        self.calls.append(what)
        if self.down:
            raise CloudError(f"Couldn't reach {cloud}.", status=502)
        if cloud in self.refused:
            raise CloudError("Access denied.", status=403, code="AccessDeniedException")

    def aws_call(self, service, op, action, region, endpoints, keys, **params):
        assert (service, op, region) == ("pricing", "get_products", "us-east-1")
        self._check("aws", f"aws {params['ServiceCode']}")
        # EKS lists more than one page, with the cluster hour on the second
        if params["ServiceCode"] == "AmazonEKS" and "NextToken" not in params:
            return {"PriceList": [_aws_product("EUW1-AutoMode:m5.large", 9.0)], "NextToken": "2"}
        filters = {f["Field"]: f["Value"] for f in params["Filters"]}
        named = [filters.get(k) for k in ("instanceType", "volumeApiName", "volumeType")]
        name = next((n for n in named if n), None)
        listed = _AWS.get((params["ServiceCode"], name))
        return {"PriceList": [_aws_product(*listed)] if listed else []}

    async def json(self, method, url, *, cloud, action, headers=None, json_body=None):
        assert method == "GET"
        if cloud == "Azure":
            self._check("azure", "azure")
            where = unquote_plus(url)
            rows = next((r for key, r in _AZURE if key in where), [])
            return {"Items": [dict(r) for r in rows], "NextPageLink": None}
        if cloud == "Google Cloud":
            self._check("gcp", "gcp")
            assert headers == {"Authorization": "Bearer t"}
            assert parse_qs(urlsplit(url).query)["currencyCode"] == ["USD"]
            service = re.search(r"/services/([^/]+)/skus", url)[1]
            return {
                "skus": [
                    {
                        "description": description,
                        "category": {"usageType": "OnDemand"},
                        "serviceRegions": ["europe-west4"],
                        "pricingInfo": [{"pricingExpression": {"tieredRates": [
                            {"unitPrice": {"units": str(units), "nanos": nanos}}]}}],
                    }
                    for description, units, nanos in _GCP.get(service, [])
                ]
            }  # fmt: skip
        if cloud == "DigitalOcean":
            self._check("digitalocean", "digitalocean")
            assert headers == {"Authorization": "Bearer dop"} and "/sizes?" in url
            return {"sizes": [{"slug": "s-2vcpu-4gb", "price_monthly": 24.0},
                              {"slug": "free-one", "price_monthly": 0}]}  # fmt: skip
        self._check("oci", "oci")
        return {
            "items": [
                {"partNumber": part, "currencyCodeLocalizations": [
                    {"currencyCode": "USD", "prices": [
                        {"value": value} | ({} if low is None else {"rangeMin": low})
                        for value, low in prices]}]}
                for part, prices in _OCI.items()
            ]
        }  # fmt: skip
