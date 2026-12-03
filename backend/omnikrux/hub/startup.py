"""What the hub does at startup: import the configured kubeconfig files, and close the audit
records the last run left open."""

import logging
from pathlib import Path

from omnikrux.audit.store import AuditLog
from omnikrux.clusters.kubeconfig import (
    ParsedContext,
    parse_kubeconfig_file,
    read_kubeconfig_files,
)
from omnikrux.clusters.registry import SOURCE_FILE, ClusterRegistry
from omnikrux.config import Settings

log = logging.getLogger(__name__)


async def import_kubeconfig_files(settings: Settings, registry: ClusterRegistry) -> list[str]:
    """Import every configured kubeconfig file, then drop file clusters whose context is gone.

    Returns the ids of the clusters it removed. Removal only happens when every configured file
    was read and parsed: a missing mount, an unreadable or a broken file must never wipe
    clusters. Kubeconfig problems never stop startup."""
    seen: set[str] = set()
    defined_in: dict[str, Path] = {}  # context name -> the file that defined it first
    complete = bool(settings.kubeconfig_paths)
    for path in settings.kubeconfig_paths:
        try:
            texts = read_kubeconfig_files([path])
        except OSError as exc:
            complete = False
            log.warning(
                "Cannot read kubeconfig %s (%s); make it readable by the container user "
                '(for example run with --user "$(id -u):$(id -g)" or chmod 644 a copy). '
                "Continuing without it.",
                path,
                exc,
            )
            continue
        except UnicodeDecodeError:
            complete = False
            log.warning(
                "Cannot read kubeconfig %s: it must be saved as UTF-8 (PowerShell's > writes "
                "UTF-16; use Out-File -Encoding utf8). Continuing without it.",
                path,
            )
            continue
        if not texts:  # nothing at this path (for example no kubeconfig mounted)
            complete = False
        for text in texts:
            names = await import_file(path, text, settings, registry, defined_in)
            if names is None:
                complete = False
            else:
                seen |= names
    if not complete:
        return []
    try:
        return await registry.reconcile_files(seen)  # logs what it removed
    except Exception as exc:  # noqa: BLE001 (logged by type; the clusters simply stay)
        log.warning(
            "Could not remove clusters that left the kubeconfig files (%s); keeping them",
            type(exc).__name__,
        )
        return []


async def import_file(
    path: Path,
    text: str,
    settings: Settings,
    registry: ClusterRegistry,
    defined_in: dict[str, Path],
) -> set[str] | None:
    """Import one file's contexts; the context names it accounts for, or None if it failed.

    A context an earlier file already defines is ignored with a warning (the first file wins,
    as with kubectl), but still counts as seen."""
    try:
        parsed = parse_kubeconfig_file(
            text, rewrite_loopback=settings.loopback_rewrite, folder=path.parent
        )
        if parsed.declared and not parsed.contexts:
            log.warning(
                "Skipping kubeconfig %s: none of its %d contexts could be read",
                path,
                parsed.declared,
            )
            return None
        fresh: dict[str, ParsedContext] = {}
        for ctx in parsed.contexts:
            name = ctx.context_name
            first = path if name in fresh else defined_in.get(name)
            if first is not None:
                log.warning(
                    "Ignoring context %r in %s: %s defines it first (the first file wins)",
                    name,
                    path,
                    first,
                )
                continue
            fresh[name] = ctx
        await registry.upsert_contexts(list(fresh.values()), source=SOURCE_FILE)
    except ValueError as exc:  # our own plain message, free of kubeconfig contents
        error_type = getattr(exc, "error_type", None)
        log.warning(
            "Skipping kubeconfig %s: %s%s", path, exc, f" ({error_type})" if error_type else ""
        )
        return None
    except Exception as exc:  # noqa: BLE001 (one file must never stop startup; logged by type)
        log.warning(
            "Skipping kubeconfig %s: it could not be imported (%s)", path, type(exc).__name__
        )
        return None
    defined_in.update(dict.fromkeys(fresh, path))
    return {ctx.context_name for ctx in parsed.contexts}


async def mark_interrupted(audit: AuditLog, **only: object) -> None:
    """Records the last run left `started` can't be finished any more: they become `unknown`."""
    try:
        count = await audit.mark_interrupted(**only)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 (never stops startup; writes say why if it's broken)
        log.warning("Could not check the audit log for unfinished records (%s)", type(exc).__name__)
        return
    if count:
        log.warning(
            "%d audit record(s) were still open when the console stopped; marked unknown", count
        )
