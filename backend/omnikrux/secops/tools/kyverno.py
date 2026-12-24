"""Kyverno CLI dry run: which resources would break a policy. Offline only: no cluster, no registry.
The caller writes the policies and the resources to two folders it owns and deletes them afterwards."""

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from omnikrux.secops import yamlread
from omnikrux.secops.tools import ToolError, child_env, run, scrub

KYVERNO = "kyverno"
_DIR = Path(__file__).resolve().parent.parent / "kyverno"
POLICIES = _DIR / "validating"  # ValidatingPolicy, Kyverno 1.17 or later
LEGACY_POLICIES = _DIR / "cluster"  # ClusterPolicy, Kyverno up to 1.19; same names as POLICIES


@dataclass(frozen=True)
class PolicyResult:
    policy: str
    rule: str
    resource_kind: str
    namespace: str
    name: str
    source: str  # "KyvernoValidatingPolicy" or "kyverno" (ClusterPolicy and Policy)
    result: str  # pass, fail, warn, error (the policy could not be evaluated) or skip
    message: str
    file: str | None  # relative to the resources folder
    line: int | None  # first line of the document in that file


Origins = dict[tuple[str, str, str], tuple[str, int]]


MAX_FILES = 2000
MAX_BYTES = 1_000_000


def _files(folder: Path) -> list[Path]:
    """Plain YAML files that really live inside `folder` and parse. A symlink, a huge file or a
    template with {{ }} would otherwise leak a path outside, or make the whole run fail."""
    root = folder.resolve()
    out = []
    for f in sorted([*folder.rglob("*.yaml"), *folder.rglob("*.yml")]):
        if f.is_symlink() or not f.is_file() or not f.resolve().is_relative_to(root):
            continue
        try:
            if f.stat().st_size > MAX_BYTES:
                continue
            list(yaml.load_all(f.read_text(encoding="utf-8"), Loader=yamlread.Loader))
        except (OSError, ValueError, yaml.YAMLError):
            continue
        out.append(f)
    return out


def origins(resources: Path) -> Origins:
    """(kind, namespace, name) to (file, first line) for every document under `resources`.
    shortcut: the first document wins when two share a kind, namespace and name; the caller
    runs one place per folder so that does not happen, split the folders if it ever does."""
    found: Origins = {}
    for f in _files(resources):
        try:
            nodes = list(yaml.compose_all(f.read_text(encoding="utf-8")))
        except (OSError, yaml.YAMLError):
            continue
        for node in nodes:
            if node is None:
                continue
            try:
                doc = yaml.safe_load(yaml.serialize(node))
            except yaml.YAMLError:
                continue
            meta = doc.get("metadata") if isinstance(doc, dict) else None
            if isinstance(meta, dict) and doc.get("kind") and meta.get("name"):
                key = (str(doc["kind"]), str(meta.get("namespace") or ""), str(meta["name"]))
                found.setdefault(
                    key, (f.relative_to(resources).as_posix(), node.start_mark.line + 1)
                )
    return found


def parse_report(data: dict, where: Origins) -> list[PolicyResult]:
    """One PolicyResult per policy and resource, from the CLI's JSON report."""
    out: list[PolicyResult] = []
    for r in data.get("results") or []:
        for res in r.get("resources") or []:
            key = (res.get("kind", ""), res.get("namespace") or "", res.get("name", ""))
            # A resource written with no namespace is reported in "default"; look it up both ways.
            file, line = where.get(key) or where.get((key[0], "", key[2])) or (None, None)
            out.append(
                PolicyResult(
                    r.get("policy", ""),
                    r.get("rule", ""),
                    key[0],
                    key[1],
                    key[2],
                    r.get("source", ""),
                    r.get("result", ""),
                    scrub(r.get("message") or ""),
                    file,
                    line,
                )
            )
    return out


async def dry_run(policies: Path, resources: Path) -> list[PolicyResult]:
    # One --resource per file: given a folder, the CLI reads only its top level and says nothing.
    files = _files(resources)
    if not files:
        return []
    if len(files) > MAX_FILES:
        raise ToolError("failed", f"Kyverno checks at most {MAX_FILES} files, found {len(files)}")
    argv = [
        KYVERNO,
        "apply",
        str(policies.resolve()),
        *(a for f in files for a in ("--resource", str(f.resolve()))),
        "--policy-report",
        "--output-format",
        "json",
        "--remove-color",
    ]
    code, out, err = await run(argv, child_env(), 300)
    # Exit 1 is the normal answer when something fails a policy; the report is then still on stdout.
    if not out.strip():
        if code:
            raise ToolError("failed", f"The Kyverno check failed: {err}")
        return []  # nothing matched any policy
    try:
        # ClusterPolicy files make the CLI print deprecation warnings before the report.
        data = json.loads(out[out.index("{") :])
    except ValueError:
        raise ToolError("bad_output", f"Kyverno gave no readable result: {err}") from None
    if not isinstance(data, dict):
        raise ToolError("bad_output", "Kyverno gave no readable result")
    return parse_report(data, origins(resources))
