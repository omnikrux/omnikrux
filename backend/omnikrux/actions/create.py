"""New from YAML: create the objects of a paste, and only create them.

`POST /api/actions/create-review` reads the paste (up to 20 objects, a `List` expanded) and makes
one ordinary plan per object that can be created: a server-side dry run, kept on the server and
applied through `POST /api/actions/{plan_id}/apply`, so each object gets its own permission check
and audit record. An object that already exists is never changed: it gets no plan. The rows come
back in the order to create them (namespaces and definitions first); the browser applies them one
by one and stops at the first failure."""

import asyncio
import dataclasses
import json
import re
from typing import Literal

import yaml
from fastapi import HTTPException, Request
from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException
from pydantic import BaseModel, ConfigDict, Field

from omnikrux.actions import authz
from omnikrux.actions.edit import _load_documents
from omnikrux.actions.lock import refuse_if_locked
from omnikrux.actions.pipeline import (
    HELM_READ_ONLY,
    PRODUCTION,
    ActionError,
    Applied,
    ApplyContext,
    ClusterRef,
    Planned,
    Target,
    make_plan,
    register,
    router,
)
from omnikrux.audit.store import actor_of
from omnikrux.kube.connections import _status_message, kube_error_message
from omnikrux.kube.http import call_json
from omnikrux.kube.pods import REQUEST_TIMEOUT
from omnikrux.resources.kinds import HELM_RELEASES, KindSpec, object_name_problem
from omnikrux.resources.yaml_out import dump_yaml, is_secret_resource
from omnikrux.security.identity import identity_of, scopes

MAX_DOCUMENTS = 20
TOO_LARGE = "The YAML is over 2 MB, too large to review here. Use kubectl to create it."
UNREADABLE = "The YAML can't be read: {problem}. Fix it and review again."
EMPTY = "There is nothing to create: the YAML holds no object."
TOO_MANY = f"One review takes at most {MAX_DOCUMENTS} objects. Split the YAML and review again."
NOT_AN_OBJECT = "This document is not an object: it needs apiVersion, kind and metadata."
NOT_JSON = "This document has a value Kubernetes can't hold. Check its anchors and tags."
NO_NAME = "Give it a metadata.name."
NO_NAMESPACE = "Choose a namespace: this document names none."
BAD_SECRET = "A Secret's data and stringData must be lists of keys and values."
TWICE = "The YAML holds this object twice."
UNKNOWN_KIND = "This cluster doesn't serve {kind} ({api_version})."
KIND_IN_PASTE = (
    "This cluster doesn't serve {kind} yet. Its definition is in this paste: create that first,"
    " then review this again."
)
NOT_CREATABLE = "{kind} objects can't be created on this cluster."
EXISTS = "{kind} {where} already exists. OmniKrux does not change it here."
NOT_CHECKED = (
    "The cluster can check this only after namespace {namespace}, also in this paste, is created."
)
SECRET_REFUSED = "The cluster would not accept this Secret. Review it again to see why."
ONE_OBJECT = "One change creates one object. Send one document, then the next in a later step."
NO_SECRETS = "A Secret can't be created from the assistant: its values must not pass through it. Use kubectl or the Secrets page."
NOT_THE_TARGET = "The YAML describes {found}, but the target is {wanted}. Make them the same."

CRDS = "customresourcedefinitions.apiextensions.k8s.io"
_VERSION = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")


def _where(namespace: str | None, name: str) -> str:
    return f"{namespace}/{name}" if namespace else name


def _path(spec: KindSpec, body: dict, namespace: str | None) -> str:
    """The collection of the version the document is written in, not the preferred one."""
    version = str(body["apiVersion"]).rpartition("/")[2]
    return dataclasses.replace(spec, version=version).list_path(namespace)


class CreateAction:
    """The review route below plans it; the assistant's `create` (CreateFromYaml) is the one
    single-object form in `ACTIONS`."""

    kinds = None

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        body = params["body"]
        where = _where(target.namespace, target.name)
        warnings = []
        try:
            after = await call_json(
                api,
                "POST",
                _path(spec, body, target.namespace),
                timeout=REQUEST_TIMEOUT,
                query=(("dryRun", "All"),),
                body=body,
            )
        except ApiException as exc:
            if exc.status == 409:
                raise ActionError(409, EXISTS.format(kind=spec.kind, where=where)) from None
            missing = f'namespaces "{target.namespace}" not found'
            if not (params.get("new_namespace") and missing in (_status_message(exc) or "")):
                raise
            after, warnings = body, [NOT_CHECKED.format(namespace=target.namespace)]
        return Planned(
            title=f"Create {spec.kind} {target.name}",
            summary=[f"Creates this {spec.kind}."],
            warnings=warnings,
            after=after,
            apply_label="Create",
            state={"body": body},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        body = planned.state["body"]
        where = _where(target.namespace, target.name)
        try:
            # A create is its own precondition: the API server refuses a name that is taken.
            await call_json(
                ctx.api,
                "POST",
                _path(spec, body, target.namespace),
                timeout=REQUEST_TIMEOUT,
                body=body,
            )
        except ApiException as exc:
            if exc.status == 409:
                raise ActionError(409, EXISTS.format(kind=spec.kind, where=where)) from None
            # The cluster's words can quote what it refused, and this message is audited.
            # A webhook may refuse with any status; a gateway's says nothing about the Secret.
            if is_secret_resource(spec) and exc.status not in (502, 504):
                raise ActionError(422, SECRET_REFUSED) from None
            raise
        return Applied(f"Created {spec.kind} {where}.")


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cluster_id: str = Field(min_length=1)
    namespace: str | None = None  # for documents that name none
    yaml: str


class Row(BaseModel):
    kind: str
    name: str
    namespace: str | None = None
    kind_key: str | None = None
    state: Literal["ready", "exists", "problem"] = "problem"
    message: str | None = None
    plan_id: str | None = None
    needs_reason: bool = False  # as on the plan
    number: int = 0  # its place among the pasted documents, from 1
    document: str | None = None  # the document as pasted (a Secret masked), to fold under the row


class ReviewOut(BaseModel):
    cluster: ClusterRef
    rows: list[Row]  # in the order to create them


def _refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _documents(text: str) -> list:
    """Every object the paste holds, `List`s expanded."""
    try:
        loaded = _load_documents(text, too_large=TOO_LARGE, unreadable=UNREADABLE)
    except ActionError as exc:
        code = "too_large" if exc.status == 413 else "yaml"
        raise _refuse(exc.status, code, exc.message) from None
    documents: list = []
    pending = list(reversed(loaded))
    while pending:  # a List inside a List is expanded too, or its Secret would show its values
        doc = pending.pop()
        items = doc.get("items") if isinstance(doc, dict) and doc.get("kind") == "List" else None
        if isinstance(items, list):
            pending += reversed(items)
        else:
            documents.append(doc)
    if not documents:
        raise _refuse(422, "empty", EMPTY)
    if len(documents) > MAX_DOCUMENTS:
        raise _refuse(422, "too_many", TOO_MANY)
    return documents


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _find(specs: dict[str, KindSpec], group: str, kind: str) -> KindSpec | None:
    return next((s for s in specs.values() if s.group == group and s.kind == kind), None)


@router.post("/api/actions/create-review")
async def review_create(body: ReviewIn, request: Request) -> ReviewOut:
    state = request.app.state
    identity = identity_of(request)
    if identity is not None and not scopes(identity, authz.APP).sees_cluster(body.cluster_id):
        raise _refuse(404, "unknown_cluster", "Unknown cluster")
    documents = await asyncio.to_thread(_documents, body.yaml)
    try:
        info = await state.registry.get(body.cluster_id)
        specs = (await state.catalog.cluster(body.cluster_id)).specs
        # A definition created a moment ago isn't in the cached list yet: ask once more.
        for doc in documents:
            if isinstance(doc, dict):
                group = _text(doc.get("apiVersion")).rpartition("/")[0]
                if _find(specs, group, _text(doc.get("kind"))) is None:
                    specs = (await state.catalog.cluster(body.cluster_id, refresh=True)).specs
                    break
    except KeyError as exc:
        raise _refuse(404, "unknown_cluster", "Unknown cluster") from exc
    except Exception as exc:  # unreachable, or discovery failed: said in words
        message = kube_error_message(exc, "read which kinds the cluster serves")
        raise _refuse(502, "unreachable", message) from exc
    await refuse_if_locked(state, info, "create", body.namespace, "yaml", None)

    defined = set()  # (group, kind) of the definitions in this paste
    namespaces = set()  # the namespaces this paste creates
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        spec_, metadata = doc.get("spec"), doc.get("metadata")
        if doc.get("kind") == "CustomResourceDefinition" and isinstance(spec_, dict):
            names = spec_.get("names") if isinstance(spec_.get("names"), dict) else {}
            defined.add((_text(spec_.get("group")), _text(names.get("kind"))))
        if doc.get("kind") == "Namespace" and isinstance(metadata, dict):
            namespaces.add(_text(metadata.get("name")))

    rows: list[Row] = []
    wanted: list[tuple[Row, Target, dict]] = []
    seen = set()
    for number, doc in enumerate(documents, 1):
        if not isinstance(doc, dict):
            rows.append(Row(kind="Document", name="", message=NOT_AN_OBJECT, number=number))
            continue
        kind, api_version = _text(doc.get("kind")), _text(doc.get("apiVersion"))
        metadata = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
        name = _text(metadata.get("name"))
        try:
            shown = dump_yaml(doc, secret=kind == "Secret")  # masked even when apiVersion is wrong
        except yaml.YAMLError:  # a value YAML cannot hold: the row says so below
            shown = None
        if kind.endswith("List"):  # a list in a shape we don't expand may hold a Secret: not shown
            shown = None
        row = Row(kind=kind or "Document", name=name, number=number, document=shown)
        rows.append(row)
        group, _, version = api_version.rpartition("/")
        if not kind or not _VERSION.fullmatch(version):
            row.message = NOT_AN_OBJECT
            continue
        spec = _find(specs, group, kind)
        if spec is None:
            words = KIND_IN_PASTE if (group, kind) in defined else UNKNOWN_KIND
            row.message = words.format(kind=kind, api_version=api_version)
            continue
        namespace = (metadata.get("namespace") or body.namespace) if spec.namespaced else None
        row.namespace, row.kind_key = _text(namespace) or None, spec.key
        if spec.key == HELM_RELEASES:
            row.message = HELM_READ_ONLY
        elif not name:
            row.message = NO_NAME
        elif spec.namespaced and not row.namespace:
            row.message = NO_NAMESPACE
        elif problem := object_name_problem(name, row.namespace):
            row.message = problem
        elif "create" not in spec.verbs:
            row.message = NOT_CREATABLE.format(kind=kind)
        elif (spec.key, row.namespace, name) in seen:
            row.message = TWICE
        elif is_secret_resource(spec) and any(
            not isinstance(doc.get(field) or {}, dict) for field in ("data", "stringData")
        ):
            row.message = BAD_SECRET  # masking only covers keys and values
        else:
            seen.add((spec.key, row.namespace, name))
            metadata = dict(metadata)
            metadata.pop("namespace", None)
            if row.namespace:
                metadata["namespace"] = row.namespace
            made = doc | {"metadata": metadata}
            try:
                json.dumps(made)
            except (TypeError, ValueError, RecursionError):
                row.message = NOT_JSON
                continue
            target = Target(
                cluster_id=body.cluster_id,
                kind_key=spec.key,
                namespace=row.namespace,
                name=name,
            )
            wanted.append((row, target, made))

    actor = actor_of(request)

    async def plan(row: Row, target: Target, made: dict) -> None:
        try:
            out = await make_plan(
                state,
                actor=actor,
                identity=identity,
                action="create",
                handler=CreateAction(),
                target=target,
                params={"body": made, "new_namespace": target.namespace in namespaces},
            )
        except HTTPException as exc:
            if exc.status_code == 429:  # not this object's fault
                raise _refuse(429, "too_many_reviews", str(exc.detail)) from exc
            row.state = "exists" if exc.status_code == 409 else "problem"
            detail = exc.detail  # a refusal's detail is a dict with its words
            row.message = detail["message"] if isinstance(detail, dict) else str(detail)
            return
        row.state, row.plan_id = "ready", out.plan_id
        row.needs_reason = out.needs_reason
        row.message = next((w for w in out.warnings if w != PRODUCTION), None)

    done = await asyncio.gather(*(plan(*item) for item in wanted), return_exceptions=True)
    if failed := next((r for r in done if isinstance(r, BaseException)), None):
        for row in rows:  # the browser never learns these ids, so it can't close them
            if row.plan_id:
                state.plans.discard(row.plan_id, actor)
        raise failed
    cluster = ClusterRef(
        id=info.id, name=info.name, provider=info.provider.value, environment=info.environment.value
    )
    # sorted() keeps the paste order among equals.
    rows.sort(key=lambda r: r.kind_key not in ("namespaces", CRDS))
    return ReviewOut(cluster=cluster, rows=rows)


class CreateFromYaml(CreateAction):
    """The assistant's one-object create, `POST /api/actions/plan` with `params.yaml`: the same
    dry run and apply as the paste above, for the object the target names. A Secret is refused
    whatever its spelling or place in a `List`, before anything is read from the cluster."""

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        text = params.get("yaml")
        if not isinstance(text, str):
            raise ActionError(422, "Send the object as params.yaml.")
        try:
            documents = await asyncio.to_thread(_documents, text)
        except HTTPException as exc:
            raise ActionError(exc.status_code, exc.detail["message"]) from None
        for doc in documents:  # every document first: a Secret hidden in a List is still refused
            if not isinstance(doc, dict) or "secret" in _text(doc.get("kind")).lower():
                raise ActionError(422, NO_SECRETS if isinstance(doc, dict) else NOT_AN_OBJECT)
        if is_secret_resource(spec):
            raise ActionError(422, NO_SECRETS)
        if len(documents) != 1:
            raise ActionError(422, ONE_OBJECT)
        doc = documents[0]
        metadata = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
        group, _, version = _text(doc.get("apiVersion")).rpartition("/")
        namespace = metadata.get("namespace") or target.namespace
        if (
            (group, _text(doc.get("kind"))) != (spec.group, spec.kind)
            or not _VERSION.fullmatch(version)
            or _text(metadata.get("name")) != target.name
            or (namespace or None) != (target.namespace if spec.namespaced else None)
        ):
            found = f"{_text(doc.get('kind'))} {_where(_text(namespace) or None, _text(metadata.get('name')))}"
            wanted = f"{spec.kind} {_where(target.namespace, target.name)}"
            raise ActionError(422, NOT_THE_TARGET.format(found=found, wanted=wanted))
        metadata = {k: v for k, v in metadata.items() if k != "namespace"}
        if target.namespace:
            metadata["namespace"] = target.namespace
        body = doc | {"metadata": metadata}
        try:
            json.dumps(body)
        except (TypeError, ValueError, RecursionError):
            raise ActionError(422, NOT_JSON) from None
        return await super().plan(api, spec, target, {"body": body}, cluster=cluster)


register("create", CreateFromYaml())
