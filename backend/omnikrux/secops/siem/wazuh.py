"""Reading Wazuh. One shape, two readers: `DirectReader` talks to a linked Wazuh with the stored
logins; `RelayReader` asks the Kubernetes app, which reads an installed Wazuh with its own
credentials. Both return what the shared shapes in the S6 brief say, so nothing else cares.

Addresses are checked with `blocked_hosts` at each connection, redirects are off, a call times
out after 10 seconds and an answer is cut at 5 MB. An error is a short sentence of ours: never a
response body, an address or a login."""

from __future__ import annotations

import json
import ssl
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.blocked_hosts import REFUSED, is_blocked

MAX_BYTES = 5_000_000
TIMEOUT = httpx.Timeout(10.0)
PAGE = 500
MAX_AGENTS = 5000  # shortcut: more agents than this are not listed, paging when a company has more
RELAY = "/internal/relay/kubernetes/wazuh/"
# The log source tags Security counts, each with the Wazuh field that holds it.
TAG_FIELDS = {"azure": "data.azure", "ms-graph": "data.ms-graph", "office365": "data.office365",
              "gcp": "data.gcp", "github": "data.github"}  # fmt: skip
AWS_FIELD = "data.aws.source"


class SiemError(Exception):
    """Our own plain sentence."""


class Reader(Protocol):
    async def agents(self) -> list[dict]: ...
    async def alerts(self, since: datetime, min_level: int, size: int,
                     agent_id: str | None = None) -> list[dict]: ...  # fmt: skip
    async def source_counts(self, since: datetime) -> dict[str, dict]: ...


def tls_context(ca_pem: str | None) -> ssl.SSLContext:
    """The CA given, or the system's when none. There is no switch to skip the check."""
    try:
        return ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl.create_default_context()
    except ssl.SSLError:
        raise SiemError("The CA certificate could not be read. Paste it as PEM text.") from None


class Http:
    """One Wazuh part (manager or indexer) with its login."""

    def __init__(self, base: str, user: str, password: str, ca_pem: str | None, part: str):
        self.base, self.auth, self.part = base.rstrip("/"), (user, password), part
        self.ctx = tls_context(ca_pem)

    async def call(
        self, method: str, path: str, *, json_body=None, headers=None, basic=True
    ) -> bytes:
        host = urlsplit(self.base).hostname or ""
        if await is_blocked(host):
            raise SiemError(REFUSED)
        try:
            async with httpx.AsyncClient(  # noqa: SIM117 (the client is needed before the stream)
                verify=self.ctx, timeout=TIMEOUT, follow_redirects=False
            ) as c:
                async with c.stream(
                    method,
                    self.base + path,
                    json=json_body,
                    headers=headers,
                    auth=self.auth if basic else None,
                ) as r:
                    if r.status_code in (401, 403):
                        raise SiemError(f"The {self.part} refused the login.")
                    if r.status_code >= 400:
                        raise SiemError(
                            f"The {self.part} answered with an error (status {r.status_code})."
                        )
                    body = b""
                    async for chunk in r.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise SiemError(f"The {self.part} answer was too large to read.")
                    return body
        except SiemError:
            raise
        except httpx.ConnectError as exc:
            if "CERTIFICATE" in str(exc).upper() or isinstance(exc.__cause__, ssl.SSLError):
                raise SiemError(
                    f"The {self.part}'s certificate is not trusted. "
                    "Give the CA certificate it was signed by."
                ) from None
            raise SiemError(f"The {self.part} could not be reached at that address.") from None
        except httpx.TimeoutException:
            raise SiemError(f"The {self.part} did not answer in 10 seconds.") from None
        except httpx.HTTPError:
            raise SiemError(f"The {self.part} could not be read.") from None

    async def json(self, method: str, path: str, **kw) -> Any:
        try:
            return json.loads(await self.call(method, path, **kw))
        except ValueError:
            raise SiemError(f"The {self.part} gave an answer this can't read.") from None


def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


class DirectReader:
    max_alerts = 1000

    def __init__(self, link: dict):
        self.manager = Http(link["manager_url"], link["manager_user"], link["manager_password"],
                            link.get("ca_pem"), "Wazuh server API")  # fmt: skip
        self.indexer = Http(link["indexer_url"], link["indexer_user"], link["indexer_password"],
                            link.get("ca_pem"), "Wazuh indexer")  # fmt: skip

    async def _token(self) -> dict:
        raw = await self.manager.call("POST", "/security/user/authenticate?raw=true")
        return {"Authorization": f"Bearer {raw.decode(errors='ignore').strip()}"}

    async def version(self) -> str:
        got = await self.manager.json("GET", "/", headers=await self._token(), basic=False)
        return str(_d(_d(got).get("data")).get("api_version") or "unknown")

    async def indexer_ok(self) -> None:
        await self.indexer.call("GET", "/")

    async def agents(self) -> list[dict]:
        head, out, offset = await self._token(), [], 0
        while offset < MAX_AGENTS:
            got = _d(
                _d(
                    await self.manager.json(
                        "GET",
                        f"/agents?offset={offset}&limit={PAGE}&select=id,name,ip,status,os.name,"
                        "version,group,lastKeepAlive",
                        headers=head,
                        basic=False,
                    )
                ).get("data")
            )
            items = got.get("affected_items") or []
            out += [{"id": str(a.get("id")), "name": str(a.get("name") or ""), "ip": a.get("ip"),
                     "status": str(a.get("status") or "unknown"), "os": _d(a.get("os")).get("name"),
                     "version": a.get("version"), "group": ",".join(a.get("group") or []),
                     "last_keep_alive": a.get("lastKeepAlive")} for a in items if isinstance(a, dict)]  # fmt: skip
            offset += PAGE
            if not items or offset >= int(got.get("total_affected_items") or 0):
                break
        return [a for a in out if a["id"] != "000"]  # 000 is the manager itself

    async def alerts(self, since, min_level, size, agent_id=None) -> list[dict]:
        must: list[dict] = [{"range": {"timestamp": {"gte": since.isoformat()}}},
                            {"range": {"rule.level": {"gte": min_level}}}]  # fmt: skip
        if agent_id:
            must.append({"term": {"agent.id": agent_id}})
        got = await self.indexer.json("POST", "/wazuh-alerts-*/_search", json_body={
            "size": min(size, 10000), "sort": [{"timestamp": "desc"}], "query": {"bool": {"must": must}},
            "_source": ["timestamp", "rule.id", "rule.level", "rule.description", "agent.id",
                        "agent.name", "agent.ip", "location"]})  # fmt: skip
        out = []
        for h in _d(got.get("hits") if isinstance(got, dict) else None).get("hits") or []:
            s = _d(h.get("_source"))
            rule, agent = _d(s.get("rule")), _d(s.get("agent"))
            out.append({"id": str(h.get("_id")), "timestamp": s.get("timestamp"),
                        "level": int(rule.get("level") or 0), "rule_id": str(rule.get("id")),
                        "description": str(rule.get("description") or ""),
                        "agent": {"id": str(agent.get("id")), "name": agent.get("name"), "ip": agent.get("ip")},
                        "location": s.get("location")})  # fmt: skip
        return out

    async def source_counts(self, since) -> dict[str, dict]:
        last = {"max": {"field": "timestamp"}}
        aggs: dict = {"aws": {"terms": {"field": AWS_FIELD, "size": 50}, "aggs": {"last": last}}}
        for tag, field in TAG_FIELDS.items():
            aggs[tag] = {"filter": {"exists": {"field": field}}, "aggs": {"last": last}}
        got = await self.indexer.json(
            "POST",
            "/wazuh-alerts-*/_search",
            json_body={
                "size": 0,
                "query": {"range": {"timestamp": {"gte": since.isoformat()}}},
                "aggs": aggs,
            },
        )
        a = _d(_d(got).get("aggregations"))
        out = {}
        for b in _d(a.get("aws")).get("buckets") or []:
            out[f"aws.{b['key']}"] = {"events": b["doc_count"], "last_event": _d(b.get("last")).get("value_as_string")}  # fmt: skip
        for tag in TAG_FIELDS:
            b = _d(a.get(tag))
            if b.get("doc_count"):
                out[tag] = {"events": b["doc_count"], "last_event": _d(b.get("last")).get("value_as_string")}  # fmt: skip
        return out


class RelayReader:
    """An installed Wazuh, read by the Kubernetes app. Reads come with no person: this is the
    scanner's own work."""

    max_alerts = 500  # the Kubernetes read answers at most 500 alerts a call

    def __init__(self, hub: Any, cluster_id: str, target: dict | None = None):
        self.hub, self.cid, self.target = hub, cluster_id, target

    async def _ask(self, path: str, body: dict) -> dict:
        ask = {"cluster_id": self.cid, **body, **({"target": self.target} if self.target else {})}
        try:
            got = await self.hub.call("POST", RELAY + path, ask)
        except HubUnreachable:
            raise SiemError("The Kubernetes app could not be reached.") from None
        except HubAnswered as exc:
            say = exc.detail.get("message") if isinstance(exc.detail, dict) else None
            raise SiemError(str(say or "The Kubernetes app refused the read.")[:200]) from None
        if not isinstance(got, dict) or got.get("error"):
            raise SiemError(str(_d(got).get("error") or "The answer could not be read.")[:200])
        return got

    async def agents(self) -> list[dict]:
        out, offset = [], 0
        while offset < MAX_AGENTS:
            got = await self._ask("agents", {"offset": offset, "limit": PAGE})
            out += got.get("items") or []
            offset += PAGE
            if not got.get("items") or offset >= int(got.get("total") or 0):
                break
        return out

    async def alerts(self, since, min_level, size, agent_id=None) -> list[dict]:
        body = {
            "since": since.isoformat(),
            "min_level": min_level,
            "size": min(size, self.max_alerts),
        }
        if agent_id:
            body["agent_id"] = agent_id
        return (await self._ask("alerts", body)).get("items") or []

    async def source_counts(self, since) -> dict[str, dict]:
        return _d((await self._ask("source-counts", {"since": since.isoformat()})).get("counts"))

    async def state(self) -> dict:
        return await self._ask("state", {})


def link_dict(row, box) -> dict:
    """A stored link with its logins decrypted, for one call."""

    def plain(b):
        return box.decrypt(b).decode() if b else ""

    return {"manager_url": row.manager_url, "manager_user": row.manager_user,
            "manager_password": plain(row.manager_password), "indexer_url": row.indexer_url,
            "indexer_user": row.indexer_user, "indexer_password": plain(row.indexer_password),
            "ca_pem": row.ca_pem}  # fmt: skip


def relay_target(row, box) -> dict | None:
    """Where a Wazuh found on a cluster is, with its logins, for the Kubernetes app to read it."""
    if row.mode != "found":
        return None
    link = link_dict(row, box)
    return {**row.place, "ca_pem": link["ca_pem"] or "",
            "logins": {"api": link["manager_password"], "indexer": link["indexer_password"],
                       "api_user": link["manager_user"], "indexer_user": link["indexer_user"]}}  # fmt: skip


def reader_for(state: Any, row) -> Reader:
    """The reader for a stored link row (None means no SIEM: the caller checks first)."""
    if row.mode == "linked":
        return DirectReader(link_dict(row, state.box))
    return RelayReader(state.hub, row.cluster_id, relay_target(row, state.box))


async def test_link(link: dict) -> dict:
    """The result of Test for a full set of logins: each part on its own, in plain words."""
    reader = DirectReader(link)
    out: dict = {"ok": False, "manager": {"ok": False, "version": None, "error": None},
                 "indexer": {"ok": False, "error": None}}  # fmt: skip
    try:
        out["manager"].update(ok=True, version=await reader.version())
    except SiemError as exc:
        out["manager"]["error"] = str(exc)
    try:
        await reader.indexer_ok()
        out["indexer"]["ok"] = True
    except SiemError as exc:
        out["indexer"]["error"] = str(exc)
    out["ok"] = out["manager"]["ok"] and out["indexer"]["ok"]
    return out
