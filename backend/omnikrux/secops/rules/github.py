"""GitHub Actions workflow checks (regex over lines, YAML only for the structure)."""

from __future__ import annotations

import re

import yaml

from omnikrux.secops import yamlread

from .base import (
    Hit,
    RepoFacts,
    block_end,
    body_lines,
    find,
    hit,
    indent,
    register,
    repl,
    script_hits,
    untagged_image,
)

register(
    "github",
    [
        ("gha.unpinned-action", "medium", "Action not pinned to a commit"),
        (
            "gha.pull-request-target-checkout",
            "critical",
            "Untrusted pull request code is checked out with secrets",
        ),
        ("gha.permissions-not-narrowed", "medium", "Token permissions not narrowed"),
        ("gha.untrusted-input-in-run", "high", "Untrusted event text used inside a script"),
        ("gha.long-lived-cloud-keys", "medium", "Long-lived cloud keys kept in secrets"),
        ("gha.self-hosted-public", "high", "Self-hosted runner on a public repository"),
        ("gha.secret-echoed", "high", "Secret printed to the log"),
        ("gha.no-timeout", "low", "Job without a timeout"),
        ("gha.no-concurrency", "low", "Outdated runs are not cancelled"),
        ("gha.no-cache", "low", "Dependencies are not cached"),
        ("gha.no-path-filter", "low", "Workflow runs on every change"),
        ("gha.curl-pipe-shell", "high", "Downloaded script piped into a shell"),
        ("gha.image-latest", "medium", "Container image by latest"),
    ],
)

_SHA = re.compile(r"^[0-9a-f]{40}$")
_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?([^\s'\"#]+)")
_UNTRUSTED = re.compile(
    r"\$\{\{\s*github\.(?:event\.(?:issue\.(?:title|body)|pull_request\.(?:title|body|head\.(?:ref|label))"
    r"|comment\.body|review\.body|review_comment\.body|pages\S*page_name|head_commit\.message"
    r"|head_commit\.author\.(?:email|name)|commits\S*\.message)|head_ref)\s*\}\}"
)
_HEAD_REF = re.compile(
    r"^\s*ref:.*(?:github\.event\.pull_request\.head|github\.head_ref|github\.event\.workflow_run\.head"
    r"|refs/pull/)"
)
_CLOUD = re.compile(
    r"(?i)secrets\.(?:AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AZURE_CREDENTIALS|ARM_CLIENT_SECRET"
    r"|GCP_SA_KEY|GCP_CREDENTIALS|GOOGLE_CREDENTIALS)|credentials_json"
)
_CACHE = {
    "actions/setup-node": (
        "node",
        {"package-lock.json": "npm", "yarn.lock": "yarn", "pnpm-lock.yaml": "pnpm"},
    ),
    "actions/setup-python": (
        "python",
        {"requirements.txt": "pip", "poetry.lock": "poetry", "Pipfile.lock": "pipenv"},
    ),
}


def scan_file(path: str, text: str, facts: RepoFacts) -> list[Hit]:
    lines = text.split("\n")
    out: list[Hit] = []
    try:
        doc = yamlread.load(text)
    except (yaml.YAMLError, ValueError):  # ValueError: an impossible date such as 2024-02-30
        doc = None
    doc = doc if isinstance(doc, dict) else {}
    jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
    on = doc.get("on", doc.get(True))  # YAML 1.1 reads a bare `on` as True
    events = set(on) if isinstance(on, (dict, list)) else {on}
    jobs_at = find(lines, r"^jobs:")

    for i, line in enumerate(lines):
        m = _USES.match(line)
        if m and not m[1].startswith(("./", "docker://")):
            ref = m[1].partition("@")[2]
            if not _SHA.match(ref):
                out.append(
                    hit(
                        "gha.unpinned-action",
                        path,
                        i,
                        "A tag or branch can be moved by whoever controls the action, and your "
                        "workflow then runs their new code with your secrets.",
                        line,
                        steps="Replace the tag with the full commit SHA it points to and keep "
                        "the tag in a comment, for example `uses: owner/action@<40-char sha> # v4`.",
                    )
                )
        im = re.match(r"^\s*(?:-\s+)?image:\s*(\S+)", line)
        if im and untagged_image(im[1]):
            out.append(
                hit(
                    "gha.image-latest",
                    path,
                    i,
                    "`latest` changes without notice, so a build that passed yesterday can "
                    "break or pull something new today.",
                    line,
                    steps="Use a fixed version tag, better a digest: `image: name@sha256:...`.",
                )
            )
        if _HEAD_REF.match(line) and events & {"pull_request_target", "workflow_run"}:
            out.append(
                hit(
                    "gha.pull-request-target-checkout",
                    path,
                    i,
                    "This trigger runs with write access and secrets, but here it builds code "
                    "from the pull request, so any contributor can run commands as your project.",
                    line,
                    steps="Do not check out the pull request head in a workflow with this "
                    "trigger. Use the `pull_request` trigger for building and testing, and keep "
                    "`pull_request_target` for labeling or commenting only.",
                )
            )
        if re.match(r"^\s*permissions:\s*write-all\s*(#.*)?$", line):
            pad = " " * indent(line)
            out.append(
                hit(
                    "gha.permissions-not-narrowed",
                    path,
                    i,
                    "Every step gets write access to the whole repository, so one bad step or "
                    "action can change code, releases and settings.",
                    line,
                    [repl(path, text, i, f"{pad}permissions:\n{pad}  contents: read")],
                    "Set `permissions:` to the least each job needs, for example `contents: read`.",
                )
            )

    for i, content in body_lines(lines, "run|script"):
        if _UNTRUSTED.search(content):
            out.append(
                hit(
                    "gha.untrusted-input-in-run",
                    path,
                    i,
                    "Titles, bodies and branch names are written by outsiders and are pasted into "
                    "the script before it runs, so they can run commands in your job.",
                    content,
                    steps="Pass the value through an environment variable (`env: TITLE: ${{ ... "
                    '}}`) and use `"$TITLE"` in the script.',
                )
            )
    out += script_hits("gha", path, lines, "run", "a separate `run` step")

    if jobs_at is not None and jobs:
        top = "permissions" in doc
        if not top and any(isinstance(j, dict) and "permissions" not in j for j in jobs.values()):
            out.append(
                hit(
                    "gha.permissions-not-narrowed",
                    path,
                    jobs_at,
                    "Without `permissions:` the token gets the repository default, which is often "
                    "write access to everything.",
                    lines[jobs_at],
                    [repl(path, text, jobs_at, "permissions:\n  contents: read\n\njobs:")],
                    "Add `permissions: contents: read` at the top and widen it per job only.",
                )
            )
        if "concurrency" not in doc and "pull_request" in events:
            out.append(
                hit(
                    "gha.no-concurrency",
                    path,
                    jobs_at,
                    "Each push to a pull request starts a new run while the old one keeps "
                    "burning minutes on code that is already out of date.",
                    lines[jobs_at],
                    [
                        repl(
                            path,
                            text,
                            jobs_at,
                            "concurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n"
                            "  cancel-in-progress: true\n\njobs:",
                        )
                    ],
                    "Add a `concurrency:` group with `cancel-in-progress: true`.",
                )
            )
        for name, job in jobs.items():
            if not isinstance(job, dict) or "uses" in job or "timeout-minutes" in job:
                continue
            head = find(lines, rf"^(\s+)[\"']?{re.escape(str(name))}[\"']?:\s*(#.*)?$", jobs_at)
            run_on = None
            if head is not None:
                run_on = find(lines[: block_end(lines, head) + 1], r"^\s*runs-on:", head)
            edit = None
            if run_on is not None:
                edit = repl(
                    path,
                    text,
                    run_on,
                    f"{' ' * indent(lines[run_on])}timeout-minutes: 30\n"
                    f"{lines[run_on].rstrip(chr(13))}",
                )
            out.append(
                hit(
                    "gha.no-timeout",
                    path,
                    head,
                    "A stuck job keeps running for up to six hours and uses minutes.",
                    lines[head] if head is not None else str(name),
                    [edit],
                    f"Add `timeout-minutes: 30` to job `{name}`.",
                )
            )

    on_at = find(lines, r"^[\"']?on[\"']?:")
    if on_at is not None:
        for ev in ("push", "pull_request"):
            spec = on.get(ev) if isinstance(on, dict) else None
            listed = ev in on if isinstance(on, (dict, list)) else on == ev
            if listed and not (isinstance(spec, dict) and {"paths", "paths-ignore"} & set(spec)):
                out.append(
                    hit(
                        "gha.no-path-filter",
                        path,
                        on_at,
                        "Every change, even to docs, starts every job. Filters save minutes and "
                        "wait time.",
                        lines[on_at],
                        steps="Add `paths:` (or `paths-ignore:`) under the trigger so the "
                        "workflow runs only when the files it needs change.",
                    )
                )
                break

    if "actions/cache@" not in text:
        out += _cache_hits(path, text, lines, facts)

    cloud = next(
        (i for i, ln in enumerate(lines) if _CLOUD.search(ln) and not ln.lstrip().startswith("#")),
        None,
    )
    if cloud is not None:
        out.append(
            hit(
                "gha.long-lived-cloud-keys",
                path,
                cloud,
                "A stored cloud key works from anywhere until someone rotates it, and a leak "
                "gives full access. Short-lived tokens from OIDC expire on their own.",
                lines[cloud],
                steps="Set up OpenID Connect with your cloud (`permissions: id-token: write` and "
                "the provider's login action), then delete the stored key.",
            )
        )
    selfhosted = next(
        (
            i
            for i, ln in enumerate(lines)
            if "self-hosted" in ln and not ln.lstrip().startswith("#")
        ),
        None,
    )
    if facts.public and selfhosted is not None:
        out.append(
            hit(
                "gha.self-hosted-public",
                path,
                selfhosted,
                "Anyone can open a pull request on a public repository, and that code would run "
                "on your own machine inside your network.",
                lines[selfhosted],
                steps="Use GitHub-hosted runners for public repositories, or restrict the runner "
                "group to private repositories in the organization settings.",
            )
        )
    return out


def _cache_hits(path: str, text: str, lines: list[str], facts: RepoFacts) -> list[Hit]:
    out: list[Hit] = []
    for i, line in enumerate(lines):
        m = _USES.match(line)
        action = m[1].partition("@")[0] if m else ""
        if action not in _CACHE:
            continue
        pm = next((v for k, v in _CACHE[action][1].items() if k in facts.paths), None)
        col = line.index("uses:")
        start = i
        while col >= 2 and start > 0 and not re.match(rf"^ {{{col - 2}}}- ", lines[start]):
            start -= 1
        end = i
        for j in range(i + 1, len(lines)):
            if lines[j].strip() and indent(lines[j]) < col:
                break
            end = j
        span = lines[start : end + 1]
        if pm is None or any(re.match(r"^\s*cache:", s) for s in span):
            continue
        pad = " " * col
        w = next(
            (k for k in range(start, end + 1) if re.match(rf"^{pad}with:\s*$", lines[k])), None
        )
        if w is not None:
            inner = (
                indent(lines[w + 1])
                if w + 1 < len(lines) and indent(lines[w + 1]) > col
                else col + 2
            )
            edit = repl(path, text, w, f"{lines[w].rstrip(chr(13))}\n{' ' * inner}cache: {pm}")
        elif any(re.match(r"^\s*(?:-\s+)?with:", s) for s in span):
            edit = None
        else:
            edit = repl(path, text, i, f"{line.rstrip(chr(13))}\n{pad}with:\n{pad}  cache: {pm}")
        out.append(
            hit(
                "gha.no-cache",
                path,
                i,
                "Every run downloads all dependencies again, which is slow and uses minutes.",
                line,
                [edit],
                f"Add `cache: {pm}` under `with:` of this step.",
            )
        )
    return out
