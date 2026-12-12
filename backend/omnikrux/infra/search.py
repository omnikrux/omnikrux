"""Search over the local copy. Tokens are ANDed: `key=value` (a tag, value prefix),
`type:`, `cloud:`, `region:`, `account:`, `state:`, `group:` (Azure resource group), `service:`
and `env:` (`none`: no such tag),
and plain words (name, id, IP, type, region, account, tags). Quote a value with spaces."""

import shlex

from sqlalchemy import ColumnElement, and_, false, or_, select

from omnikrux.infra.models import Account, Resource

CLOUDS = {"aws": "aws", "amazon": "aws", "azure": "azure", "microsoft": "azure", "gcp": "gcp",
          "google": "gcp", "oci": "oci", "oracle": "oci",
          "hetzner": "hetzner",
          "digitalocean": "digitalocean", "cloudflare": "cloudflare",
          "proxmox": "proxmox",
          "vsphere": "vsphere", "vmware": "vsphere"}  # fmt: skip


def _like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _contains(column, value: str) -> ColumnElement:
    return column.like(f"%{_like(value)}%", escape="\\")


def _starts(column, value: str) -> ColumnElement:
    return column.like(f"{_like(value)}%", escape="\\")


def tokens(q: str) -> list[str]:
    try:
        return shlex.split(q)
    except ValueError:  # an unclosed quote: read it as plain words
        return q.replace('"', " ").replace("'", " ").split()


def conditions(q: str) -> list[ColumnElement]:
    found: list[ColumnElement] = []
    for token in tokens(q.lower()):
        field, colon, value = token.partition(":")
        key, equals, tag_value = token.partition("=")
        if colon and value and field in _FIELDS:
            found.append(_FIELDS[field](value))
        elif equals and key and ":" not in key:
            found.append(_contains(Resource.tags_text, f"\n{key}={tag_value}"))
        else:
            found.append(_contains(Resource.search_text, token))
    return found


def _cloud(value: str) -> ColumnElement:
    provider = CLOUDS.get(value)
    return Resource.provider == provider if provider else false()


def _account(value: str) -> ColumnElement:
    named = select(Account.id).where(_contains(Account.name, value))  # LIKE ignores ASCII case
    return Resource.account_id.in_(named)


_FIELDS = {
    "type": lambda v: or_(Resource.kind == v, _contains(Resource.type, v)),
    "kind": lambda v: Resource.kind == v,
    "cloud": _cloud,
    "provider": _cloud,
    "region": lambda v: _starts(Resource.region, v),
    "account": _account,
    "group": lambda v: _contains(Resource.native_id, f"/resourcegroups/{v}/"),
    "state": lambda v: _starts(Resource.state, v),
    "service": lambda v: Resource.service.is_(None) if v == "none" else Resource.service == v,
    "env": lambda v: Resource.environment.is_(None) if v == "none" else Resource.environment == v,
    "environment": lambda v: (
        Resource.environment.is_(None) if v == "none" else Resource.environment == v
    ),
}


def look_condition(code: str, failing: set[str], search_off: set[str]) -> ColumnElement:
    if code == "accounts_failing":
        return Resource.account_id.in_(failing)
    if code == "search_off":
        return Resource.account_id.in_(search_off)
    if code == "waste":
        return or_(
            *(look_condition(c, failing, search_off) for c in ("stopped_vms", "unattached_disks"))
        )
    return _contains(Resource.looks, f" {code} ")


def where(q: str, look: str | None, failing: set[str], search_off: set[str]) -> ColumnElement:
    parts = conditions(q)
    if look:
        parts.append(look_condition(look, failing, search_off))
    return and_(True, *parts)
