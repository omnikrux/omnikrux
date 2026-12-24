"""GitLab CI checks."""

from __future__ import annotations

import re

import yaml

from omnikrux.secops import yamlread

from .base import Hit, RepoFacts, find, hit, indent, register, repl, script_hits, untagged_image

register(
    "gitlab",
    [
        ("gitlab.unpinned-include", "high", "Include not pinned to a commit"),
        ("gitlab.job-token-scope", "medium", "Job token used, check what it may reach"),
        ("gitlab.deploy-job-unprotected", "medium", "Deploy job can run on any branch"),
        ("gitlab.long-lived-cloud-keys", "medium", "Long-lived cloud keys in variables"),
        ("gitlab.secret-echoed", "high", "Secret printed to the log"),
        ("gitlab.curl-pipe-shell", "high", "Downloaded script piped into a shell"),
        ("gitlab.image-latest", "medium", "Image by latest"),
        ("gitlab.no-timeout", "low", "Jobs without a timeout"),
        ("gitlab.no-interruptible", "low", "Outdated pipelines are not cancelled"),
        ("gitlab.no-cache", "low", "Dependencies are not cached"),
        ("gitlab.no-path-filter", "low", "Jobs run on every change"),
    ],
)

_SHA = re.compile(r"^[0-9a-f]{40}$")
_RESERVED = {
    "stages",
    "variables",
    "default",
    "include",
    "workflow",
    "image",
    "services",
    "cache",
    "before_script",
    "after_script",
    "pages",
}
_INSTALL = re.compile(
    r"\b(?:npm (?:ci|install)|yarn install|pnpm install|pip3? install|bundle install"
    r"|mvn |gradle|composer install)\b"
)
_CLOUD = re.compile(
    r"\b(?:AWS_SECRET_ACCESS_KEY|AWS_ACCESS_KEY_ID|GOOGLE_APPLICATION_CREDENTIALS"
    r"|AZURE_CLIENT_SECRET|ARM_CLIENT_SECRET)\b"
)
_GUARD = {"rules", "only", "except", "trigger"}


def _includes(doc: dict) -> list[tuple[str, str]]:
    """(kind, text to find in the file) for every include that is not pinned."""
    inc = doc.get("include")
    items = inc if isinstance(inc, list) else [inc] if inc else []
    out = []
    for it in items:
        if isinstance(it, str) and it.startswith("http"):
            out.append(("remote", it))
        elif isinstance(it, dict):
            if "remote" in it:
                out.append(("remote", str(it["remote"])))
            elif "project" in it and not _SHA.match(str(it.get("ref", ""))):
                out.append(("project", str(it["project"])))
            elif "component" in it and not _SHA.match(str(it["component"]).partition("@")[2]):
                out.append(("component", str(it["component"])))
    return out


class _Loader(yamlread.Loader):
    """Safe loader that also reads GitLab's own tags such as `!reference`."""


_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def scan_file(path: str, text: str, facts: RepoFacts) -> list[Hit]:
    lines = text.split("\n")
    out: list[Hit] = []
    doc: dict = {}
    try:
        for part in yaml.load_all(text, Loader=_Loader):  # `spec:` header, then the pipeline
            if isinstance(part, dict):
                doc.update(part)
    except (yaml.YAMLError, ValueError):  # ValueError: an impossible date such as 2024-02-30
        pass
    jobs = {
        k: v
        for k, v in doc.items()
        if isinstance(v, dict)
        and isinstance(k, str)
        and k not in _RESERVED
        and not k.startswith(".")
        and ({"script", "trigger", "extends"} & set(v))
    }

    for kind, value in _includes(doc):
        i = find(lines, re.escape(value))
        out.append(
            hit(
                "gitlab.unpinned-include",
                path,
                i,
                "Whoever controls that file can change what your pipeline runs, with your "
                "variables and job token, without any change in your repository.",
                lines[i] if i is not None else value,
                steps="Copy the file into your repository, or point to a project include with "
                "`ref:` set to a full commit SHA."
                if kind == "remote"
                else "Set `ref:` (or the `@` part of the component) to a full commit SHA.",
            )
        )

    out += script_hits(
        "gitlab", path, lines, "script|before_script|after_script", "a job of its own"
    )

    for i, line in enumerate(lines):
        m = re.match(r"^\s*(?:-\s+)?image:\s*(\S+)", line)
        if not m and i and re.match(r"^\s*image:\s*$", lines[i - 1]):
            m = re.match(r"^\s+name:\s*(\S+)", line)
        if m and untagged_image(m[1]):
            out.append(
                hit(
                    "gitlab.image-latest",
                    path,
                    i,
                    "`latest` changes without notice, so a pipeline that passed yesterday can "
                    "break or pull something new today.",
                    line,
                    steps="Use a fixed version tag, better a digest: `image: name@sha256:...`.",
                )
            )

    token = find(lines, r"CI_JOB_TOKEN")
    if token is not None:
        out.append(
            hit(
                "gitlab.job-token-scope",
                path,
                token,
                "The job token can reach every project that lists this one in its allow-list, "
                "so a bad job here can read or change those projects.",
                lines[token],
                steps="In Settings > CI/CD > Job token permissions, limit access to an "
                "allow-list of the projects that really need it, and use a project or deploy "
                "token with the least rights where you can.",
            )
        )
    cloud = next(
        (i for i, ln in enumerate(lines) if _CLOUD.search(ln) and not ln.lstrip().startswith("#")),
        None,
    )
    if cloud is not None:
        out.append(
            hit(
                "gitlab.long-lived-cloud-keys",
                path,
                cloud,
                "A stored cloud key works from anywhere until someone rotates it. Short-lived "
                "tokens from OpenID Connect expire on their own.",
                lines[cloud],
                steps="Use `id_tokens:` with your cloud's OpenID Connect trust and remove the "
                "stored key from the variables.",
            )
        )

    for name, job in jobs.items():
        deploy = re.search(r"(?i)deploy|release|publish", name) or "environment" in job
        if deploy and not (_GUARD & set(job)) and job.get("when") != "manual":
            head = find(lines, rf"^[\"']?{re.escape(name)}[\"']?:\s*(#.*)?$")
            edit = None
            if head is not None:
                pad = " " * (
                    indent(lines[head + 1])
                    if head + 1 < len(lines) and lines[head + 1].strip()
                    else 2
                )
                edit = repl(
                    path,
                    text,
                    head,
                    f"{lines[head].rstrip(chr(13))}\n{pad}rules:\n{pad}  - if: '$CI_COMMIT_REF_PROTECTED == \"true\"'",
                )
            out.append(
                hit(
                    "gitlab.deploy-job-unprotected",
                    path,
                    head,
                    "Protected variables are only given to protected branches and tags, and a "
                    "deploy job that can run anywhere either leaks them or fails. Limit it to "
                    "protected refs.",
                    lines[head] if head is not None else name,
                    [edit],
                    f"Add `rules:` to job `{name}` so it runs only on protected branches or tags.",
                )
            )

    if jobs:
        first = next((i for i, ln in enumerate(lines) if ln.strip() and not ln.startswith("#")), 0)
        if lines[first].startswith("spec:"):  # the jobs start after the header document
            first = next((i + 1 for i, ln in enumerate(lines) if ln.rstrip() == "---" and i > first
                          and i + 1 < len(lines)), first)  # fmt: skip
        default = doc.get("default") if isinstance(doc.get("default"), dict) else {}
        for cid, key, line_new, why, steps in (
            (
                "gitlab.no-timeout",
                "timeout",
                "timeout: 30 minutes",
                "A stuck job keeps running for an hour by default and uses minutes.",
                "Add `timeout: 30 minutes` under `default:` or per job.",
            ),
            (
                "gitlab.no-interruptible",
                "interruptible",
                "interruptible: true",
                (
                    "Each push starts a new pipeline while the old one keeps running on code that is "
                    "already out of date."
                ),
                (
                    "Add `interruptible: true` under `default:` or per job, and enable auto-cancel "
                    "for redundant pipelines in the project settings."
                ),
            ),
        ):
            if key in default or all(key in j for j in jobs.values()):
                continue
            edit = None
            if "default" not in doc:
                edit = repl(
                    path, text, first, f"default:\n  {line_new}\n\n{lines[first].rstrip(chr(13))}"
                )
            out.append(hit(cid, path, first, why, lines[first], [edit], steps))
        if (
            not any("cache" in j for j in jobs.values())
            and "cache" not in doc
            and "cache" not in default
        ):
            inst = next((i for i, ln in enumerate(lines) if _INSTALL.search(ln)), None)
            if inst is not None:
                out.append(
                    hit(
                        "gitlab.no-cache",
                        path,
                        inst,
                        "Every job downloads all dependencies again, which is slow and uses minutes.",
                        lines[inst],
                        steps="Add a `cache:` with a key based on the lock file and the "
                        "dependency folder.",
                    )
                )
        if not re.search(r"\bchanges:", text):
            out.append(
                hit(
                    "gitlab.no-path-filter",
                    path,
                    first,
                    "Every change, even to docs, starts every job. Filters save minutes and wait time.",
                    lines[first],
                    steps="Add `rules: - changes:` with the paths a job depends on.",
                )
            )
    return out
