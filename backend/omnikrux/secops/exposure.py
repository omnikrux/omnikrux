"""Entry points (S5c): what the internet, or maybe the internet, can reach, and the known
exploited vulnerabilities behind each.

Sources: Services and Ingresses of repo manifests, the same objects read live from clusters, and
the Cloud app's exposure findings. Scans store what each place held (`ExposureObj`); the entry
points are built from that and from S3's images on request, so a Public on purpose mark or a
fresh exploit list shows at once. Repo and live objects for the same thing, and a cloud load
balancer and the Service behind it, are one entry point.

Rank (Fix first), in this order, ties by EPSS then severity:
  1 internet facing and a KEV vulnerability behind it
  2 internet facing and EPSS 10% or more (critical or high severity)
  3 cloud exposure findings: admin ports, all ports, a public database, an open Kubernetes API
  4 a KEV vulnerability not internet facing
  5 critical identity findings
  6 then severity, then due date
Public on purpose drops an entry point out of 2 and 3, never out of 1."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops import clusterfacts as cf
from omnikrux.secops import exploits, imagenames
from omnikrux.secops.clusterfacts import WORKLOADS, Obj
from omnikrux.secops.models import (
    ExposureObj,
    ExposurePublic,
    ExposureSource,
    Finding,
    Image,
    ImageVuln,
    new_id,
    utc,
)
from omnikrux.secops.rules.base import CHECKS, Hit

log = logging.getLogger(__name__)

PSEUDO_REPO = "exposure:all"  # the repo id of exposure findings
SEVERE = ("critical", "high")
# Cloud rule to (entry point kind, rank-3 reason or None). Cloud owns these findings and their fix.
CLOUD = {
    "open-admin-ports": ("security_group", "admin_port"),
    "all-ports-open": ("security_group", "admin_port"),
    "kubernetes-api-open": ("kubernetes_api", "open_api"),
    "aws-rds-public": ("database", "public_database"),
    "gcp-sql-open": ("database", "public_database"),
    "gcp-sql-public-ip": ("database", "public_database"),
    "oci-adb-public": ("database", "public_database"),
    "azure-db-public-network": ("database", "public_database"),
    "public-storage": ("storage", None),
    "aws-lb-http": ("load_balancer", None),
    "pve-firewall-off": ("other", None),
}
SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return v if isinstance(v, list) else []


# ---------------------------------------------------------------- what scans store


def _tpl_labels(o: Obj) -> dict:
    if o.kind == "Pod":
        return o.labels
    s = _d(_d(o.spec.get("jobTemplate")).get("spec")) if o.kind == "CronJob" else o.spec
    return _d(_d(_d(s.get("template")).get("metadata")).get("labels"))


def _lb(o: Obj) -> list[str]:
    got = _l(_d(_d(o.status).get("loadBalancer")).get("ingress"))
    return [str(x.get("ip") or x.get("hostname")) for x in got if isinstance(x, dict) and (x.get("ip") or x.get("hostname"))]  # fmt: skip


def _internal_lb(o: Obj) -> bool:
    return any(
        ("load-balancer-internal" in k and str(v).lower() == "true")
        or (k == "networking.gke.io/load-balancer-type" and str(v).lower() == "internal")
        for k, v in o.annotations.items()
    )


def rows_of(place: str, objs: list[Obj], managed=None) -> list[ExposureObj]:
    """The Services, Ingresses and workloads of `objs`, kept as small plain values."""
    out = []
    for o in objs:
        s = o.spec
        if o.kind == "Service":
            ports = [
                {"port": p.get("port"), "node": p.get("nodePort")}
                for p in _l(s.get("ports"))
                if isinstance(p, dict)
            ]
            data = {"type": str(s.get("type") or "ClusterIP"), "ports": ports,
                    "selector": _d(s.get("selector")), "external": _l(s.get("externalIPs")),
                    "ranges": _l(s.get("loadBalancerSourceRanges")), "lb": _lb(o),
                    "internal": _internal_lb(o)}  # fmt: skip
        elif o.kind == "Ingress":
            rules = [r for r in _l(s.get("rules")) if isinstance(r, dict)]
            paths = [p for r in rules for p in _l(_d(r.get("http")).get("paths")) if isinstance(p, dict)]  # fmt: skip
            names = [_d(_d(p.get("backend")).get("service")).get("name") for p in paths]
            default = _d(_d(s.get("defaultBackend")).get("service")).get("name")
            data = {"hosts": [str(r["host"]) for r in rules if r.get("host")],
                    "services": [str(n) for n in [*names, default] if n],
                    "tls": bool(s.get("tls")), "lb": _lb(o)}  # fmt: skip
        elif o.kind in WORKLOADS:
            pod = cf.pod_spec(o)
            images = [c.get("image") for k in ("containers", "initContainers")
                      for c in _l(pod.get(k)) if isinstance(c, dict) and c.get("image")]  # fmt: skip
            data = {"labels": _tpl_labels(o), "images": [str(i) for i in images], "kind": o.kind}
        else:
            continue
        kind = "Workload" if o.kind in WORKLOADS else o.kind
        out.append(ExposureObj(id=new_id("xo"), place=place, kind=kind, namespace=o.namespace,
                               name=o.name, path=o.path, line=o.line, data=data,
                               managed={"repo_id": m} if managed and (m := managed(o)) else None))  # fmt: skip
    return out


async def keep_place(session, place: str, rows: list[ExposureObj]) -> None:
    await session.execute(delete(ExposureObj).where(ExposureObj.place == place))
    session.add_all(rows)


async def keep_source(session, place: str, name: str, read: bool, reason: str | None, now) -> None:
    row = await session.get(ExposureSource, place) or ExposureSource(place=place)
    session.add(row)
    row.name, row.read, row.reason = name, read, reason
    if read:
        row.read_at = now


async def forget(session, keep_places: list[str], prefix: str) -> None:
    """Places of one kind that are no longer connected take their rows with them."""
    for table in (ExposureObj, ExposureSource):
        await session.execute(
            delete(table).where(table.place.like(prefix + "%"), table.place.not_in(keep_places))
        )


# ---------------------------------------------------------------- the Cloud part


async def read_clouds(state: Any, session) -> None:
    """Cloud's exposure findings per account. A Cloud app that is not installed leaves nothing;
    one that can't be read says so and keeps what it last gave."""
    try:
        got = await state.hub.call("GET", "/internal/relay/infra/security")
        accounts = got["accounts"]
    except HubAnswered as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "app_not_installed":
            await forget(session, [], "cloud:")
            return
        accounts, why = None, "The Cloud app refused the read."
    except (HubUnreachable, KeyError, TypeError):
        accounts, why = None, "The Cloud app can't be reached."
    if accounts is None:
        await keep_source(session, "cloud:app", "Cloud", False, why, state.clock())
        return
    now = state.clock()
    places = []
    for a in accounts:
        place = f"cloud:{a['id']}"
        places.append(place)
        read = not a.get("error") and bool(a.get("graded_at"))
        why = a.get("error") or (None if read else "It has not been read yet.")
        await keep_source(session, place, str(a.get("name") or a["id"]), read, why, now)
        if not read:
            continue
        rows = []
        for f in _l(a.get("findings")):
            rule = f.get("rule")
            if rule not in CLOUD:
                continue
            ex = _d(f.get("exposure"))
            rows.append(ExposureObj(
                id=new_id("xo"), place=place, kind="Cloud", namespace="", path="", line=None,
                name=str(f.get("resource") or rule),
                data={"rule": rule, "title": f.get("title") or rule,
                      "severity": f.get("severity") or "medium", "address": ex.get("address"),
                      "ports": ex.get("ports"), "resource_kind": ex.get("resource_kind") or f.get("type") or "",
                      "region": f.get("region"), "provider": a.get("provider"), "account": a.get("name")}))  # fmt: skip
        await keep_place(session, place, rows)
    await forget(session, places + ["cloud:app"], "cloud:")
    await session.execute(delete(ExposureSource).where(ExposureSource.place == "cloud:app"))


# ---------------------------------------------------------------- building entry points


def current_rows(rows):
    from omnikrux.secops import images  # images imports scanner imports us

    return images.current_rows(rows)


@dataclass
class Entry:
    key: str
    kind: str
    reach: str
    address: str
    port: int | None
    place: str  # the main place: cluster, else repo, else cloud
    sources: list[str]
    places: list[str]  # every place read for it
    behind: list[dict]
    repo_file: dict | None = None
    cloud: dict | None = None  # the cloud exposure row's data
    lb: tuple = ()
    ns: str = ""
    name: str = ""
    obj_kind: str = ""

    @property
    def id(self) -> str:
        return "ep_" + hashlib.sha1(self.key.encode()).hexdigest()[:12]


def _ns_ok(a: str, b: str) -> bool:
    return a == b or not a or not b


def _entries(rows: list[ExposureObj]) -> list[Entry]:
    by_place: dict[str, list[ExposureObj]] = {}
    for r in rows:
        by_place.setdefault(r.place, []).append(r)
    cands: list[Entry] = []
    for place, items in by_place.items():
        works = [r for r in items if r.kind == "Workload"]
        svcs = [r for r in items if r.kind == "Service"]

        def pods(svc: ExposureObj, works=works) -> list[ExposureObj]:
            sel = svc.data.get("selector") or {}
            return [w for w in works if sel and _ns_ok(w.namespace, svc.namespace)
                    and all(w.data["labels"].get(k) == v for k, v in sel.items())]  # fmt: skip

        def behind(found: list[ExposureObj]) -> list[dict]:
            return [{"workload": w.name, "namespace": w.namespace, "image": i, "image_id": None}
                    for w in found for i in w.data["images"]]  # fmt: skip

        for r in items:
            d = r.data
            sources = ["repo" if place.startswith("repo:") else "live"]
            common = dict(place=place, sources=sources, places=[place], ns=r.namespace,  # noqa: C408
                          name=r.name, obj_kind=r.kind, lb=tuple(d.get("lb") or ()),
                          repo_file={"repo_id": place[5:], "path": r.path, "line": r.line}
                          if place.startswith("repo:") else None)  # fmt: skip
            if r.kind == "Service":
                t = d["type"]
                ports = d["ports"]
                if t == "LoadBalancer" and not d["internal"] and (
                        not d["ranges"] or "0.0.0.0/0" in d["ranges"]):  # fmt: skip
                    kind, reach = "load_balancer", "internet"
                elif t == "NodePort":
                    kind, reach = "node_port", "may_be_reachable"
                elif d["external"]:
                    kind, reach = "external_ip", "may_be_reachable"
                else:
                    continue
                first = ports[0] if ports else {}
                port = first.get("node") if kind == "node_port" else first.get("port")
                address = (d["lb"] or d["external"] or [f"{r.namespace}/{r.name}"])[0]
                cands.append(Entry(f"{place}|Service|{r.namespace}|{r.name}", kind, reach,
                                   str(address), port if isinstance(port, int) else None,
                                   behind=behind(pods(r)), **common))  # fmt: skip
            elif r.kind == "Ingress":
                found = [w for s in svcs if s.name in d["services"] and _ns_ok(s.namespace, r.namespace)
                         for w in pods(s)]  # fmt: skip
                address = (d["hosts"] or d["lb"] or [f"{r.namespace}/{r.name}"])[0]
                cands.append(Entry(f"{place}|Ingress|{r.namespace}|{r.name}", "ingress", "internet",
                                   str(address), 443 if d["tls"] else 80, behind=behind(found),
                                   **common))  # fmt: skip
    return cands


def _merge(into: Entry, other: Entry) -> None:
    into.sources = sorted({*into.sources, *other.sources})
    into.places += [p for p in other.places if p not in into.places]
    seen = {(b["workload"], b["namespace"], b["image"]) for b in into.behind}
    into.behind += [
        b for b in other.behind if (b["workload"], b["namespace"], b["image"]) not in seen
    ]
    into.lb = tuple({*into.lb, *other.lb})
    if other.place.startswith("cluster:"):
        into.place = other.place  # the live place is the one a person looks at


def assemble(rows: list[ExposureObj]) -> list[Entry]:
    """Entry points from stored rows (no images yet). Live objects a repo declares fold into the
    repo's, a cloud load balancer into the Service whose address it has."""
    cands = _entries([r for r in rows if r.kind != "Cloud"])
    live_managed = {(r.place, r.kind, r.namespace, r.name): (r.managed or {}).get("repo_id")
                    for r in rows if r.place.startswith("cluster:")}  # fmt: skip
    entries: list[Entry] = []
    for c in sorted(cands, key=lambda e: e.place.startswith("cluster:")):  # repos first
        repo_id = live_managed.get((c.place, c.obj_kind, c.ns, c.name))
        twin = next((e for e in entries if repo_id and e.place == f"repo:{repo_id}"
                     and e.obj_kind == c.obj_kind and e.name == c.name and _ns_ok(e.ns, c.ns)), None)  # fmt: skip
        if twin is not None:
            _merge(twin, c)
        else:
            entries.append(c)
    for r in (r for r in rows if r.kind == "Cloud"):
        d = r.data
        kind, _ = CLOUD[d["rule"]]
        host = next((e for e in entries if d.get("address") and d["address"] in e.lb), None)
        if host is not None:
            _merge(host, Entry("", "", "", "", None, r.place, ["cloud"], [r.place], []))
            host.cloud = d
            continue
        address = str(d.get("address") or r.name)
        port = (d.get("ports") or [None])[0] if isinstance(d.get("ports"), list) else None
        entries.append(Entry(f"{r.place}|{d['rule']}|{r.name}", kind,
                             "may_be_reachable" if d["rule"] == "pve-firewall-off" else "internet",
                             address, port, r.place, ["cloud"], [r.place], [], cloud=d, name=r.name))  # fmt: skip
    return entries


def _worst(vulns: list[dict]) -> dict | None:
    if not vulns:
        return None
    return min(vulns, key=lambda v: (not v["kev"], -(v["epss"] or 0), SEV.get(v["severity"], 9)))


ADVICE = {
    "admin_port": {
        "why": "An admin port such as SSH or RDP is open to the whole internet, where bots try passwords within minutes.",
        "steps": "Limit the firewall rule to your own addresses, or use a bastion or VPN. Change it in the cloud console or your infrastructure code, then scan again.",
    },
    "public_database": {
        "why": "A database that answers the internet can be attacked directly, with no application in between.",
        "steps": "Turn public access off and reach it from inside the network. Change it in the cloud console or your infrastructure code, then scan again.",
    },
    "open_api": {
        "why": "The Kubernetes API is reachable from the whole internet, so a stolen token works from anywhere.",
        "steps": "Limit the authorized networks of the API endpoint. Change it in the cloud console or your infrastructure code, then scan again.",
    },
}


def rank_of(e: dict, public: bool) -> tuple[int | None, list[str]]:
    """(rank 1 to 3 or None, why) of one entry point; rank 4 and later are findings, not entries."""
    w, why = e["worst"], []
    internet = e["reach"] == "internet"
    why.append("internet_facing" if internet else "may_be_reachable")
    if w and w["kev"]:
        return (1 if internet else None), [*why, "known_exploited"]
    if internet and not public and w and (w["epss"] or 0) >= exploits.EPSS_MIN and w["severity"] in SEVERE:  # fmt: skip
        return 2, [*why, "epss"]
    cloud = e.get("_cloud")
    if cloud and not public and CLOUD[cloud["rule"]][1]:
        return 3, [CLOUD[cloud["rule"]][1]]
    return None, why


async def build(session) -> dict:
    """Everything the Exposure page and Fix first need: entry points (as the API gives them),
    the vulnerabilities behind each (key `_vulns`), the sources and which places were read."""
    rows = list(await session.scalars(select(ExposureObj)))
    entries = assemble(rows)
    public = {p.entry_id: p for p in await session.scalars(select(ExposurePublic))}
    images: dict[str, list[Image]] = {}
    for im in await session.scalars(select(Image)):
        images.setdefault(im.key, []).append(im)
    vulns_of: dict[str, list[ImageVuln]] = {}
    for rs in images.values():
        for r in current_rows(rs):
            vulns_of[r.id] = list(await session.scalars(select(ImageVuln).where(ImageVuln.image_id == r.id)))  # fmt: skip
    wanted = set()
    for e in entries:
        for b in e.behind:
            parsed = imagenames.split(b["image"])
            cur = current_rows(images.get(imagenames.key_of(*parsed[:2]), [])) if parsed else []
            b["_rows"] = cur = [r for r in cur if not parsed[3] or r.digest == parsed[3]] or cur
            b["image_id"] = cur[0].id if cur else None
            wanted |= {v.vuln_id for r in cur for v in vulns_of.get(r.id, [])}
    # shortcut: a GHSA-only vulnerability has no exploit data (Trivy's CVE alias is not kept yet)
    known = await exploits.lookup(session, wanted)
    imgfind = {f.repo_id: f.id for f in await session.scalars(select(Finding).where(
        Finding.check_id == "img.vulnerable", Finding.status.in_(("open", "accepted"))))}  # fmt: skip
    names = {r.place: r.name for r in await session.scalars(select(ExposureSource))}
    out = []
    for e in entries:
        vulns, seen = [], set()
        for b in e.behind:
            for r in b.pop("_rows"):
                for v in vulns_of.get(r.id, []):
                    kev, epss = known.get(v.vuln_id.upper(), (False, None))
                    if (v.vuln_id, r.key) in seen or not (
                        kev or epss is not None or v.severity in SEVERE
                    ):
                        continue
                    seen.add((v.vuln_id, r.key))
                    vulns.append({"vuln_id": v.vuln_id, "severity": v.severity, "kev": kev,
                                  "epss": epss, "package": v.package, "fixed": v.fixed,
                                  "image": r.key})  # fmt: skip
        pub = public.get(e.id)
        place_id = e.place.split(":", 1)[1]
        entry = {
            "id": e.id, "address": e.address, "port": e.port, "kind": e.kind, "reach": e.reach,
            "sources": e.sources,
            "place": {"kind": e.place.split(":")[0], "id": place_id,
                      "name": names.get(e.place) or place_id},
            "repo_file": e.repo_file, "behind": e.behind, "worst": _worst(vulns),
            "public": None if pub is None else {"reason": pub.reason, "by": pub.by,
                                                "at": utc(pub.at).isoformat()},
            "finding_ids": sorted({imgfind[f"image:{v['image']}"] for v in vulns if f"image:{v['image']}" in imgfind}),
            "_vulns": vulns, "_places": e.places, "_cloud": e.cloud,
        }  # fmt: skip
        entry["rank"], entry["_why"] = rank_of(entry, pub is not None)
        reason = CLOUD[e.cloud["rule"]][1] if e.cloud else None
        found = [entry["worst"]["severity"]] if entry["worst"] else []
        found += [e.cloud["severity"]] if reason else []
        entry["severity"] = min(found, key=lambda v: SEV.get(v, 9), default=None)
        entry["advice"] = ADVICE.get(reason)
        out.append(entry)
    out.sort(key=lambda x: (x["rank"] is None, x["rank"] or 0, -((x["worst"] or {}).get("epss") or 0), x["address"]))  # fmt: skip
    return {"entries": out}


async def kev_images(session) -> dict[str, dict]:
    """image key to its worst known exploited vulnerability, for images that have one (rank 4)."""
    out: dict[str, dict] = {}
    by_key: dict[str, list[Image]] = {}
    for im in await session.scalars(select(Image)):
        by_key.setdefault(im.key, []).append(im)
    for key, rs in by_key.items():
        vulns = [v for r in current_rows(rs) for v in await session.scalars(
            select(ImageVuln).where(ImageVuln.image_id == r.id))]  # fmt: skip
        known = await exploits.lookup(session, {v.vuln_id for v in vulns})
        hot = [{"vuln_id": v.vuln_id, "severity": v.severity, "kev": True,
                "epss": known[v.vuln_id.upper()][1]} for v in vulns
               if known.get(v.vuln_id.upper(), (False, None))[0]]  # fmt: skip
        if hot:
            out[key] = _worst(hot)
    return out


# ---------------------------------------------------------------- findings


def hits_of(entries: list[dict]) -> list[Hit]:
    """One finding per internet facing entry point and vulnerability that is known exploited or
    likely exploited."""
    out = []
    for e in entries:
        if e["reach"] != "internet":
            continue
        label = f"{e['place']['name']} {e['address']}"
        for v in e["_vulns"]:
            known = v["kev"]
            if not known and not (
                (v["epss"] or 0) >= exploits.EPSS_MIN and v["severity"] in SEVERE
            ):
                continue
            cid = "exposure.known-exploited" if known else "exposure.likely-exploited"
            c = CHECKS[cid]
            fix = (f"Update {v['package']} to {v['fixed']}: rebuild the image on a newer base image "
                   "or bump the package, then roll the workload out." if v["fixed"]
                   else "No fixed version is out yet. Take it off the internet (remove the Ingress or "
                   "Service, or limit who can reach it) until there is one.")  # fmt: skip
            why = ("Attackers are using this vulnerability now (CISA's list) and the entry point "
                   "can be reached from the internet." if known else
                   f"EPSS puts the chance it is exploited soon at {round((v['epss'] or 0) * 100)}% and "
                   "the entry point can be reached from the internet.")  # fmt: skip
            out.append(Hit(cid, c.severity, f"{e['id']}:{v['vuln_id']}", None, c.title, why,
                           f"{v['vuln_id']} in {v['package'] or v['image']} ({v['image']})", (), fix,
                           f"{label}: {v['vuln_id']}",
                           {"entry_id": e["id"], "address": e["address"], "vuln_id": v["vuln_id"],
                            "image": v["image"], "places": e["_places"], "kev": known,
                            "epss": v["epss"], "image_finding": f"image:{v['image']}"}))  # fmt: skip
    return out


async def run(state: Any, scan_id: str) -> int:
    """After the images scan: read the clouds, then keep the exposure findings. The number of new
    critical findings."""
    from omnikrux.secops import scanner  # the scanner imports this module

    async with state.sessionmaker() as session:
        await read_clouds(state, session)
        await session.commit()
    async with state.sessionmaker() as session:
        built = (await build(session))["entries"]
        status = await exploits.status(session)
        unread = {s.place for s in await session.scalars(select(ExposureSource)) if not s.read}
        hits = hits_of(built)
        # no exploit data ever loaded: nothing can be said either way, so nothing closes
        never = status["loaded_at"] is None and status["kev_date"] is None
        # a running image whose report is not there yet (a fresh digest) is not judged: no close
        waiting = {im.key for im in await session.scalars(select(Image))
                   if im.workloads and im.scanned_at is None}  # fmt: skip

        def hold(f: Finding) -> bool:
            return (never or f.target.get("image") in waiting
                    or any(p in unread for p in f.target.get("places", [])))  # fmt: skip

        critical = await scanner.keep(state, session, scan_id, PSEUDO_REPO, hits, {}, frozenset(),
                                      complete=True, areas=frozenset({"exposure"}), hold=hold)  # fmt: skip
        await session.commit()
    return critical
