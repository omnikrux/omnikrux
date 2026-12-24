"""The Images area: what runs in the clusters (Trivy Operator's reports, read through the hub),
what the connected registries hold (newest tags, scanned with Trivy), who signed it (cosign) and
which newer tag would fix it. One finding per image (registry/repository), not per tag.

A source that could not be read is a Gap saying why; the findings of what it feeds stay as they
were, never a pass. Registry tokens stay in `state.make_registry`'s hands and never reach a
stored row, a log line or an answer."""

import json
import logging
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, update

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops import code, imagenames, scanner
from omnikrux.secops.imagefacts import ImageRef, ImageScan, Package, Vuln
from omnikrux.secops.models import (
    CodeRef,
    Connection,
    Finding,
    Gap,
    Image,
    ImageVuln,
    PackageRow,
    RegistryConn,
    Repo,
    Sbom,
    Scan,
    Trust,
    new_id,
    utc,
)
from omnikrux.secops.registries import RegistryError
from omnikrux.secops.rules.base import Edit, Hit
from omnikrux.secops.tools import ToolError

log = logging.getLogger(__name__)

RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
PAGES = 200  # relay pages read from one cluster
TAGS_SCANNED = 3  # newest tags of a repository that are scanned
MAX_REPOS = 200  # repositories read from one registry per scan
MAX_SCANS = 30  # registry images scanned per run; the rest waits for the next run
MAX_PROOFS = 10  # newer tags scanned per run
MAX_VERIFY = 40  # signatures checked per run
RECHECK = 86400  # seconds before a signature is looked at again
WORKLOADS_SHOWN = 20
KEYLESS = {
    "github": ("https://token.actions.githubusercontent.com", r"^https://github\.com/{org}/"),
}
REGISTRY_SAYS = {
    "auth": "The registry refused the token. Give the registry a new token.",
    "forbidden": "The token may not list or read these images. Give it read rights.",
    "not_found": "The registry did not find it. It may have been moved or deleted.",
    "rate_limited": "The registry's rate limit was reached. The next scan tries again.",
    "unreachable": "The registry can't be reached. The next scan tries again.",
}


def registry_words(exc: RegistryError, kind: str = "") -> str:
    if kind == "dockerhub" and exc.code == "auth":
        return "Docker Hub refused the login. Check the user name and the access token."
    return REGISTRY_SAYS.get(exc.code, "The registry answered with an error.")


def ident_of(digest: str | None, tag: str | None) -> str:
    return digest or f"tag:{tag}"


def cyclonedx(packages) -> bytes:
    comps = [{"type": "library", "name": p.name, "version": p.version,
              **({"purl": p.purl} if p.purl else {})} for p in packages]  # fmt: skip
    return json.dumps({"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
                       "components": comps}).encode()  # fmt: skip


# ---------------------------------------------------------------- reading the clusters


async def read_clusters(state: Any) -> tuple[list[dict], list[tuple[str, str, str]], bool]:
    """(running images, gaps, all clusters read). A running image: dict with ident fields,
    vulns, packages, workloads."""
    gaps: list[tuple[str, str, str]] = []  # (connection_id, field, need)
    try:
        clusters = await state.hub.call("GET", "/internal/clusters")
    except HubUnreachable:
        return (
            [],
            [
                (
                    "cluster:hub",
                    "cluster",
                    "OmniKrux did not answer the request for running images, so they were not read. The next scan tries again.",
                )
            ],
            False,
        )
    except HubAnswered as exc:
        return (
            [],
            [
                (
                    "cluster:hub",
                    "cluster",
                    f"The hub answered HTTP {exc.status} to the list of clusters.",
                )
            ],
            False,
        )
    found: dict[str, dict] = {}
    ok = True
    for cluster in clusters if isinstance(clusters, list) else []:
        cid, name = str(cluster.get("id", "")), cluster.get("name") or cluster.get("id")
        gap_id = f"cluster:{cid}"
        if not re.fullmatch(r"[A-Za-z0-9_-]+", cid):
            continue
        page, more = 0, True
        while more and page < PAGES:
            try:
                got = await state.hub.call("GET", f"/internal/relay/kubernetes/images/{cid}/{page}")
            except (HubUnreachable, HubAnswered):
                got = {"error": f"The Kubernetes app could not be asked about {name}."}
            if not isinstance(got, dict) or "error" in got:
                ok = False
                msg = (
                    got.get("error")
                    if isinstance(got, dict)
                    else "The Kubernetes app gave an answer this can't read."
                )
                gaps.append((gap_id, "cluster", f"{name}: {msg}"))
                break
            if not got.get("installed"):
                ok = False  # not read: images that run must not close as gone
                gaps.append(
                    (
                        gap_id,
                        "cluster",
                        f"{name}: Trivy Operator is not installed, so running images are not read.",
                    )
                )
                break
            for e in got.get("images") or []:
                parsed = imagenames.split(e.get("image") or "")
                registry = imagenames.host(
                    e.get("registry") or parsed[0] if parsed else e.get("registry") or "docker.io"
                )
                repository = (e.get("repository") or (parsed[1] if parsed else "")).lower()
                if registry == "docker.io" and "/" not in repository:
                    repository = f"library/{repository}"
                if not repository:
                    continue
                digest = e.get("digest")
                ident = ident_of(digest, e.get("tag"))
                mine = found.setdefault(f"{registry}/{repository}\0{ident}", {
                    "registry": registry, "repository": repository, "tag": e.get("tag"),
                    "digest": digest, "ident": ident, "updated": e.get("updated"),
                    "workloads": [], "vulns": [], "packages": [], "cut": False,
                    "vuln_report": False,
                })  # fmt: skip
                # an entry without the flag (or an older Kubernetes app) is not scanned yet
                mine["vuln_report"] = mine["vuln_report"] or e.get("vuln_report") is True
                mine["workloads"] += [{"cluster": name, **w} for w in e.get("workloads") or []]
                mine["vulns"] += e.get("vulns") or []
                mine["packages"] += e.get("packages") or []
                mine["cut"] = mine["cut"] or bool(e.get("packages_cut"))
            more = bool(got.get("more"))
            if got.get("truncated") or (more and page + 1 >= PAGES):
                ok = False
                gaps.append((gap_id, "cluster", f"{name}: only part of its images could be read."))
            page += 1
    pending = [r for r in found.values() if not r["vuln_report"]]
    if pending:
        note = (
            f"Vulnerability report pending for {len(pending)} running images: Trivy Operator "
            "has not written it yet, so they are not counted as clean."
        )
        gaps.append(("cluster:*pending", "cluster", note))
    return list(found.values()), gaps, ok


# ---------------------------------------------------------------- reading the registries


def wanted_repo(reg: RegistryConn, name: str) -> bool:
    return name in reg.chosen if reg.mode == "chosen" else name not in reg.excluded


async def read_registry(state: Any, reg: RegistryConn, db_reason: str | None, budget: dict,
                        known: dict) -> tuple[list[tuple[ImageRef, ImageScan | None]], list, bool, dict]:  # fmt: skip
    """The newest tags of every repository of one registry, scanned when they are not
    already known. (images, gaps, complete, every tag per repository). `known`: key and ident
    of the images whose data is already fresh, so they are not scanned again."""
    gaps: list[tuple[str, str, str]] = []
    out: list[tuple[ImageRef, ImageScan | None]] = []
    listing: dict[str, list[ImageRef]] = {}
    complete = True
    waited = False
    token = state.box.decrypt(reg.token).decode()
    try:
        client = state.make_registry(reg.kind, token, reg.base_url, reg.username)
    except ValueError:
        return (
            [],
            [(reg.id, "registry", "The registry's address or login is not valid.")],
            False,
            {},
        )
    try:
        names = await client.repositories()
        for org in getattr(client, "skipped", []) or []:
            complete = False  # the images of that organization are unknown: nothing closes
            gaps.append(
                (reg.id, "registry", f"The token could not list {org}, so it was not checked.")
            )
        names = [n for n in names if wanted_repo(reg, n)]
        if len(names) > MAX_REPOS:
            gaps.append(
                (reg.id, "registry", f"Checked the first {MAX_REPOS} of {len(names)} repositories.")
            )
            complete = False
        scan_blocked = db_reason
        refs: list[ImageRef] = []
        listing_error: RegistryError | None = None
        try:
            for name in names[:MAX_REPOS]:
                try:
                    listed = await client.tags(name)
                except RegistryError as exc:
                    if exc.code not in ("forbidden", "not_found"):
                        raise
                    complete = False  # this one only: the others are still read
                    gaps.append((reg.id, "registry", f"{name}: {registry_words(exc, reg.kind)}"))
                    continue
                tags = [replace(t, registry=imagenames.host(t.registry)) for t in listed]
                listing[
                    imagenames.key_of(
                        tags[0].registry if tags else imagenames.host(reg.base_url or "docker.io"),
                        name,
                    )
                ] = tags
                refs += tags[:TAGS_SCANNED]
        except RegistryError as exc:  # what was listed is still scanned below
            listing_error = exc
        # never scanned first, then the oldest scan: with more images than the budget, every
        # image gets its turn over the runs instead of the first ones taking all of it
        never = datetime.min.replace(tzinfo=UTC)
        scanned_at = known.get("scanned", {})
        tried = state.__dict__.setdefault("image_tried", {})  # a failed scan counts as an attempt

        def stale_first(r: ImageRef) -> datetime:
            k = (imagenames.key_of(r.registry, r.repository), ident_of(r.digest, r.tag))
            return max(scanned_at.get(k) or never, tried.get(k) or never)

        for ref in sorted(refs, key=stale_first):
            ident = ident_of(ref.digest, ref.tag)
            key = imagenames.key_of(ref.registry, ref.repository)
            if (key, ident) in known["fresh"] or (key, ident) in known["running"]:
                out.append((ref, None))
                continue
            if scan_blocked or budget["scans"] <= 0:
                out.append((ref, None))
                waited = waited or not scan_blocked
                continue
            budget["scans"] -= 1
            try:
                scanned = await state.tools.scan_image(ref, state.trivy_cache, client.auth())
            except ToolError as exc:
                out.append((ref, None))
                # shortcut: kept in memory, a restart forgets it; upgrade with a stored attempt time
                tried[(key, ident)] = state.clock()
                if exc.code == "missing":  # no Trivy at all: the next image fails the same way
                    scan_blocked = exc.message
                else:  # this image only; the others still get scanned
                    gaps.append(
                        (reg.id, "image_scan", f"{ref.repository}:{ref.tag}: {exc.message}")
                    )
                continue
            out.append((ref, scanned))
        if listing_error is not None:
            raise listing_error
        if scan_blocked:
            gaps.append((reg.id, "image_scan", scan_blocked))
        if waited:
            gaps.append((reg.id, "image_scan", "Some images wait for the next scan."))
    except RegistryError as exc:
        complete = False
        if exc.code == "rate_limited":
            budget["scans"] = 0
        gaps.append((reg.id, "registry", registry_words(exc, reg.kind)))
    finally:
        await client.aclose()
    return out, gaps, complete, listing


# ---------------------------------------------------------------- the scan


def worst(vulns) -> str | None:
    return min((v.severity for v in vulns), key=RANK.__getitem__, default=None)


def counts(vulns) -> dict:
    out = {s: 0 for s in RANK}
    for v in vulns:
        out[v.severity] += 1
    return out


def dedupe(rows) -> list:
    seen, out = set(), []
    for v in rows:
        k = (getattr(v, "vuln_id", None) or v.id, v.package, v.installed)
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


async def run(state: Any, scan_id: str) -> int:
    started = state.clock()
    reason = await code.database(state)
    budget = {"scans": MAX_SCANS, "proofs": MAX_PROOFS, "verify": MAX_VERIFY}
    running, gaps, clusters_ok = await read_clusters(state)
    async with state.sessionmaker() as session:
        regs = list(await session.scalars(select(RegistryConn).order_by(RegistryConn.created_at)))
        rows = list(await session.scalars(select(Image)))
    known = {
        "running": {(r["registry"] + "/" + r["repository"], r["ident"]) for r in running},
        "fresh": {(r.key, r.ident) for r in rows
                  if r.scanned_at is not None and r.db_time is not None and reason is None
                  and (state.tools.db_age(state.trivy_cache) or started) <= utc(r.db_time)},
        "scanned": {(r.key, r.ident): utc(r.scanned_at) for r in rows if r.scanned_at is not None},
    }  # fmt: skip
    tried = state.__dict__.setdefault("image_tried", {})
    for k, t in tried.items():
        known["scanned"][k] = max(known["scanned"].get(k) or t, t)
    # the registry whose images were scanned longest ago goes first, so none is always last
    never = datetime.min.replace(tzinfo=UTC)

    def oldest(reg: RegistryConn) -> datetime:
        return min((max(utc(r.scanned_at) if r.scanned_at else never,
                        tried.get((r.key, r.ident)) or never)
                    for r in rows if r.registry_id == reg.id), default=never)  # fmt: skip

    regs.sort(key=oldest)
    listed: list[tuple[RegistryConn, list[tuple[ImageRef, ImageScan | None]]]] = []
    failed_regs: set[str] = set()
    listings: dict[str, tuple[RegistryConn, list[ImageRef]]] = {}
    for reg in regs:
        got, more_gaps, complete, listing = await read_registry(state, reg, reason, budget, known)
        gaps += more_gaps
        listed.append((reg, got))
        if not complete:
            failed_regs.add(reg.id)
        for k, tags in listing.items():
            listings[k] = (reg, tags)
    if reason is not None:
        gaps.append(("trivy", "trivy_db", reason))
    dbdate = state.tools.db_age(state.trivy_cache)
    async with state.sessionmaker() as session:
        await persist(state, session, started, running, listed, clusters_ok, failed_regs, dbdate)
        # Signatures and tag proofs wait minutes on the network: never with a write open, or
        # every other write in Security fails with "database is locked". So commit as we go.
        await session.commit()
        critical = await findings(state, session, scan_id, started, clusters_ok, failed_regs,
                                  listings, budget, dbdate)  # fmt: skip
        await replace_gaps(session, regs, gaps)
        await session.commit()  # the scan is marked done by the caller, after every part ran
    return critical


async def replace_gaps(session, regs, gaps) -> None:
    mine = [r.id for r in regs]
    await session.execute(delete(Gap).where(
        Gap.connection_id.in_(mine) | Gap.connection_id.like("cluster:%") | (Gap.connection_id == "trivy")))  # fmt: skip
    for conn_id, field, need in gaps:
        session.add(Gap(id=new_id("gap"), connection_id=conn_id, field=field, need=need))


async def persist(state, session, now, running, listed, clusters_ok, failed_regs, dbdate) -> None:
    """Images and their vulnerabilities and packages, as read this time."""
    rows = {(r.key, r.ident): r for r in await session.scalars(select(Image))}
    touched: set[str] = set()

    def row_for(registry, repository, tag, digest, ident) -> Image:
        key = imagenames.key_of(registry, repository)
        row = rows.get((key, ident))
        if row is None:
            row = Image(id=new_id("img"), key=key, ident=ident, host=registry,
                        repository=repository, workloads=[], seen_at=now, packages_cut=False)  # fmt: skip
            session.add(row)
            rows[(key, ident)] = row
        row.tag, row.digest, row.seen_at = tag, digest, now
        touched.add(row.id)
        return row

    async def store(row: Image, vulns, packages, sbom: bytes | None, scanned, db) -> None:
        await session.flush()
        await session.execute(delete(ImageVuln).where(ImageVuln.image_id == row.id))
        await session.execute(delete(PackageRow).where(PackageRow.source_kind == "image",
                                                       PackageRow.source_id == row.id))  # fmt: skip
        await session.execute(
            delete(Sbom).where(Sbom.source_kind == "image", Sbom.source_id == row.id)
        )
        for v in vulns:
            session.add(ImageVuln(id=new_id("iv"), image_id=row.id, vuln_id=v.id, severity=v.severity,
                                  package=v.package, installed=v.installed, fixed=v.fixed, title=v.title))  # fmt: skip
        for p in packages:
            session.add(PackageRow(id=new_id("pkg"), source_kind="image", source_id=row.id,
                                   name=p.name, name_lower=p.name.lower(), version=p.version,
                                   purl=p.purl, kind=p.kind))  # fmt: skip
        if packages:
            session.add(Sbom(id=new_id("sbom"), source_kind="image", source_id=row.id,
                             body=sbom or cyclonedx(packages), created_at=now))  # fmt: skip
        row.scanned_at, row.db_time = scanned or now, db

    running_ids: set[str] = set()
    for r in running:
        row = row_for(r["registry"], r["repository"], r["tag"], r["digest"], r["ident"])
        running_ids.add(row.id)
        row.workloads = r["workloads"][:WORKLOADS_SHOWN] + (
            [{"more": len(r["workloads"]) - WORKLOADS_SHOWN}] if len(r["workloads"]) > WORKLOADS_SHOWN else [])  # fmt: skip
        row.packages_cut = r["cut"]
        vulns = [Vuln(v["id"], v["severity"] if v["severity"] in RANK else "low", v["package"] or "",
                      v["installed"] or "", v.get("fixed"), v.get("title") or "")
                 for v in r["vulns"] if v.get("id")]  # fmt: skip
        pk = [Package(p["name"], p["version"], p.get("purl") or "", p.get("kind") or "")
              for p in r["packages"]]  # fmt: skip
        # Operator's report time is when it was scanned; its own database date is not told
        updated = None
        if r.get("updated"):
            try:
                updated = datetime.fromisoformat(str(r["updated"]))
            except ValueError:
                updated = None
        if not r["vuln_report"] and row.scanned_at is not None:
            continue  # the report is being rewritten: keep what this digest was scanned as
        await store(row, vulns, pk, None, updated, None)
        if not r["vuln_report"]:  # packages are known, vulnerabilities are not: not scanned
            row.scanned_at = row.db_time = None
    for reg, items in listed:
        for ref, scanned in items:
            row = row_for(ref.registry, ref.repository, ref.tag, ref.digest,
                          ident_of(ref.digest, ref.tag))  # fmt: skip
            row.registry_id, row.pushed = reg.id, ref.pushed
            if scanned is not None:
                await store(row, scanned.vulns, scanned.packages, scanned.sbom, scanned.scanned,
                            dbdate)  # fmt: skip
    for row in rows.values():
        if row.id in touched:
            if row.id not in running_ids and clusters_ok:
                row.workloads = []
            continue
        runs_here = bool(row.workloads)
        # a row whose source could not be read this time is kept as it was
        if (runs_here and not clusters_ok) or (row.registry_id in failed_regs):
            continue
        await session.execute(delete(ImageVuln).where(ImageVuln.image_id == row.id))
        await session.execute(delete(PackageRow).where(PackageRow.source_kind == "image",
                                                       PackageRow.source_id == row.id))  # fmt: skip
        await session.execute(
            delete(Sbom).where(Sbom.source_kind == "image", Sbom.source_id == row.id)
        )
        await session.delete(row)
    await session.flush()


# ---------------------------------------------------------------- findings


def current_rows(rows: list[Image]) -> list[Image]:
    """What an image is judged by: the digests that run, else the newest scanned one."""
    running = [r for r in rows if r.workloads]
    if (
        running
    ):  # never fall back to an older digest: a running image waiting for its report is unjudged
        return [r for r in running if r.scanned_at is not None]
    scanned = [r for r in rows if r.scanned_at is not None]
    return sorted(scanned, key=lambda r: utc(r.pushed or r.scanned_at), reverse=True)[:1]


def tag_version(tag: str | None):
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?([-+._A-Za-z].*)?", tag or "")
    return (int(m[1]), int(m[2]), int(m[3] or 0), m[4] or "", tag.startswith("v")) if m else None


def newer_tags(current: str | None, tags: list[ImageRef]) -> list[ImageRef]:
    """Up to three newer patch tags of the same major.minor and the same suffix (the highest)."""
    cur = tag_version(current)
    if cur is None:
        return []
    out = []
    for t in tags:
        v = tag_version(t.tag)
        if v and v[:2] == cur[:2] and v[3:] == cur[3:] and v[2] > cur[2] and t.digest:
            out.append((v[2], t))
    return [t for _, t in sorted(out, key=lambda x: x[0], reverse=True)[:3]]


async def keyless_and_keys(session) -> tuple[list[tuple[str, bytes]], list[tuple[str, str]]]:
    keys, ids = [], []
    for t in await session.scalars(select(Trust)):
        if t.kind == "key":
            keys.append((t.name, t.pem.encode()))
        else:
            ids.append((t.issuer, t.identity))
    for conn in await session.scalars(select(Connection)):
        names = {n.split("/")[0] for n in await session.scalars(
            select(Repo.full_name).where(Repo.connection_id == conn.id, Repo.listed))
            if scanner.in_scope(conn, n)}  # fmt: skip
        for org in sorted(names):
            if conn.kind == "github":
                ids.append((KEYLESS["github"][0], KEYLESS["github"][1].format(org=re.escape(org))))
            elif conn.kind == "gitlab":
                base = (conn.base_url or "https://gitlab.com").rstrip("/")
                host = base.split("://", 1)[-1]
                ids.append((base, rf"^https://{re.escape(host)}/{re.escape(org)}/"))
    return keys, list(dict.fromkeys(ids))


async def check_signatures(state, session, rows: list[Image], budget, regs_by_id) -> None:
    keys, ids = await keyless_and_keys(session)
    trust = set(await session.scalars(select(Trust.id)))
    now = state.clock()
    for row in rows:
        if not row.digest or budget["verify"] <= 0:
            continue
        if row.signed_checked and (now - utc(row.signed_checked)).total_seconds() < RECHECK:
            continue
        budget["verify"] -= 1
        reg = regs_by_id.get(row.registry_id)
        auth = None
        if reg is not None:
            try:
                client = state.make_registry(
                    reg.kind, state.box.decrypt(reg.token).decode(), reg.base_url, reg.username
                )
                auth = client.auth()
                await client.aclose()
            except ValueError:
                auth = None
        ref = ImageRef(row.host, row.repository, row.tag, row.digest)
        sig = await state.tools.verify(ref, keys, ids, auth)
        if set(await session.scalars(select(Trust.id))) != trust:
            continue  # the trust list changed while cosign ran: stale, the next scan asks again
        # by id: a registry removed while cosign ran just matches nothing
        await session.execute(update(Image).where(Image.id == row.id).values(
            signature={"state": sig.state, "signer": sig.signer, "issuer": sig.issuer,
                       "provenance": sig.provenance, "note": sig.note},
            signed_checked=now))  # fmt: skip
        await session.commit()


def summary(c: dict, fixable: int) -> str:
    parts = [f"{n} {s}" for s, n in c.items() if n and s in ("critical", "high", "medium")]
    low = c["low"]
    if low:
        parts.append(f"{low} low")
    return ", ".join(parts) + (f", {fixable} have a fix" if fixable else ", none has a fix yet")


def image_title(key: str, c: dict, fixable: int) -> str:
    """What the finding is called: the image first, then how bad, in words."""
    bad = [f"{c[s]} {s}" for s in ("critical", "high") if c.get(s)]
    what = " and ".join(bad) + " flaws" if bad else "known flaws"
    return f"{key} has {what}" + (", some with a fix" if fixable else ", none with a fix yet")


async def findings(
    state, session, scan_id, now, clusters_ok, failed_regs, listings, budget, dbdate
) -> int:
    all_rows = list(await session.scalars(select(Image)))
    regs_by_id = {r.id: r for r in await session.scalars(select(RegistryConn))}
    by_key: dict[str, list[Image]] = {}
    for r in all_rows:
        by_key.setdefault(r.key, []).append(r)
    critical = 0
    proofs = {f.repo_id: (f.target or {}).get("proof") or {} for f in await session.scalars(
        select(Finding).where(Finding.check_id == "img.vulnerable"))}  # fmt: skip
    # the never or longest unchecked first: the signature budget is small too
    to_sign = sorted(
        (r for rows in by_key.values() for r in current_rows(rows)),
        key=lambda r: (r.signed_checked is not None, str(r.signed_checked), r.key),
    )
    await check_signatures(state, session, to_sign, budget, regs_by_id)
    # the oldest (or no) tag proof first: the proof budget is small, so every image gets a turn
    for key, rows in sorted(
        by_key.items(), key=lambda kv: (proofs.get(f"image:{kv[0]}", {}).get("db") or "", kv[0])
    ):
        current = current_rows(rows)
        if not current:
            continue  # nothing of it was scanned: no word either way
        vulns = dedupe([v for r in current for v in await session.scalars(
            select(ImageVuln).where(ImageVuln.image_id == r.id))])  # fmt: skip
        repo_id = f"image:{key}"
        hits = []
        if vulns:
            hits.append(await image_hit(state, session, key, current, rows, vulns, listings,
                                        budget, dbdate, regs_by_id, repo_id))  # fmt: skip
        critical += await scanner.keep(state, session, scan_id, repo_id, hits, {}, frozenset(),
                                       complete=True, areas=frozenset({"images"}))  # fmt: skip
        await session.commit()  # before the next image asks cosign or Trivy
    if clusters_ok and not failed_regs:  # every source answered: an image that is gone closes
        keys = [f"image:{k}" for k in by_key]
        await session.execute(
            update(Finding)
            .where(Finding.area == "images", Finding.repo_id.not_in(keys),
                   Finding.status.in_(scanner.LIVE))
            .values(status="gone", closed_at=state.clock(), note="The image is no longer found.")
        )  # fmt: skip
    scan = await session.get(Scan, scan_id)
    scan.repos_total = scan.repos_done = len(by_key)
    return critical


async def image_hit(state, session, key, current, rows, vulns, listings, budget, dbdate,
                    regs_by_id, repo_id) -> Hit:  # fmt: skip
    c = counts(vulns)
    fixable = sum(1 for v in vulns if v.fixed)
    sev = worst(vulns)
    running = [w for r in current for w in r.workloads if "more" not in w]
    existing = (await session.scalars(select(Finding).where(
        Finding.repo_id == repo_id, Finding.check_id == "img.vulnerable"))).first()  # fmt: skip
    old_proof = (existing.target or {}).get("proof") if existing else None
    proof, edits, fix_repo, steps = await newer_tag(state, session, key, current, vulns, listings,
                                                    budget, dbdate, regs_by_id, old_proof)  # fmt: skip
    target = {
        "image": key, "registry": current[0].host, "repository": current[0].repository,
        "tags": sorted({r.tag for r in rows if r.tag}), "digests": [r.digest for r in current if r.digest],
        "running": running[:WORKLOADS_SHOWN], "counts": c, "fixable": fixable,
        "signature": current[0].signature, "proof": proof, "fix_repo": fix_repo,
    }  # fmt: skip
    return Hit("img.vulnerable", sev, "", None, image_title(key, c, fixable),
               "The image has known vulnerabilities in its operating system or packages.",
               summary(c, fixable), tuple(edits),
               steps or "Rebuild the image on a newer base image, or update the vulnerable packages.",
               key, target)  # fmt: skip


async def newer_tag(state, session, key, current, vulns, listings, budget, dbdate, regs_by_id,
                    old_proof):  # fmt: skip
    """(proof, edits, repo with the edits, steps): the newest-tag check for an image with a fixable
    critical or high. Needs a connected registry for the image's host and files that name it."""
    none = (None, [], None, "")
    if not any(v.fixed and v.severity in ("critical", "high") for v in vulns):
        return none
    refs = list(await session.scalars(select(CodeRef).where(CodeRef.key == key)))
    tag = current[0].tag
    digest = current[0].digest
    entry = listings.get(key)
    if entry is None or tag is None:
        return none
    reg, tags = entry
    if (
        old_proof
        and old_proof.get("from") == digest
        and old_proof.get("db") == (dbdate and dbdate.isoformat())
    ):
        proof = old_proof
    else:
        proof = None
        if budget["proofs"] <= 0 or dbdate is None:
            return none
        have = {v.vuln_id for v in vulns if v.severity == "critical"}
        best = None
        try:
            client = state.make_registry(
                reg.kind, state.box.decrypt(reg.token).decode(), reg.base_url, reg.username
            )
        except ValueError:
            return none
        try:
            for cand in newer_tags(tag, tags):
                budget["proofs"] -= 1
                try:
                    scanned = await state.tools.scan_image(cand, state.trivy_cache, client.auth())
                except ToolError:
                    continue
                left = dedupe(scanned.vulns)
                if any(v.severity == "critical" and v.id not in have for v in left):
                    continue  # it adds a new critical: not a fix
                score = sum(v.severity in ("critical", "high") for v in left)
                if best is None or (score, cand.tag) < (best[0], best[1].tag):
                    best = (score, cand, left)
        finally:
            await client.aclose()
        if best is not None:
            now_count = sum(v.severity in ("critical", "high") for v in vulns)
            proof = {"tag": best[1].tag, "digest": best[1].digest, "from": digest,
                     "db": dbdate.isoformat(), "remaining": counts(best[2]),
                     "fixes": max(now_count - best[0], 0)}  # fmt: skip
        elif old_proof is None:
            proof = None
    if proof is None or proof["fixes"] <= 0:
        return (proof, [], None, "")
    mine = [r for r in refs if r.tag == tag]
    if not mine:
        return (
            proof,
            [],
            None,
            f"Change the tag {tag} to {proof['tag']} where the image is named.",
        )
    repo_id = min({r.repo_id for r in mine})
    edits, used = [], {}
    for r in sorted((r for r in mine if r.repo_id == repo_id), key=lambda r: (r.path, r.start)):
        if any(r.old in o or o in r.old for o in used.get(r.path, ())):
            continue
        used.setdefault(r.path, []).append(r.old)
        edits.append(
            Edit(r.path, r.old, r.old[: r.start] + proof["tag"] + r.old[r.start + r.length :])
        )
    return (proof, edits, repo_id, "")


async def forget_registry(session, registry_id: str) -> None:
    """A removed registry takes its images, their findings' data and its gaps with it."""
    ids = select(Image.id).where(Image.registry_id == registry_id)
    await session.execute(delete(ImageVuln).where(ImageVuln.image_id.in_(ids)))
    await session.execute(delete(PackageRow).where(PackageRow.source_kind == "image",
                                                   PackageRow.source_id.in_(ids)))  # fmt: skip
    await session.execute(delete(Sbom).where(Sbom.source_kind == "image", Sbom.source_id.in_(ids)))
    await session.execute(delete(Image).where(Image.registry_id == registry_id))
    await session.execute(delete(Gap).where(Gap.connection_id == registry_id))
