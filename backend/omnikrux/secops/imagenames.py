"""Image names as text: one spelling per registry, so the same image is one image."""

import re

_DOCKER = {"index.docker.io", "registry-1.docker.io", "registry.hub.docker.com", "docker.io"}
_ONLY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/\-]*")


def host(registry: str) -> str:
    registry = registry.lower().rstrip("/")
    return "docker.io" if registry in _DOCKER else registry


def split(text: str) -> tuple[str, str, str | None, str | None] | None:
    """`nginx:1.25`, `ghcr.io/acme/api@sha256:..` to (registry, repository, tag, digest).
    None for anything that is not a plain image name (variables, templates, scratch)."""
    text = text.strip().strip("\"'")
    if not text or text == "scratch" or any(c in text for c in "${}") or " " in text:
        return None
    digest = None
    if "@" in text:
        text, digest = text.split("@", 1)
    tag = None
    last = text.rsplit("/", 1)[-1]
    if ":" in last:
        text, tag = text.rsplit(":", 1)
    parts = text.split("/")
    first = parts[0]
    if len(parts) > 1 and ("." in first or ":" in first or first == "localhost"):
        registry, repo = first, "/".join(parts[1:])
    else:
        registry, repo = "docker.io", text
    registry = host(registry)
    if registry == "docker.io" and "/" not in repo:
        repo = f"library/{repo}"
    if not _ONLY.fullmatch(repo or "!"):
        return None
    return registry, repo.lower(), tag, digest


def key_of(registry: str, repository: str) -> str:
    return f"{host(registry)}/{repository.lower()}"
