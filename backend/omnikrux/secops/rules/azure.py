"""Azure Pipelines checks."""

from __future__ import annotations

import re

import yaml

from omnikrux.secops import yamlread

from .base import Hit, RepoFacts, body_lines, find, hit, register, repl, script_hits, untagged_image

register(
    "azure",
    [
        ("azure.unpinned-template", "high", "Template repository not pinned to a tag"),
        ("azure.untrusted-variable-in-script", "high", "Untrusted variable used inside a script"),
        ("azure.long-lived-cloud-keys", "medium", "Long-lived cloud keys in variables"),
        ("azure.secret-echoed", "high", "Secret printed to the log"),
        ("azure.curl-pipe-shell", "high", "Downloaded script piped into a shell"),
        ("azure.image-latest", "medium", "Container image by latest"),
        ("azure.no-timeout", "low", "Job without a timeout"),
        ("azure.no-cache", "low", "Dependencies are not cached"),
        ("azure.no-trigger-filter", "low", "Pipeline runs on every change"),
    ],
)

_SCRIPT_KEYS = "script|bash|powershell|pwsh|inlineScript"
_UNTRUSTED = re.compile(
    r"\$\((?:Build\.SourceBranch(?:Name)?|Build\.SourceVersionMessage|System\.PullRequest\."
    r"(?:SourceBranch|Title)|Build\.RequestedFor(?:Email)?)\)",
    re.IGNORECASE,
)
_INSTALL = re.compile(
    r"\b(?:npm (?:ci|install)|yarn install|pnpm install|pip3? install|mvn |gradle)\b"
)
_CLOUD = re.compile(
    r"\b(?:AWS_SECRET_ACCESS_KEY|AWS_ACCESS_KEY_ID|ARM_CLIENT_SECRET|GOOGLE_APPLICATION_CREDENTIALS)\b"
)


def scan_file(path: str, text: str, facts: RepoFacts) -> list[Hit]:
    lines = text.split("\n")
    out: list[Hit] = []
    try:
        doc = yamlread.load(text)
    except (yaml.YAMLError, ValueError):  # ValueError: an impossible date such as 2024-02-30
        doc = None
    doc = doc if isinstance(doc, dict) else {}

    repos = (
        (doc.get("resources") or {}).get("repositories")
        if isinstance(doc.get("resources"), dict)
        else None
    )
    for r in repos if isinstance(repos, list) else []:
        if (
            isinstance(r, dict)
            and r.get("type") != "self"
            and not str(r.get("ref", "")).startswith("refs/tags/")
        ):
            i = find(lines, rf"repository:\s*[\"']?{re.escape(str(r.get('repository')))}\b")
            out.append(
                hit(
                    "azure.unpinned-template",
                    path,
                    i,
                    "A branch (or no ref, which means the default branch) can change under you, "
                    "so templates from that repository can run new code in your pipeline.",
                    lines[i] if i is not None else str(r.get("repository")),
                    steps="Set `ref: refs/tags/<tag>` on the repository resource and protect that "
                    "tag in the repository that owns the templates.",
                )
            )

    out += script_hits("azure", path, lines, _SCRIPT_KEYS, "a script step of its own")
    for i, content in body_lines(lines, _SCRIPT_KEYS):
        if _UNTRUSTED.search(content):
            out.append(
                hit(
                    "azure.untrusted-variable-in-script",
                    path,
                    i,
                    "Branch names, pull request titles and commit messages are written by "
                    "outsiders and are pasted into the script before it runs, so they can run "
                    "commands in your job.",
                    content,
                    steps="Pass the value through `env:` of the step and use the environment "
                    "variable inside the script, quoted.",
                )
            )
        if _INSTALL.search(content) and "Cache@2" not in text:
            out.append(
                hit(
                    "azure.no-cache",
                    path,
                    i,
                    "Every run downloads all dependencies again, which is slow and uses minutes.",
                    content,
                    steps="Add a `Cache@2` task keyed on the lock file before this step.",
                )
            )
            break

    for i, line in enumerate(lines):
        m = re.match(r"^\s*(?:container|image):\s*['\"]?([^\s'\"#]+)", line)
        if m and untagged_image(m[1]):
            out.append(
                hit(
                    "azure.image-latest",
                    path,
                    i,
                    "`latest` changes without notice, so a pipeline that passed yesterday can "
                    "break or pull something new today.",
                    line,
                    steps="Use a fixed version tag, better a digest: `name@sha256:...`.",
                )
            )
        j = re.match(r"^(\s*)- (job|deployment):\s*(\S+)", line)
        if j and not _has_timeout(lines, i, len(j[1])):
            pad = " " * (len(j[1]) + 2)
            out.append(
                hit(
                    "azure.no-timeout",
                    path,
                    i,
                    "A stuck job runs for an hour by default (much longer on your own agents) "
                    "and holds the agent.",
                    line,
                    [repl(path, text, i, f"{line.rstrip(chr(13))}\n{pad}timeoutInMinutes: 30")],
                    f"Add `timeoutInMinutes: 30` to job `{j[3]}`.",
                )
            )

    cloud = next(
        (i for i, ln in enumerate(lines) if _CLOUD.search(ln) and not ln.lstrip().startswith("#")),
        None,
    )
    if cloud is not None:
        out.append(
            hit(
                "azure.long-lived-cloud-keys",
                path,
                cloud,
                "A stored cloud key works from anywhere until someone rotates it. A service "
                "connection with workload identity federation uses short-lived tokens.",
                lines[cloud],
                steps="Use a service connection with workload identity federation and remove "
                "the stored key.",
            )
        )

    name = path.rsplit("/", 1)[-1]
    if name.startswith("azure-pipelines") and doc and ({"steps", "jobs", "stages"} & set(doc)):
        trig = doc.get("trigger")
        if trig != "none" and not (isinstance(trig, dict) and "paths" in trig):
            i = find(lines, r"^trigger:")
            out.append(
                hit(
                    "azure.no-trigger-filter",
                    path,
                    i,
                    "Every change, even to docs, starts the pipeline. Path filters save minutes "
                    "and wait time.",
                    lines[i] if i is not None else "(no trigger: every push runs this)",
                    steps="Set `trigger:` with `branches:` and `paths:` for the files this "
                    "pipeline depends on.",
                )
            )
    return out


def _has_timeout(lines: list[str], head: int, col: int) -> bool:
    for j in range(head + 1, len(lines)):
        ln = lines[j]
        if ln.strip() and (len(ln) - len(ln.lstrip())) <= col:
            return False
        if re.match(r"^\s*timeoutInMinutes:", ln):
            return True
    return False
