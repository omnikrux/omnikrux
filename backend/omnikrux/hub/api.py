"""The hub's own browser routes: the apps list and what each app keeps on a cluster."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from omnikrux.audit.store import (
    AppAuditEntry,
    AuditLog,
    AuditUnavailable,
    actor_of,
    no_audit_message,
)
from omnikrux.hub import HUB_VERSION
from omnikrux.hub.address import (
    BadAddress,
    checked,
    needs_https,
    public_address,
    remember_origin,
    save_address,
    saved_address,
)
from omnikrux.hub.apps import AppDirectory, RegisteredApp
from omnikrux.hub.startup import mark_interrupted
from omnikrux.security.identity import HUB_APP, require

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(remember_origin)])


def _directory(request: Request) -> AppDirectory:
    return request.app.state.directory


@router.get("/api/hub/apps")
async def list_apps(request: Request) -> dict[str, Any]:
    directory = _directory(request)
    now = directory.now()
    return {
        "hub": {"version": HUB_VERSION},
        "apps": [app.out(now) for app in directory.apps()],
        "available": directory.available(),
    }


@router.delete("/api/hub/apps/{app_id}", status_code=204)
async def remove_app(app_id: str, request: Request) -> Response:
    """Take an app that stopped answering off the list; nothing in its own volume changes."""
    directory = _directory(request)
    app = directory.get(app_id)
    if app is None:
        raise HTTPException(status_code=404, detail="This app isn't registered.")
    if app.state(directory.now()) != "not_responding":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "app_responding",
                "message": f"{app.title} is still answering; only an app that stopped "
                "answering can be removed from the list.",
            },
        )
    audit: AuditLog = request.app.state.audit
    try:
        record = await audit.begin_app(
            AppAuditEntry(
                actor=actor_of(request), app="hub", action="app_remove", kind="App", name=app_id
            )
        )
    except AuditUnavailable as exc:
        raise HTTPException(status_code=503, detail=no_audit_message(exc)) from None
    try:
        await directory.remove(app_id)
    except Exception as exc:
        await audit.finish(
            record, "failed", f"Couldn't remove it from the list ({type(exc).__name__})."
        )
        raise
    await audit.finish(record, "succeeded")
    # Its next heartbeat would close what it left open, but a removed app sends none.
    await mark_interrupted(audit, opened_by=app_id)
    return Response(status_code=204)


@router.get("/api/clusters/{cluster_id}/uses")
async def cluster_uses(cluster_id: str, request: Request) -> dict[str, Any]:
    """What each app keeps that depends on the cluster; apps that didn't answer in 3 s are
    listed apart so the dialog can say it couldn't check them."""
    require(request, HUB_APP, "admin")  # which apps use a cluster is for those who may change it
    try:
        await request.app.state.registry.get(cluster_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Cluster not found") from None
    directory = _directory(request)
    apps = directory.cluster_apps()

    async def ask(app: RegisteredApp) -> list | None:
        try:
            answer = await directory.call(app, "GET", f"/internal/clusters/{cluster_id}/uses")
            return list(answer["items"])
        except aiohttp.ClientResponseError as exc:
            if exc.status == 404:  # no such route: it keeps nothing on a cluster
                return []
            log.info("%s didn't say what it keeps on a cluster (%s)", app.title, exc.status)
            return None
        except Exception as exc:  # noqa: BLE001 (said as unanswered)
            log.info("%s didn't say what it keeps on a cluster (%s)", app.title, type(exc).__name__)
            return None

    answers = await asyncio.gather(*(ask(app) for app in apps))
    return {
        "uses": [
            {"app": app.id, "title": app.title, "items": items}
            for app, items in zip(apps, answers, strict=True)
            if items
        ],
        "unanswered": [app.id for app, items in zip(apps, answers, strict=True) if items is None],
    }


@asynccontextmanager
async def audited_change(request: Request, action: str, kind: str, name: str | None, details=None):
    """An audited write: 503 before it when the log can't be written; the record ends failed
    when the write raises, succeeded otherwise."""
    audit: AuditLog = request.app.state.audit
    record = await audited(request, action, kind, name, details)
    try:
        yield record
    except Exception as exc:
        await audit.finish(record, "failed", f"Couldn't save it ({type(exc).__name__}).")
        raise
    await audit.finish(record, "succeeded")


async def audited(request: Request, action: str, kind: str, name: str | None, details=None):
    """Begin a hub audit record; 503 with the plain reason when the log can't be written."""
    try:
        return await request.app.state.audit.begin_app(
            AppAuditEntry(
                actor=actor_of(request),
                app="hub",
                action=action,  # type: ignore[arg-type]
                kind=kind,
                name=name,
                details=details,
            )
        )
    except AuditUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": "audit_unavailable", "message": no_audit_message(exc)}
        ) from None


async def _address_out(request: Request) -> dict[str, Any]:
    effective = await public_address(request.app.state, request)
    return {
        "address": await saved_address(request.app.state.sessionmaker),
        "effective": effective,
        "needs_https": needs_https(effective),
    }


@router.get("/api/hub/address")
async def get_address(request: Request) -> dict[str, Any]:
    return await _address_out(request)


class AddressIn(BaseModel):
    address: str | None = Field(max_length=300)


@router.put("/api/hub/address")
async def put_address(body: AddressIn, request: Request) -> dict[str, Any]:
    try:
        address = checked(body.address) if body.address else None
    except BadAddress as exc:
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "message": exc.message}
        ) from None
    audit: AuditLog = request.app.state.audit
    record = await audited(
        request, "address_change", "Setting", "Public address", {"address": address}
    )
    try:
        await save_address(request.app.state.sessionmaker, address)
    except Exception as exc:
        await audit.finish(record, "failed", f"Couldn't save it ({type(exc).__name__}).")
        raise
    await audit.finish(record, "succeeded")
    return await _address_out(request)
