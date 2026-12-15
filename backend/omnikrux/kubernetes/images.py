"""The images running in one cluster, from Trivy Operator's vulnerability and SBOM reports, for
the Security app through the hub relay. Read only. One entry per image digest (per image text
when a report has no digest), every vulnerability, in pages under the relay's size limit."""

import asyncio

from kubernetes_asyncio.client import ApiClient

from omnikrux.kubernetes.security import BUDGET, TRIVY, _d, _image, _list, _read, _size, _workload

SEVERITIES = {"critical", "high", "medium", "low", "unknown"}


def _entry(report: dict, workload: dict) -> tuple[str, dict] | None:
    image = _image(report)
    if image is None:
        return None
    artifact = _d(report.get("artifact"))
    digest = artifact.get("digest") or None
    return digest or image, {
        "image": image,
        "registry": _d(report.get("registry")).get("server"),
        "repository": artifact["repository"],
        "tag": artifact.get("tag") or None,
        "digest": digest,
        "updated": report.get("updateTimestamp"),
        "workloads": [workload],
        "vuln_report": False,  # true once a vulnerability report was read: [] then means clean
        "vulns": [],
        "packages": [],
    }


def _vuln_report(item: dict) -> tuple[str, dict] | None:
    report = _d(item.get("report"))
    got = _entry(report, _workload(item))
    if got is None:
        return None
    got[1]["vuln_report"] = True
    for v in map(_d, _list(report.get("vulnerabilities"))):
        severity = str(v.get("severity") or "").lower()
        got[1]["vulns"].append({
            "id": v.get("vulnerabilityID"),
            "severity": severity if severity in SEVERITIES else "unknown",
            "package": v.get("resource"),
            "installed": v.get("installedVersion"),
            "fixed": v.get("fixedVersion") or None,
            "title": v.get("title") or "",
        })  # fmt: skip
    return got


def _kind(component: dict) -> str:
    for p in map(_d, _list(component.get("properties"))):
        if p.get("name") == "aquasecurity:trivy:PkgType" and p.get("value"):
            return str(p["value"])
    purl = component.get("purl") or ""
    return purl[4:].split("/", 1)[0] if purl.startswith("pkg:") else ""


def _sbom_report(item: dict) -> tuple[str, dict] | None:
    report = _d(item.get("report"))
    got = _entry(report, _workload(item))
    if got is None:
        return None
    for c in map(_d, _list(_d(report.get("components")).get("components"))):
        if c.get("name") and c.get("type") != "operating-system":
            got[1]["packages"].append({
                "name": c["name"],
                "version": c.get("version") or "",
                "purl": c.get("purl") or "",
                "kind": _kind(c),
            })  # fmt: skip
    return got


def _merge(into: dict, reports: list[tuple[str, dict]], field: str, key: tuple) -> None:
    for k, e in reports:
        have = into.setdefault(k, {**e, field: [], "workloads": []})
        have["vuln_report"] = have["vuln_report"] or e["vuln_report"]
        have["updated"] = max(filter(None, (have["updated"], e["updated"])), default=None)
        seen = {tuple(w.values()) for w in have["workloads"]}
        have["workloads"] += [w for w in e["workloads"] if tuple(w.values()) not in seen]
        seen = {tuple(x[f] for f in key) for x in have[field]}
        for x in e[field]:
            if (t := tuple(x[f] for f in key)) not in seen:
                seen.add(t)
                have[field].append(x)


def _pages(images: list[dict]) -> list[list[dict]]:
    """Images in key order packed into pages under BUDGET. An image too big alone drops its
    packages and says so."""
    pages: list[list[dict]] = [[]]
    used = 0
    for image in images:
        size = _size(image)
        if size > BUDGET:
            image["packages"], image["packages_cut"] = [], True
            size = _size(image)
        if pages[-1] and used + size > BUDGET:
            pages.append([])
            used = 0
        pages[-1].append(image)
        used += size
    return pages


async def images(api: ApiClient, page: int) -> dict:
    # shortcut: every request reads the whole cluster again, then cuts page `page`; cache the read
    # when a cluster is big enough for the pages to drift apart
    vulns, sboms = await asyncio.gather(
        _read(api, f"{TRIVY}/vulnerabilityreports", "list vulnerability reports", _vuln_report,
              every=True),
        _read(api, f"{TRIVY}/sbomreports", "list SBOM reports", _sbom_report, every=True),
    )  # fmt: skip
    if vulns is None:
        return {"installed": False, "page": page, "more": False, "images": []}
    for part in (vulns, sboms):
        if part is not None and "error" in part:
            return part
    merged: dict[str, dict] = {}
    _merge(merged, vulns["items"], "vulns", ("id", "package", "installed"))
    if sboms is not None:  # Operator without SBOM scanning: vulnerabilities only
        _merge(merged, sboms["items"], "packages", ("name", "version", "purl"))
    pages = _pages([merged[k] for k in sorted(merged)])
    return {
        "installed": True,
        "page": page,
        "more": page + 1 < len(pages),
        "images": pages[page] if page < len(pages) else [],
        "truncated": bool(vulns.get("truncated") or (sboms or {}).get("truncated")),
    }
