"""Images, code, registries, signing and search (S3). Viewers read; operators start scans (the
shared /scans route); admins add, change and remove registries and set what counts as "ours".

GET    /images?source=&severity=&unsigned=   one row per image, worst first, with what was not read
GET    /images/detail?id=<registry/repository>   its tags and digests, vulnerabilities, workloads
GET    /images/sbom?id=&digest=                  the CycloneDX document of one image row
GET    /code?kind=&repo_id=                      the dependency, secret and config findings
GET    /code/sbom?repo_id=                       the CycloneDX document of one repo
GET    /search?q=                                packages in images and repos: `log4j`, `openssl < 3.0.8`
GET    /registries                               the connected registries, never a token
POST   /registries, PATCH|DELETE /registries/{id}   admins; a new registry starts an images scan
GET    /settings/signing, PUT /settings/signing  admins: cosign keys and keyless identities that count as ours"""

import re
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select

from omnikrux.audit.store import actor_of
from omnikrux.secops import images, scanner
from omnikrux.secops.models import (
    Finding,
    Gap,
    Image,
    ImageVuln,
    PackageRow,
    RegistryConn,
    Repo,
    Sbom,
    Trust,
    new_id,
)
from omnikrux.secops.router import (
    DEPENDS,
    WRITE,
    Names,
    audited,
    checked_url,
    fail,
    finding_out,
    iso,
    scope_stamp,
)
from omnikrux.security.identity import require
from omnikrux.stamp import check, guard, stamp

router = APIRouter(prefix="/api/secops", dependencies=DEPENDS)
IMAGE_GAPS = ("registry", "image_scan", "cluster", "trivy_db")


# ---------------------------------------------------------------- images


def sig_out(sig: dict | None) -> dict:
    return sig or {"state": "not_checked", "signer": "", "issuer": "", "provenance": None,
                   "note": "Not looked at yet."}  # fmt: skip


async def gaps_out(session, own: bool = True) -> list[dict]:
    rows = await session.scalars(select(Gap).where(Gap.field.in_(IMAGE_GAPS)))
    return [{"connection_id": g.connection_id, "field": g.field, "need": g.need} for g in rows]


def image_row(key: str, rows: list[Image], vulns: dict, finding: Finding | None) -> dict:
    current = images.current_rows(rows)
    seen = images.dedupe([v for r in current for v in vulns.get(r.id, [])])
    running = any(r.workloads for r in rows)
    in_registry = any(r.registry_id for r in rows)
    c = images.counts(seen)
    top = current[0] if current else None
    return {
        "id": key, "registry": rows[0].host, "repository": rows[0].repository,
        "source": "both" if running and in_registry else "running" if running else "registry",
        "tags": sorted({r.tag for r in rows if r.tag}),
        "workloads": sum(len([w for w in r.workloads if "more" not in w]) for r in rows),
        "counts": c, "fixable": sum(1 for v in seen if v.fixed),
        "worst": images.worst(seen), "scanned": bool(current),
        "scanned_at": iso(top.scanned_at) if top else None,
        "signature": sig_out(top.signature if top else None),
        "finding": None if finding is None else {"id": finding.id, "status": finding.status,
                                                 "title": finding.title, "due": iso(finding.due)},
        "proof": (finding.target or {}).get("proof") if finding else None,
    }  # fmt: skip


async def load(session):
    by_key: dict[str, list[Image]] = {}
    for r in await session.scalars(select(Image)):
        by_key.setdefault(r.key, []).append(r)
    vulns: dict[str, list] = {}
    for v in await session.scalars(select(ImageVuln)):
        vulns.setdefault(v.image_id, []).append(v)
    finds = {f.repo_id: f for f in await session.scalars(
        select(Finding).where(Finding.area == "images", Finding.status.in_(scanner.LIVE)))}  # fmt: skip
    return by_key, vulns, finds


@router.get("/images")
async def list_images(
    request: Request,
    source: Literal["running", "registry", "both"] | None = None,
    severity: Literal["critical", "high", "medium", "low"] | None = None,
    unsigned: bool = False,
) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        by_key, vulns, finds = await load(session)
        out = [image_row(k, rows, vulns, finds.get(f"image:{k}")) for k, rows in by_key.items()]
        registries = len(list(await session.scalars(select(RegistryConn.id))))
        not_checked = await gaps_out(session)
    if source:
        out = [
            r for r in out if r["source"] == source or (source != "both" and r["source"] == "both")
        ]
    if severity:
        out = [r for r in out if r["counts"][severity]]
    if unsigned:
        out = [r for r in out if r["signature"]["state"] in ("unsigned", "other")]
    out.sort(key=lambda r: (images.RANK.get(r["worst"], 9), r["id"]))
    age = state.tools.db_age(state.trivy_cache)
    return {"images": out, "registries": registries, "not_checked": not_checked,
            "trivy_db": iso(age) if age else None}  # fmt: skip


@router.get("/images/detail")
async def image_detail(request: Request, id: str) -> dict:
    async with request.app.state.sessionmaker() as session:
        rows = list(await session.scalars(select(Image).where(Image.key == id)))
        if not rows:
            raise fail(404, "not_found", "This image is not known.")
        vulns = {}
        for v in await session.scalars(
            select(ImageVuln).where(ImageVuln.image_id.in_([r.id for r in rows]))
        ):
            vulns.setdefault(v.image_id, []).append(v)
        finding = (await session.scalars(select(Finding).where(
            Finding.repo_id == f"image:{id}", Finding.check_id == "img.vulnerable",
            Finding.status.in_(scanner.LIVE)))).first()  # fmt: skip
        current = {r.id for r in images.current_rows(rows)}
        gaps = await gaps_out(session)
        full = None if finding is None else finding_out(finding, None, None, True)
    return {
        **image_row(id, rows, vulns, finding),
        "finding_full": full,
        "rows": [{
            "id": r.id, "tag": r.tag, "digest": r.digest, "pushed": iso(r.pushed),
            "scanned_at": iso(r.scanned_at), "current": r.id in current,
            "workloads": r.workloads, "signature": sig_out(r.signature),
            "packages_cut": r.packages_cut,
            "vulns": [{"id": v.vuln_id, "severity": v.severity, "package": v.package,
                       "installed": v.installed, "fixed": v.fixed, "title": v.title}
                      for v in sorted(vulns.get(r.id, []),
                                      key=lambda v: (images.RANK.get(v.severity, 9), v.vuln_id))],
        } for r in sorted(rows, key=lambda r: (not r.workloads, r.tag or ""))],
        "not_checked": gaps,
    }  # fmt: skip


def download(body: bytes, name: str) -> Response:
    safe = re.sub(r"[^A-Za-z0-9._-]", "-", name)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.cdx.json"'})  # fmt: skip


@router.get("/images/sbom")
async def image_sbom(request: Request, id: str, digest: str | None = None) -> Response:
    async with request.app.state.sessionmaker() as session:
        rows = list(await session.scalars(select(Image).where(Image.key == id)))
        pick = [r for r in rows if digest is None or r.digest == digest]
        pick = sorted(
            pick,
            key=lambda r: (not r.workloads, -(r.scanned_at.timestamp() if r.scanned_at else 0)),
        )
        for r in pick:
            body = (await session.scalars(select(Sbom.body).where(
                Sbom.source_kind == "image", Sbom.source_id == r.id))).first()  # fmt: skip
            if body:
                return download(body, f"{id}-{r.tag or 'image'}")
    raise fail(404, "not_found", "No SBOM was made for this image yet.")


# ---------------------------------------------------------------- code


@router.get("/code")
async def code_findings(
    request: Request,
    kind: Literal["dependency", "secret", "config"] | None = None,
    repo_id: str | None = None,
    status: Literal["open", "accepted", "fixed", "gone", "all"] = "open",
) -> dict:
    query = select(Finding).where(Finding.area == "code")
    if status != "all":
        query = query.where(Finding.status == status)
    if kind:
        query = query.where(Finding.check_id == f"code.{kind}")
    if repo_id:
        query = query.where(Finding.repo_id == repo_id)
    async with request.app.state.sessionmaker() as session:
        found = list(await session.scalars(query))
        repos = {r.id: r for r in await session.scalars(select(Repo))}
        gaps = [{"repo": {"id": g.repo_id, "full_name": repos[g.repo_id].full_name}, "need": g.need}
                for g in await session.scalars(select(Gap).where(Gap.field == "code"))
                if g.repo_id in repos]  # fmt: skip
    found.sort(key=lambda f: (scanner.SEVERITY_ORDER.get(f.severity, 9), f.first_seen))
    return {"findings": [finding_out(f, repos.get(f.repo_id)) for f in found[:CODE_LIST_LIMIT]],
            "total": len(found), "not_checked": gaps}  # fmt: skip


@router.get("/code/sbom")
async def code_sbom(request: Request, repo_id: str) -> Response:
    async with request.app.state.sessionmaker() as session:
        body = (await session.scalars(select(Sbom.body).where(
            Sbom.source_kind == "repo", Sbom.source_id == repo_id))).first()  # fmt: skip
        repo = await session.get(Repo, repo_id)
    if body is None or repo is None:
        raise fail(404, "not_found", "No SBOM was made for this repo yet.")
    return download(body, repo.full_name)


# ---------------------------------------------------------------- search

_OP = re.compile(r"^(.*?)\s*(<=|>=|=|<|>)\s*(\S+)\s*$")


def version_key(text: str) -> tuple:
    """Numeric dot parts first, the rest as text.
    shortcut: not every ecosystem's version order (epochs, pre-release tags, distro revisions),
    upgrade to per-ecosystem compare when a user hits a wrong order."""
    parts = re.split(r"[.\-+_~:]", text.strip().lstrip("vV"))
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p != "")


def matches(version: str, op: str, wanted: str) -> bool:
    a, b = version_key(version), version_key(wanted)
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "=": a == b}[op]


CODE_LIST_LIMIT = 2000
SEARCH_ROW_LIMIT = 20000  # package rows read before the version compare
SEARCH_HIT_LIMIT = 1000


@router.get("/search")
async def search(request: Request, q: Annotated[str, Query(min_length=1, max_length=200)]) -> dict:
    m = _OP.match(q)
    name, op, wanted = (m[1], m[2], m[3]) if m else (q, "", "")
    name = name.strip().lower()
    if not name:
        raise fail(422, "search_empty", "Name a package, like log4j or openssl < 3.0.8.")
    async with request.app.state.sessionmaker() as session:
        rows = list(await session.scalars(select(PackageRow).where(
            PackageRow.name_lower.contains(name, autoescape=True)).limit(SEARCH_ROW_LIMIT)))  # fmt: skip
        imgs = {i.id: i for i in await session.scalars(select(Image).where(
            Image.id.in_([r.source_id for r in rows if r.source_kind == "image"])))}  # fmt: skip
        repos = {r.id: r for r in await session.scalars(select(Repo).where(
            Repo.id.in_([r.source_id for r in rows if r.source_kind == "repo"])))}  # fmt: skip
    hits, seen = [], set()
    for r in rows:
        if op and not matches(r.version, op, wanted):
            continue
        if r.source_kind == "image":
            i = imgs.get(r.source_id)
            if i is None:
                continue
            where = {"kind": "image", "id": i.key, "tag": i.tag, "digest": i.digest,
                     "running": bool(i.workloads), "workloads": i.workloads}  # fmt: skip
        else:
            p = repos.get(r.source_id)
            if p is None:
                continue
            where = {"kind": "repo", "id": p.id, "full_name": p.full_name}
        sig = (
            r.name,
            r.version,
            where["kind"],
            where["id"],
            where.get("digest") or where.get("tag"),
        )
        if sig in seen:
            continue
        seen.add(sig)
        hits.append(
            {"package": r.name, "version": r.version, "purl": r.purl, "kind": r.kind, "in": where}
        )
    hits.sort(key=lambda h: (h["package"], version_key(h["version"]), h["in"]["id"]))
    return {
        "query": q,
        "matches": hits[:SEARCH_HIT_LIMIT],
        "truncated": len(hits) > SEARCH_HIT_LIMIT or len(rows) >= SEARCH_ROW_LIMIT,
    }


# ---------------------------------------------------------------- registries

Name = Annotated[str, Field(min_length=1, max_length=100)]
Kind = Literal["ghcr", "dockerhub", "harbor", "acr"]


class RegistryIn(BaseModel):
    kind: Kind
    name: Name
    base_url: Annotated[str, Field(max_length=300)] | None = None
    username: Annotated[str, Field(max_length=200)] | None = None
    token: Annotated[SecretStr, Field(min_length=1, max_length=4000)]
    mode: Literal["all", "chosen"] = "all"
    chosen: Names = []
    excluded: Names = []


class RegistryChange(BaseModel):
    name: Name | None = None
    base_url: Annotated[str, Field(max_length=300)] | None = None
    username: Annotated[str, Field(max_length=200)] | None = None
    token: Annotated[SecretStr, Field(min_length=1, max_length=4000)] | None = None
    mode: Literal["all", "chosen"] | None = None
    chosen: Names | None = None
    excluded: Names | None = None
    version: str | None = None  # the lists this save started from (X150c)


def registry_url(kind: str, base_url: str | None) -> str | None:
    if kind in ("ghcr", "dockerhub"):
        return None  # fixed hosts: nothing to point the token at
    if not base_url:
        raise fail(
            422,
            "base_url_needed",
            "Harbor and Azure Container Registry need their address, like https://harbor.acme.dev.",
        )
    return checked_url(kind, base_url)


def registry_out(reg: RegistryConn) -> dict:
    return {"id": reg.id, "kind": reg.kind, "name": reg.name, "base_url": reg.base_url,
            "username": reg.username, "mode": reg.mode, "chosen": reg.chosen,
            "excluded": reg.excluded, "version": scope_stamp(reg), "created_at": iso(reg.created_at),
            "created_by": reg.created_by, "token_set": True}  # fmt: skip


async def registry_or_404(session, registry_id: str) -> RegistryConn:
    reg = await session.get(RegistryConn, registry_id)
    if reg is None:
        raise fail(404, "not_found", "This registry no longer exists.")
    return reg


@router.get("/registries")
async def registries(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        rows = await session.scalars(select(RegistryConn).order_by(RegistryConn.created_at))
        return {"registries": [registry_out(r) for r in rows]}


@router.post("/registries", status_code=201, dependencies=WRITE)
async def add_registry(body: RegistryIn, request: Request) -> dict:
    state = request.app.state
    if body.kind == "dockerhub" and not body.username:
        raise fail(
            422, "username_needed", "Docker Hub needs the user name that owns the access token."
        )
    reg = RegistryConn(
        id=new_id("reg"), kind=body.kind, name=body.name.strip(),
        base_url=registry_url(body.kind, body.base_url), username=body.username,
        token=state.box.encrypt(body.token.get_secret_value().strip().encode()),
        mode=body.mode, chosen=body.chosen, excluded=body.excluded, created_by=actor_of(request),
    )  # fmt: skip

    async def work():
        async with state.sessionmaker() as session:
            session.add(reg)
            await session.commit()

    await audited(request, "secops_registry_add", "registry", reg.name,
                  {"kind": reg.kind, "base_url": reg.base_url, "mode": reg.mode}, work)  # fmt: skip
    await scanner.start(state, scanner.IMAGES, actor_of(request))
    return registry_out(reg)


@router.patch("/registries/{registry_id}", dependencies=WRITE)
async def change_registry(registry_id: str, body: RegistryChange, request: Request) -> dict:
    state = request.app.state
    async with guard(f"registry:{registry_id}"), state.sessionmaker() as session:
        reg = await registry_or_404(session, registry_id)
        changed = body.model_dump(exclude_unset=True)
        if changed.keys() & {"mode", "chosen", "excluded"}:
            check(body.version, scope_stamp(reg))
        if "base_url" in changed:
            new_url = registry_url(reg.kind, body.base_url)
            if (
                new_url != reg.base_url and body.token is None
            ):  # else the token goes to the new host
                raise fail(422, "token_needed", "A new address needs the token again.")
            reg.base_url = new_url
        for field in ("name", "mode", "chosen", "excluded", "username"):
            if changed.get(field) is not None:
                setattr(reg, field, changed[field].strip() if field == "name" else changed[field])
        if reg.kind == "dockerhub" and not reg.username:
            raise fail(
                422, "username_needed", "Docker Hub needs the user name that owns the access token."
            )
        if body.token is not None:
            reg.token = state.box.encrypt(body.token.get_secret_value().strip().encode())

        async def work():
            await session.commit()

        await audited(request, "secops_registry_change", "registry", reg.name,
                      {"fields": sorted(changed.keys() - {"version"})}, work)  # fmt: skip
        out = registry_out(reg)
    await scanner.start(state, scanner.IMAGES, actor_of(request))
    return out


@router.delete("/registries/{registry_id}", status_code=204, dependencies=WRITE)
async def remove_registry(registry_id: str, request: Request) -> None:
    state = request.app.state
    async with state.sessionmaker() as session:
        reg = await registry_or_404(session, registry_id)

        async def work():
            await images.forget_registry(session, reg.id)
            await session.delete(reg)
            await session.commit()

        await audited(request, "secops_registry_remove", "registry", reg.name,
                      {"kind": reg.kind}, work)  # fmt: skip


# ---------------------------------------------------------------- signing


class KeyIn(BaseModel):
    name: Name
    pem: Annotated[str, Field(min_length=1, max_length=4000)]


class IdentityIn(BaseModel):
    name: Name
    issuer: Annotated[str, Field(min_length=1, max_length=300)]
    identity: Annotated[str, Field(min_length=1, max_length=500)]  # a regular expression


class SigningIn(BaseModel):
    keys: Annotated[list[KeyIn], Field(max_length=50)] = []
    identities: Annotated[list[IdentityIn], Field(max_length=100)] = []
    version: str | None = None  # the list this save started from (X150c)


def signing_stamp(rows: list[Trust]) -> str:
    """Public keys and identity patterns only: nothing secret is in the list."""
    return stamp([(t.kind, t.name, t.pem, t.issuer, t.identity) for t in rows])


@router.get("/settings/signing")
async def signing(request: Request) -> dict:
    require(request, "secops", "admin")
    async with request.app.state.sessionmaker() as session:
        rows = list(await session.scalars(select(Trust).order_by(Trust.created_at, Trust.name)))
        _, ids = await images.keyless_and_keys(session)
    return {"keys": [{"name": t.name, "pem": t.pem} for t in rows if t.kind == "key"],
            "identities": [{"name": t.name, "issuer": t.issuer, "identity": t.identity}
                           for t in rows if t.kind == "identity"],
            "defaults": [{"issuer": i, "identity": rx} for i, rx in ids],
            "version": signing_stamp(rows)}  # fmt: skip


@router.put("/settings/signing", dependencies=WRITE)
async def set_signing(body: SigningIn, request: Request) -> dict:
    """Replaces the whole list. Signatures are looked at again on the next scan."""
    for k in body.keys:
        if "-----BEGIN PUBLIC KEY-----" not in k.pem or "-----END PUBLIC KEY-----" not in k.pem:
            raise fail(
                422,
                "key_invalid",
                f"{k.name}: give the cosign public key as a PEM, from cosign.pub.",
            )
    for i in body.identities:
        try:
            re.compile(i.identity)
        except re.error:
            raise fail(
                422, "identity_invalid", f"{i.name}: the identity is not a valid pattern."
            ) from None
        if not i.issuer.startswith("https://"):
            raise fail(422, "issuer_invalid", f"{i.name}: the issuer is an https address.")
    state = request.app.state
    actor = actor_of(request)

    async def work():
        async with state.sessionmaker() as session:
            for old in await session.scalars(select(Trust)):
                await session.delete(old)
            for k in body.keys:
                session.add(Trust(id=new_id("trust"), kind="key", name=k.name.strip(),
                                  pem=k.pem.strip() + "\n", created_by=actor))  # fmt: skip
            for i in body.identities:
                session.add(Trust(id=new_id("trust"), kind="identity", name=i.name.strip(),
                                  issuer=i.issuer, identity=i.identity, created_by=actor))  # fmt: skip
            for row in await session.scalars(select(Image)):
                row.signature, row.signed_checked = None, None
            await session.commit()

    async with guard("signing"):  # the check and the write are one step
        async with state.sessionmaker() as session:
            rows = list(await session.scalars(select(Trust).order_by(Trust.created_at, Trust.name)))
        check(body.version, signing_stamp(rows))
        await audited(request, "secops_signing_change", "signing", "Signing",
                      {"keys": len(body.keys), "identities": len(body.identities)}, work)  # fmt: skip
    await scanner.start(state, scanner.IMAGES, actor)
    return await signing(request)
