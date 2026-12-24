"""The Code area: dependencies, secrets and misconfigurations in a repo's files, found by Trivy
on a temporary copy of the files the scan already read. Hits go through `scanner.keep`; a part
that could not be checked is a Gap named "code", never a pass. The same pass records which
images the files name (`CodeRef`) so a newer tag can be proposed as a fix."""

import hashlib
import json
import logging
import re
import shutil
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import delete, select

from omnikrux.secops import imagenames
from omnikrux.secops.imagefacts import CodeHit
from omnikrux.secops.models import CodeRef, Finding, Gap, PackageRow, Repo, Sbom, new_id
from omnikrux.secops.platforms import PlatformError
from omnikrux.secops.rules.base import Edit, Hit, mask, repl
from omnikrux.secops.tools import ToolError, cosign, kyverno, trivy

log = logging.getLogger(__name__)

MAX_CODE_FILES = 300
REFRESH = timedelta(hours=24)  # the Trivy database is fetched when older than this
RETRY = timedelta(hours=1)  # after a failed fetch
STALE = timedelta(hours=48)  # older than this: Trivy results are not trusted
LOCKS = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "package.json", "requirements.txt",
    "poetry.lock", "Pipfile.lock", "uv.lock", "go.mod", "go.sum", "Cargo.lock", "Gemfile.lock",
    "composer.lock", "pom.xml", "build.gradle",
}  # fmt: skip
SECRETY = (".env", ".pem", ".properties", ".ini", ".cfg", ".conf", ".tfvars", ".tf")
K8S_DIRS = (
    "k8s", "kubernetes", "manifests", "deploy", "helm", "charts", "chart", "kustomize",
    "argocd", "argo", "apps", "clusters", "flux", "gitops", "infrastructure", "policies", "kyverno",
)  # fmt: skip
SKIP_DIRS = ("node_modules", "vendor", ".git", "dist", "build", "testdata", "fixtures")
# One problem found by two scanners counts once. Trivy's rule and Security's own check mean the
# same thing: same repo, same file, and for the secret pair the same line.
TWINS = {
    "DS-0031": "docker.secret-in-env",
    "DS-0002": "docker.runs-as-root",
    "DS-0001": "docker.base-image-latest",
    "DS-0026": "docker.no-healthcheck",
}
SAME_LINE = {"DS-0031", "DS-0001"}
DB_OLD = (
    "The Trivy vulnerability database is older than two days and could not be refreshed, "
    "so code was not checked. OmniKrux tries again on the next scan."
)


def wanted(path: str) -> bool:
    p = PurePosixPath(path.replace("\\", "/"))
    if any(part in SKIP_DIRS for part in p.parts[:-1]):
        return False
    name = p.name
    if (
        name in LOCKS
        or name.startswith(".env")
        or name.lower().startswith("docker-compose")
        or re.fullmatch(r"compose(\..+)?\.ya?ml", name)
    ):
        return True
    if name.endswith(SECRETY):
        return True
    return (
        name.endswith((".yaml", ".yml"))
        and any(d in K8S_DIRS for d in p.parts[:-1])
        or (name in ("Chart.yaml", "values.yaml"))
    )


async def read_files(
    platform, repo, paths, files: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    """The files Code needs: what the scan already read plus the other wanted ones (capped).
    A rate limit goes up and pauses the scan."""
    want = sorted(p for p in paths if wanted(p) and p not in files)
    out = {p: t for p, t in files.items() if wanted(p) or _is_docker(p)}
    notes = []
    unread = 0
    for path in want[:MAX_CODE_FILES]:
        try:
            text = await platform.read(repo, path)
        except PlatformError as exc:
            if exc.code == "rate_limited":
                raise
            text = None
        if text is None:  # too big or refused: its findings must stay as they were
            unread += 1
        else:
            out[path] = text
    if unread:
        notes.append(
            f"{unread} dependency or config files could not be read, so they were not checked."
        )
    if len(want) > MAX_CODE_FILES:
        notes.append(
            f"Checked the first {MAX_CODE_FILES} of {len(want)} dependency and config files."
        )
    return out, notes


def _is_docker(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.startswith("Dockerfile") or name.endswith(".dockerfile")


class Tools:
    """The programs Security runs, in one place so tests can swap them."""

    db_age = staticmethod(trivy.db_age)
    refresh_db = staticmethod(trivy.refresh_db)
    scan_fs = staticmethod(trivy.scan_fs)
    scan_image = staticmethod(trivy.scan_image)
    verify = staticmethod(cosign.verify)
    dry_run = staticmethod(kyverno.dry_run)


async def database(state: Any) -> str | None:
    """Make sure Trivy has a recent database. None when it does; else why code and images
    could not be checked, in plain words."""
    async with state.trivy_lock:
        now = state.clock()
        age = state.tools.db_age(state.trivy_cache)
        if age is None or now - age >= REFRESH:
            tried = getattr(state, "trivy_tried", None)
            if tried is not None and now - tried < RETRY:  # a failed fetch is not repeated per repo
                if age is None or now - age >= STALE:
                    return state.trivy_error
            else:
                try:
                    await state.tools.refresh_db(state.trivy_cache)
                    state.trivy_tried = None
                except ToolError as exc:
                    state.trivy_tried, state.trivy_error = now, exc.message
                    if age is None or now - age >= STALE:
                        return exc.message
                age = state.tools.db_age(state.trivy_cache)
        if age is None:
            return "Trivy has no vulnerability database yet."
        if now - age >= STALE:
            return DB_OLD
    return None


# ---------------------------------------------------------------- images the files name

_FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)", re.IGNORECASE)
_IMAGE = re.compile(r"^(\s*-?\s*image:\s*[\"']?)([^\s\"'#]+)")
_REPO = re.compile(r"^(\s*)repository:\s*[\"']?([^\s\"'#]+)")
_TAG = re.compile(r"^(\s*)tag:\s*[\"']?([^\s\"'#]+)")


MAX_REFS = 200  # image lines of one file that can get a tag fix


def _window(text: str, idx: int) -> tuple[str, int] | None:
    """The smallest run of lines around line `idx` that occurs once in the file, and where that
    run's text starts inside the file's line `idx` offset."""
    lines = text.split("\n")
    a = b = idx
    while b - a < 50:  # a wider window costs too much in a file of equal blocks: no ref then
        old = "\n".join(lines[a : b + 1])
        if text.find(old, text.find(old) + 1) < 0:  # stops at a second copy
            return old, sum(len(x) + 1 for x in lines[a:idx])
        if a > 0:
            a -= 1
        elif b < len(lines) - 1:
            b += 1
        else:
            break
    return None


def refs_in(path: str, text: str) -> list[dict]:
    """[{key, tag, old, start, length}] for each image with a tag these lines name."""
    out = []
    lines = text.split("\n")
    tried = 0

    def add(idx: int, name: str, col: int, tag: str) -> None:
        nonlocal tried
        tried += 1
        if tried > MAX_REFS:  # each one searches the whole file
            return
        win = _window(text, idx)
        if win is None or not tag:
            return
        old, off = win
        out.append({"key": name, "tag": tag, "old": old, "start": off + col, "length": len(tag)})

    for i, line in enumerate(lines):
        if _is_docker(path):
            m = _FROM.match(line)
            if m:
                parsed = imagenames.split(m[1])
                if parsed and parsed[2] and not parsed[3]:
                    add(
                        i,
                        imagenames.key_of(parsed[0], parsed[1]),
                        line.index(m[1]) + len(m[1]) - len(parsed[2]),
                        parsed[2],
                    )
        elif path.endswith((".yaml", ".yml")):
            m = _IMAGE.match(line)
            if m:
                parsed = imagenames.split(m[2])
                if parsed and parsed[2] and not parsed[3]:
                    add(
                        i,
                        imagenames.key_of(parsed[0], parsed[1]),
                        len(m[1]) + len(m[2]) - len(parsed[2]),
                        parsed[2],
                    )
                continue
            r = _REPO.match(line)
            if r:
                for j in range(i + 1, min(i + 4, len(lines))):
                    t = _TAG.match(lines[j])
                    if t and t[1] == r[1]:
                        parsed = imagenames.split(r[2])
                        if parsed and not parsed[2]:
                            add(j, imagenames.key_of(parsed[0], parsed[1]),
                                lines[j].index(t[2]), t[2])  # fmt: skip
                        break
    return out


# ---------------------------------------------------------------- dependency fixes


def _numbers(version: str) -> tuple[int, ...] | None:
    """A plain release number as something to compare; None for anything else (pre-releases,
    pseudo-versions): those can't be shown to be newer."""
    v = version.strip().removeprefix("v").split("+")[0]
    if not re.fullmatch(r"\d{1,12}(\.\d{1,12}){0,5}", v):
        return None
    parts = [int(p) for p in v.split(".")]
    return tuple(parts + [0] * (6 - len(parts)))


def _has_fix(version: tuple, fixes: list[tuple]) -> bool:
    """Whether a version carries a fix listed per branch ("3.2.13, 4.0.4")."""
    if version in fixes:
        return True
    same = [f for f in fixes if f[:2] == version[:2]]  # its own major.minor branch has a fix
    if same:
        return min(same) <= version
    return version > max(
        [f for f in fixes if f[0] == version[0]] or fixes
    )  # newer than every fix of its major


def fix_version(installed: str, fixes: list[str]) -> str | None:
    """The lowest listed version above the installed one that fixes every vulnerability, on the
    installed major when one does. `fixes` has Trivy's "Fixed version" of each vulnerability.
    None when that can't be shown, so nothing is ever downgraded or half fixed."""
    have = _numbers(installed)
    lists = [{_numbers(v): v.strip() for v in f.split(",")} for f in fixes]
    lists = [{} if None in found else found for found in lists]  # one unreadable option: unknown
    if have is None or not lists or not all(lists):
        return None
    newer = {n: text for found in lists for n, text in found.items() if n > have}
    for n in sorted(newer, key=lambda n: (n[0] != have[0], n)):
        if all(_has_fix(n, list(found)) for found in lists):
            return newer[n]
    return None


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def bump_edit(
    lock: str, files: dict[str, str], package: str, installed: str, fixed: str
) -> Edit | None:
    """Raise the version in the manifest line (never in a lockfile: the user's install step
    refreshes that). None when the manifest has no such line, or already asks for more."""
    folder = str(PurePosixPath(lock).parent)
    sibling = lambda n: n if folder in ("", ".") else f"{folder}/{n}"
    name = PurePosixPath(lock).name
    if name in ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "package.json"):
        path = sibling("package.json")
        text = files.get(path)
        rx = re.compile(rf'^(\s*"{re.escape(package)}"\s*:\s*")([\^~]?)([^"]+)(")')
        new = lambda m: f"{m[1]}{m[2]}{fixed.lstrip('v')}{m[4]}"
    elif name in ("requirements.txt",):
        path, text = lock, files.get(lock)
        rx = re.compile(rf"^({re.escape(package)}\s*(?:==|>=|~=)\s*)([\w.\-+]+)()", re.IGNORECASE)
        new = lambda m: f"{m[1].replace('>=', '==').replace('~=', '==')}{fixed}"
    elif name in ("go.mod", "go.sum"):
        path = sibling("go.mod")
        text = files.get(path)
        rx = re.compile(rf"^(\s*(?:require\s+)?{re.escape(package)}\s+)(v[\w.\-+]+)()")
        new = lambda m: f"{m[1]}v{fixed.lstrip('v')}"
    else:
        return None
    if text is None:
        return None
    for i, line in enumerate(text.split("\n")):
        m = rx.match(line.rstrip("\r"))
        if m:
            asked, want = (
                _numbers(m[2] if path.endswith(("requirements.txt", "go.mod")) else m[3]),
                _numbers(fixed),
            )
            if asked and want and asked > want:
                return None
            return repl(path, text, i, new(m))
    return None


# ---------------------------------------------------------------- hits

SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _fixed_list(hs: list[CodeHit]) -> str:
    shown = ", ".join(f"{h.check}: {h.fixed or 'none yet'}" for h in hs[:10])
    return shown + (f" and {len(hs) - 10} more" if len(hs) > 10 else "")


def _line_hash(files: dict[str, str], h: CodeHit) -> str | None:
    """A short hash of the source line of a secret (never the line itself): it tells two secrets
    of one rule in one file apart when the file changes above them."""
    lines = files.get(h.path, "").splitlines()
    if not h.line or h.line > len(lines):
        return None
    return hashlib.sha256(lines[h.line - 1].encode()).hexdigest()[:16]


def anchor(hits: list[Hit], stored: list[Finding]) -> list[Hit]:
    """Secrets of one rule in one file are told apart by their order ("#2"). A new secret above
    an accepted one must not take its place: a hit whose line hash equals a stored finding's
    takes that finding's place, the others take the free numbers. Old rows without a hash match
    by order, as before."""
    out: list[Hit] = []
    for (path, rule), group in groupby_secret(hits).items():
        mine = [f for f in stored if f.path == path and (f.target or {}).get("rule") == rule]
        taken: dict[int, str] = {}
        claimed: set[str] = set()
        for i, h in enumerate(group):
            lh = (h.target or {}).get("lh")
            mate = next((f for f in mine if lh and (f.target or {}).get("lh") == lh
                         and f.place not in claimed), None)  # fmt: skip
            if mate is not None:
                taken[i] = mate.place
                claimed.add(mate.place)
        # a stored secret that changed or went away keeps its place: a new one must not inherit it
        claimed |= {f.place for f in mine if (f.target or {}).get("lh") and f.place not in claimed}
        n = 0
        for i, h in enumerate(group):
            if i not in taken:
                while (place := rule if n == 0 else f"{rule} #{n + 1}") in claimed:
                    n += 1
                claimed.add(place)
                taken[i] = place
                n += 1
        for i, h in enumerate(group):
            old, new = h.place[len(rule) :], taken[i][len(rule) :]
            out.append(h if h.place == taken[i] else replace(
                h, place=taken[i], evidence=h.evidence.removesuffix(old) + new))  # fmt: skip
    return out + [h for h in hits if not (h.check == "code.secret" and h.target)]


def groupby_secret(hits: list[Hit]) -> dict[tuple[str, str], list[Hit]]:
    groups: dict[tuple[str, str], list[Hit]] = {}
    for h in hits:
        if h.check == "code.secret" and h.target:
            groups.setdefault((h.path, h.target["rule"]), []).append(h)
    return groups


def to_hits(raw: list[CodeHit], files: dict[str, str]) -> list[Hit]:
    """Trivy's rows as Security hits: one per package and lockfile, one per secret, one per
    misconfiguration. A secret's text is only ever its masked form."""
    out: list[Hit] = []
    deps: dict[tuple[str, str], list[CodeHit]] = {}
    seen: dict[tuple[str, str], int] = {}
    for h in sorted(raw, key=lambda h: (h.path, h.line or 0, h.check)):
        if h.kind == "dependency":
            deps.setdefault((h.path, h.package), []).append(h)
            continue
        n = seen[(h.path, h.check)] = seen.get((h.path, h.check), 0) + 1
        suffix = "" if n == 1 else f" #{n}"
        secret = h.kind == "secret"
        check = "code.secret" if secret else "code.config"
        evidence = mask(h.evidence)[:300] + suffix
        out.append(Hit(
            check, h.severity, h.path, h.line, h.title,
            "A secret in a file is readable by everyone with the repo and stays in its history."
            if secret else "The scanner flags this setting as risky. Its rule, named on the finding, says what to change.",
            evidence, (),
            "Remove the secret from the file, revoke it where it was issued, and keep it in a secret store."
            if secret else "Change the setting as the rule describes.",
            h.check + suffix, {"rule": h.check} | ({"lh": _line_hash(files, h)} if secret else {}),
        ))  # fmt: skip
    for (path, package), hs in sorted(deps.items()):
        versions = sorted({h.installed for h in hs})  # a lockfile can hold several versions
        installed = ", ".join(versions)
        single = len(versions) == 1
        worst = min(hs, key=lambda h: SEV[h.severity]).severity
        fixed = fix_version(versions[0], [h.fixed or "" for h in hs]) if single else None
        edit = bump_edit(path, files, package, installed, fixed) if fixed else None
        vulns = [{"id": h.check, "severity": h.severity, "fixed": h.fixed, "title": h.title,
                  "installed": h.installed}
                 for h in sorted(hs, key=lambda h: (SEV[h.severity], h.check))]  # fmt: skip
        out.append(Hit(
            "code.dependency", worst, path, None,
            f"{package} {installed}: {len(hs)} known vulnerabilit{'y' if len(hs) == 1 else 'ies'}",
            "This version of the package has known vulnerabilities.",
            package, (edit,) if edit else (),
            f"Update {package} to {fixed} and refresh the lockfile." if fixed
            else f"No fixed version of {package} exists yet. Watch for one or replace the package."
            if not any(h.fixed for h in hs)
            else f"No one version is certain to fix all of these, so no fix PR is offered. "
                 f"Check the fixed version of each: {_fixed_list(hs)}.",
            package,
            {"package": package, "installed": installed, "fixed": fixed, "lockfile": path,
             "vulns": vulns},
        ))  # fmt: skip
    return out


# ---------------------------------------------------------------- the scan of one repo


def sbom_packages(body: bytes) -> list[tuple[str, str, str, str]]:
    try:
        data = json.loads(body)
    except ValueError:
        return []
    out = []
    for c in data.get("components") or []:
        name, version = c.get("name"), c.get("version")
        if name and version:
            purl = c.get("purl") or ""
            out.append(
                (name, str(version), purl, purl.split(":", 1)[-1].split("/", 1)[0] if purl else "")
            )
    return out


async def merge_twins(
    session, repo_id: str, hits: list[Hit]
) -> tuple[list[Hit], list[tuple[Finding, str]]]:
    """Drop Trivy's row when Security's own check has a live finding for the same problem, and
    note Trivy's rule and severity on the own finding. Returns the hits to keep and the stored
    Trivy findings that are now counted together with an own one."""
    own = [f for f in await session.scalars(select(Finding).where(
        Finding.repo_id == repo_id, Finding.check_id.in_(set(TWINS.values())),
        Finding.status.in_(("open", "accepted"))))]  # fmt: skip
    seen: dict[str, dict] = {}
    kept: list[Hit] = []
    twin_of: dict[tuple[str, str], Finding] = {}
    for h in hits:
        mate = None
        if h.check == "code.config" and h.place.split(" #")[0] in TWINS:
            rule = h.place.split(" #")[0]
            mate = next((f for f in own if f.check_id == TWINS[rule] and f.path == h.path
                         and (rule not in SAME_LINE or f.line == h.line)), None)  # fmt: skip
            if mate is not None:
                seen[mate.id] = {"tool": "Trivy", "rule": rule, "severity": h.severity}
                twin_of[(h.path, h.place)] = mate
                continue
        kept.append(h)
    for f in own:
        also = seen.get(f.id)
        if (f.target or {}).get("also") != also:
            target = {k: v for k, v in (f.target or {}).items() if k != "also"}
            f.target = target | ({"also": also} if also else {})
    stored = []
    for (path, place), mate in twin_of.items():
        for f in await session.scalars(select(Finding).where(
            Finding.repo_id == repo_id, Finding.check_id == "code.config",
            Finding.path == path, Finding.place == place)):  # fmt: skip
            stored.append((f, f"Counted once, together with {mate.title}."))
    return kept, stored


async def scan_repo(state: Any, row: Repo, files: dict[str, str], paths, scan_id: str, *,
                    complete: bool = True) -> tuple[int, str | None]:  # fmt: skip
    """Check the dependencies, secrets and configuration of one repo; the number of new
    critical findings. Failure of Trivy is a gap and leaves the findings as they were."""
    from omnikrux.secops import scanner  # the scanner imports this module

    await _record_refs(state, row.id, files)
    reason = await database(state)
    gap = reason
    new_critical = 0
    if reason is None:
        folder = Path(state.data_dir) / "tmp" / uuid.uuid4().hex
        try:
            if files:
                _write(folder, files)
                raw, sbom = await state.tools.scan_fs(folder, state.trivy_cache)
            else:  # nothing for Trivy: it is not started, and the findings of gone files close
                raw, sbom = [], b""
        except ToolError as exc:
            log.warning("The code scanner failed for a repo: %s", exc.message)
            gap = "The code scanner stopped with an error."
        except OSError:
            gap = "The files could not be copied for scanning."
        else:
            gap = None
            hits = to_hits(raw, files)
            async with state.sessionmaker() as session:
                hits = anchor(hits, list(await session.scalars(select(Finding).where(
                    Finding.repo_id == row.id, Finding.check_id == "code.secret"))))  # fmt: skip
                hits, twins = await merge_twins(session, row.id, hits)
                new_critical = await scanner.keep(
                    state, session, scan_id, row.id, hits, files, frozenset(paths),
                    complete=complete, areas=frozenset({"code"}),
                )  # fmt: skip
                for f, note in twins:  # closed as gone, never as fixed
                    if f.status in ("fixed", "gone"):
                        f.status, f.note = "gone", note
                await _store_packages(session, row.id, sbom)
                await session.commit()
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    async with state.sessionmaker() as session:
        await session.execute(delete(Gap).where(Gap.repo_id == row.id, Gap.field == "code"))
        if gap:
            session.add(Gap(id=new_id("gap"), connection_id=row.connection_id, repo_id=row.id,
                            field="code", need=gap))  # fmt: skip
        await session.commit()
    return new_critical, gap


def _write(folder: Path, files: dict[str, str]) -> None:
    root = folder.resolve()
    for path, text in files.items():
        target = (root / path).resolve()
        if root not in target.parents:  # never outside the temporary folder
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="")


async def _store_packages(session, repo_id: str, sbom: bytes) -> None:
    await session.execute(delete(PackageRow).where(PackageRow.source_kind == "repo",
                                                   PackageRow.source_id == repo_id))  # fmt: skip
    await session.execute(delete(Sbom).where(Sbom.source_kind == "repo", Sbom.source_id == repo_id))
    for name, version, purl, kind in sbom_packages(sbom):
        session.add(PackageRow(id=new_id("pkg"), source_kind="repo", source_id=repo_id, name=name,
                               name_lower=name.lower(), version=version, purl=purl, kind=kind))  # fmt: skip
    session.add(Sbom(id=new_id("sbom"), source_kind="repo", source_id=repo_id, body=sbom,
                     created_at=datetime.now(UTC)))  # fmt: skip


async def _record_refs(state: Any, repo_id: str, files: dict[str, str]) -> None:
    async with state.sessionmaker() as session:
        await session.execute(delete(CodeRef).where(CodeRef.repo_id == repo_id))
        for path, text in sorted(files.items()):
            for r in refs_in(path, text):
                session.add(CodeRef(id=new_id("ref"), repo_id=repo_id, path=path, key=r["key"],
                                    tag=r["tag"], old=r["old"], start=r["start"],
                                    length=r["length"]))  # fmt: skip
        await session.commit()
