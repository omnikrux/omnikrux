"""Dockerfile checks."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .base import CURL_PIPE, Edit, Hit, RepoFacts, hit, register, repl

register(
    "docker",
    [
        ("docker.runs-as-root", "high", "Container runs as root"),
        ("docker.base-image-latest", "medium", "Base image by latest or without a tag"),
        ("docker.base-image-no-digest", "low", "Base image by tag, not by digest"),
        ("docker.secret-in-env", "high", "Secret kept in ENV or ARG"),
        ("docker.add-url", "medium", "ADD from a URL"),
        ("docker.curl-pipe-shell", "high", "Downloaded script piped into a shell"),
        ("docker.unpinned-packages", "low", "Packages installed without versions"),
        ("docker.no-healthcheck", "low", "No HEALTHCHECK"),
        ("docker.copy-all-no-dockerignore", "medium", "COPY . without a .dockerignore"),
        ("docker.no-multistage", "low", "Build tools ship in the final image"),
        ("docker.apt-lists-not-cleaned", "low", "apt lists left in the image"),
        ("docker.sudo", "medium", "sudo used in the build"),
        ("docker.ssh-exposed", "medium", "SSH port exposed"),
    ],
)

_DOCKERIGNORE = ".git\nnode_modules\n.env\n*.log\n.vscode\n.idea\n__pycache__\n*.pyc\ndist\n"
_SECRET = re.compile(
    r"(?i)pass(?:word|wd)?|secret|token|api_?key|private_?key|access_?key|credential"
)
_BUILD = re.compile(
    r"\b(?:build-essential|gcc|g\+\+|make|cmake|npm (?:run )?build|yarn build|go build|"
    r"cargo build|mvn|gradle|pip wheel|python -m build)\b"
)
_SUDO = re.compile(
    r"(^\s*(?:RUN\s+(?:--\S+\s+)*)?|&&\s*|\|\|\s*|;\s*|\|\s*|\(\s*)sudo\s+(?:-\S+\s+)*"
)
_USER = "USER 10001:10001"


@dataclass
class Ins:
    op: str
    args: str
    first: int
    last: int


def parse(lines: list[str]) -> list[Ins]:
    out: list[Ins] = []
    i = 0
    while i < len(lines):
        raw = lines[i].rstrip("\r")
        if not raw.strip() or raw.lstrip().startswith("#"):
            i += 1
            continue
        first, parts = i, []
        while True:
            cur = lines[i].rstrip("\r")
            if cur.lstrip().startswith("#"):
                pass
            elif cur.rstrip().endswith("\\"):
                parts.append(cur.rstrip()[:-1])
            else:
                parts.append(cur)
                break
            i += 1
            if i >= len(lines):
                break
        joined = " ".join(p.strip() for p in parts)
        op, _, args = joined.partition(" ")
        out.append(Ins(op.upper(), args.strip(), first, min(i, len(lines) - 1)))
        i += 1
    return out


def _from(args: str) -> tuple[str, str]:
    toks = [t for t in args.split() if not t.startswith("--")]
    name = toks[2] if len(toks) >= 3 and toks[1].lower() == "as" else ""
    return (toks[0] if toks else ""), name


def scan_file(path: str, text: str, facts: RepoFacts) -> list[Hit]:
    lines = text.split("\n")
    ins = parse(lines)
    out: list[Hit] = []
    stages: list[list[Ins]] = []
    stage_of: dict[str, int] = {}
    for n in ins:
        if n.op == "FROM":
            stages.append([n])
            stage_of[_from(n.args)[1].lower()] = len(stages) - 1
        elif stages:
            stages[-1].append(n)
    if not stages:
        return out

    def ev(n: Ins) -> str:
        return " ".join(s.strip() for s in lines[n.first : n.last + 1])

    copy_all = False
    for n in ins:
        if n.op == "FROM":
            image, _ = _from(n.args)
            if image.lower() == "scratch" or image.lower() in stage_of or "$" in image:
                continue
            if "@sha256:" in image:
                continue
            tag = image.rsplit("/", 1)[-1].partition(":")[2]
            cid = (
                "docker.base-image-latest"
                if tag in ("", "latest")
                else "docker.base-image-no-digest"
            )
            out.append(
                hit(
                    cid,
                    path,
                    n.first,
                    "`latest` or no tag changes without notice, so the same Dockerfile builds a different image tomorrow."
                    if cid.endswith("latest")
                    else "A tag can be moved to a different image later. A digest always means the same bytes.",
                    ev(n),
                    steps="Pin the image by digest: `FROM name:1.2.3@sha256:...` "
                    "(`docker buildx imagetools inspect name:1.2.3` shows it).",
                )
            )
        elif n.op in ("ENV", "ARG"):
            out += _secret_env(path, n)
        elif n.op == "ADD" and re.match(r"(?:--\S+\s+)*(?:https?|ftp)://", n.args):
            out.append(
                hit(
                    "docker.add-url",
                    path,
                    n.first,
                    "The download is not checked and a later build may get a different file.",
                    ev(n),
                    steps="Download with `RUN curl -fsSLO <url>`, check the SHA-256 "
                    '(`echo "<sum>  file" | sha256sum -c -`), then use the file.',
                )
            )
        elif n.op == "RUN":
            out += _run(path, text, lines, n, ev(n))
        elif n.op == "EXPOSE" and re.search(r"(?<![\d])22(?:/tcp)?(?![\d])", n.args):
            kept = [t for t in n.args.split() if not re.fullmatch(r"22(?:/tcp)?", t)]
            out.append(
                hit(
                    "docker.ssh-exposed",
                    path,
                    n.first,
                    "A container should not run an SSH server: it cannot be patched or audited "
                    "like the rest. Use `docker exec` or `kubectl exec` for access.",
                    ev(n),
                    [repl(path, text, n.first, f"EXPOSE {' '.join(kept)}" if kept else "")]
                    if n.first == n.last
                    else [],
                    steps="Remove 22 from EXPOSE and the SSH server from the image.",
                )
            )
        elif (
            n.op in ("COPY", "ADD")
            and not copy_all
            and _dir(path) + ".dockerignore" not in facts.paths
        ):
            srcs = [t for t in n.args.split() if not t.startswith("--")][:-1]
            if any(s in (".", "./", "*") for s in srcs) and "--from=" not in n.args:
                copy_all = True  # one finding per Dockerfile
                out.append(
                    hit(
                        "docker.copy-all-no-dockerignore",
                        path,
                        n.first,
                        "Without a `.dockerignore`, `.git`, local `.env` files and caches are copied "
                        "into the image, secrets and history included.",
                        ev(n),
                        [Edit(_dir(path) + ".dockerignore", "", _DOCKERIGNORE)],
                    )
                )

    final = stages[-1]
    out += _root(path, text, lines, stages, stage_of, ev)
    if not any(n.op == "HEALTHCHECK" for n in ins):
        out.append(
            hit(
                "docker.no-healthcheck",
                path,
                final[0].first,
                "Without a health check the platform only knows the process is alive, not that it works.",
                ev(final[0]),
                steps="Add `HEALTHCHECK CMD <a command that exits 0 when the app is fine>`.",
            )
        )
    if len(stages) == 1 and any(n.op == "RUN" and _BUILD.search(n.args) for n in final):
        n = next(n for n in final if n.op == "RUN" and _BUILD.search(n.args))
        out.append(
            hit(
                "docker.no-multistage",
                path,
                n.first,
                "Compilers and build tools stay in the image: it is bigger and gives an attacker more to use.",
                ev(n),
                steps="Build in a first stage (`FROM ... AS build`) and copy only the result into "
                "a small final stage with `COPY --from=build`.",
            )
        )
    return out


def _dir(path: str) -> str:
    return path.rsplit("/", 1)[0] + "/" if "/" in path else ""


def _secret_env(path: str, n: Ins) -> list[Hit]:
    pairs = (
        re.findall(r"([\w.-]+)=(\"[^\"]*\"|\S*)", n.args)
        or [(n.args.split()[0], n.args.partition(" ")[2])]
        if n.args
        else []
    )
    out = []
    for name, value in pairs:
        if not _SECRET.search(name) or re.search(r"_(?:FILE|PATH)$", name, re.IGNORECASE):
            continue
        if n.op == "ENV" and (not value.strip("\"'") or value.lstrip("\"'").startswith("$")):
            continue
        out.append(
            hit(
                "docker.secret-in-env",
                path,
                n.first,
                "The value stays in the image layers and in `docker history` for everyone who can pull it.",
                f"{n.op} {name}=***",
                steps="Use a build secret (`RUN --mount=type=secret,id=name ...`) for build "
                "time, and give the value to the container at run time from your platform's "
                "secret store.",
            )
        )
    return out


def _run(path: str, text: str, lines: list[str], n: Ins, evidence: str) -> list[Hit]:
    out: list[Hit] = []
    cmd = n.args
    if CURL_PIPE.search(cmd):
        out.append(
            hit(
                "docker.curl-pipe-shell",
                path,
                n.first,
                "Running a downloaded script straight in a shell runs whatever the server sends that day.",
                evidence,
                steps="Download the file, check its checksum, then run it. Better: use a pinned release.",
            )
        )
    pkg = _unpinned(cmd)
    if pkg:
        out.append(
            hit(
                "docker.unpinned-packages",
                path,
                n.first,
                "Each build can pull different package versions, so a rebuild can change or break the image.",
                evidence,
                steps=f"Pin the versions, for example `{pkg}=<version>`.",
            )
        )
    if (
        re.search(r"apt-get\s+(?:-\S+\s+)*(?:install|update)", cmd)
        and "/var/lib/apt/lists" not in cmd
        and not cmd.startswith("[")
    ):
        last = lines[n.last].rstrip("\r")
        out.append(
            hit(
                "docker.apt-lists-not-cleaned",
                path,
                n.last,
                "The package lists stay in the layer and make the image bigger for nothing.",
                evidence,
                [repl(path, text, n.last, f"{last} \\\n    && rm -rf /var/lib/apt/lists/*")],
                "End the same RUN with `&& rm -rf /var/lib/apt/lists/*`.",
            )
        )
    for k in range(n.first, n.last + 1):
        line = lines[k].rstrip("\r")
        if _SUDO.search(line):
            out.append(
                hit(
                    "docker.sudo",
                    path,
                    k,
                    "Builds already run as root, so `sudo` adds nothing, and it will not work once you switch to a non-root user.",
                    line,
                    [repl(path, text, k, _SUDO.sub(r"\1", line, count=1))],
                    "Remove `sudo`.",
                )
            )
    return out


def _unpinned(cmd: str) -> str:
    for rx, pin in (
        (r"apt(?:-get)?\s+(?:-\S+\s+)*install\s+([^&;|]*)", "="),
        (r"apk\s+(?:-\S+\s+)*add\s+([^&;|]*)", "="),
        (r"pip3?\s+install\s+([^&;|]*)", "=="),
    ):
        m = re.search(rx, cmd)
        if not m:
            continue
        skip = False
        for t in m[1].split():
            if skip:
                skip = False
            elif t in ("-r", "-c", "-e", "--requirement", "--constraint", "--virtual", "-t"):
                skip = True
            elif t.startswith(("-", "$", ".", "/")) or t.endswith((".deb", ".txt", ".whl")):
                continue
            elif pin not in t and "~" not in t and "@" not in t:
                return t
    return ""


def _root(path, text, lines, stages, stage_of, ev) -> list[Hit]:
    chain, idx = [], len(stages) - 1
    while idx is not None:  # a stage built FROM an earlier one inherits its USER
        chain = stages[idx][1:] + chain
        base = _from(stages[idx][0].args)[0].lower()
        idx = stage_of.get(base) if stage_of.get(base, idx) < idx else None
    users = [n for n in chain if n.op == "USER"]
    user = users[-1].args.split()[0].lower() if users else ""
    base = _from(stages[-1][0].args)[0].lower()
    if (
        user and user not in ("root", "0") and not user.startswith(("root:", "0:"))
    ) or "nonroot" in base:
        return []
    final = stages[-1]
    entry = [n for n in final if n.op in ("CMD", "ENTRYPOINT")]
    if entry:
        at = entry[-1].first
        new = f"{_USER}\n{lines[at].rstrip(chr(13))}"
    else:
        at = final[-1].last
        new = f"{lines[at].rstrip(chr(13))}\n{_USER}"
    return [
        hit(
            "docker.runs-as-root",
            path,
            users[-1].first if users else final[0].first,
            "If an attacker gets into the app, they are root inside the container, which makes "
            "a breakout and changes to the image's files much easier.",
            ev(users[-1]) if users else ev(final[0]),
            [repl(path, text, at, new)],
            "Add a non-root `USER` before CMD.",
        )
    ]
