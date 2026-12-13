"""A small Cloudflare account in the fake cloud, in the shapes the API answers."""

from datetime import UTC, datetime, timedelta

from tests.fakecloud import CF_ACCOUNT, CF_TOKEN

NAME = "Shop"
CREATED = "2026-10-01T09:00:00Z"
ZONE = "aaaa1111aaaa1111aaaa1111aaaa1111"
BLOG = "bbbb2222bbbb2222bbbb2222bbbb2222"
CERT = "cccc3333cccc3333cccc3333cccc3333"
UNIVERSAL = "dddd4444dddd4444dddd4444dddd4444"
SOON = (datetime.now(UTC) + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _zone(ident: str, name: str) -> dict:
    return {
        "id": ident,
        "name": name,
        "status": "active",
        "paused": False,
        "type": "full",
        "created_on": CREATED,
        "name_servers": ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"],
        "plan": {"name": "Free Website"},
        "account": {"id": CF_ACCOUNT, "name": NAME},
    }


def _record(ident: str, type_: str, name: str, content: str, **more) -> dict:
    return {"id": ident, "type": type_, "name": name, "content": content, "ttl": 1,
            "proxied": False, "created_on": CREATED} | more  # fmt: skip


def estate(cloud) -> None:
    c = cloud.cloudflare
    c.zones = [_zone(ZONE, "shop.example"), _zone(BLOG, "blog.example")]
    c.dnssec = {ZONE: {"status": "disabled"}, BLOG: {"status": "active"}}
    c.records = {
        ZONE: [
            _record("r0", "NS", "shop.example", "ada.ns.cloudflare.com"),
            _record("r1", "A", "www.shop.example", "203.0.113.7", proxied=True),
            _record("r2", "MX", "shop.example", "mail.shop.example", priority=10),
            _record("r3", "TXT", "shop.example", "v=spf1 -all"),
        ],
        BLOG: [_record("r4", "CNAME", "www.blog.example", "blog.example")],
    }
    c.packs = {
        ZONE: [
            {"id": UNIVERSAL, "type": "universal", "status": "active",
             "hosts": ["shop.example", "*.shop.example"],
             "certificates": [{"expires_on": "2099-01-01T00:00:00Z"}]},
            {"id": CERT, "type": "advanced", "status": "active",
             "hosts": ["pay.shop.example"], "certificate_authority": "lets_encrypt",
             "validation_method": "txt", "validity_days": 90,
             "certificates": [{"expires_on": SOON}]},
        ],
    }  # fmt: skip
    c.buckets = [
        {
            "name": "assets",
            "creation_date": CREATED,
            "location": "WEUR",
            "storage_class": "Standard",
        },
        {"name": "private-logs", "creation_date": CREATED, "location": "WEUR"},
    ]
    c.elsewhere = {
        "eu": [{"name": "eu-data", "creation_date": CREATED, "location": "WEUR"}],
        "fedramp": [{"name": "gov-data", "creation_date": CREATED, "location": "ENAM"}],
    }
    c.managed = {"assets": {"enabled": True, "bucketId": "b1", "domain": "pub-1.r2.dev"}}
    c.custom = {"private-logs": {"domains": []}}


def lend(hub) -> None:
    hub.accounts = [{"id": "c1", "provider": "cloudflare", "name": NAME, "scope": CF_ACCOUNT}]
    hub.lend["c1"] = {"token": CF_TOKEN, "account_id": CF_ACCOUNT}
