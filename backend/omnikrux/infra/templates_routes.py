"""Templates and starters: save an environment as a template, list them, use one to make a new
environment with a plan, delete one. Using one ends in a plan the user reviews, like Copy."""

import uuid

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from omnikrux.infra import cost, replicate, templates
from omnikrux.infra.cost_routes import _accounts, _total
from omnikrux.infra.environments import (
    KEY,
    account_providers,
    begin,
    environment_or_404,
    finish,
    label,
    name_free,
    not_state,
    problems_of,
)
from omnikrux.infra.models import Environment, Template
from omnikrux.infra.replicate_routes import Target, create_from, source_of, target_of, tidy
from omnikrux.infra.routes import Session, fail
from omnikrux.security.identity import identity_of, require, scopes

router = APIRouter()


class Param(BaseModel):
    key: str = Field(max_length=63)
    path: str = Field(max_length=100)


class SaveBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    params: list[Param] = Field(max_length=40)
    prefix: bool = False


class UseBody(Target):
    template_id: str = Field(max_length=100)
    service: str = Field(pattern=KEY, max_length=63)
    name: str = Field(pattern=KEY, max_length=63)
    prefix: str | None = Field(default=None, pattern=r"^[a-z](-?[a-z0-9])*$", max_length=20)
    values: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=60)


def _out(t: Template) -> dict:
    return {"id": t.id, "name": t.name, "description": t.description, "cloud": t.provider,
            "source": t.source, "params": t.params, "prefix": t.prefix,
            "created_at": t.created_at.isoformat()}  # fmt: skip


@router.get("/templates")
async def list_templates(session: Session) -> dict:
    rows = await session.scalars(select(Template).order_by(Template.name))
    return {"templates": [_out(t) for t in rows], "starters": templates.starters()}


async def _template_or_404(session, template_id: str):
    """Definitions, parameters, whether it asks for a prefix, and its name."""
    if found := templates.starter(template_id):
        sid = template_id.partition("/")[0]
        return *found, templates.STARTERS[sid]["name"]
    row = await session.get(Template, template_id)
    if row is None:
        raise fail(404, "not_found", "This template no longer exists.")
    return row.definitions, row.params, row.prefix, row.name


@router.get("/environments/{environment_id}/template")
async def save_form(environment_id: str, request: Request, session: Session) -> dict:
    """What an environment offers as parameters, and what a template cannot keep."""
    environment = await environment_or_404(session, environment_id)
    definitions, left = await source_of(request, session, environment)
    clone = _kept(definitions, environment)
    return {
        "fields": templates.candidates(clone.definitions),
        "not_carried": [*left, *clone.not_carried],
    }


def _kept(definitions: list[dict], environment: Environment) -> replicate.Clone:
    """The definitions as a template keeps them: neutral, from its own cloud, no secrets and no
    settings read from the original."""
    first = next((d for d in definitions if d["provider"]), None)
    if first is None:
        raise fail(422, "empty", "There is nothing in this environment to save.")
    target = {"account_id": first["account_id"], "provider": first["provider"],
              "region": environment.region or first["region"]}  # fmt: skip
    return replicate.convert(definitions, target)


@router.post("/environments/{environment_id}/template", status_code=201)
async def save_template(
    environment_id: str, body: SaveBody, request: Request, session: Session
) -> dict:
    if not scopes(identity_of(request), "infra", "operator").all:
        require(request, "infra", "operator")  # templates belong to the whole app
    environment = await environment_or_404(session, environment_id)
    definitions, left = await source_of(request, session, environment)
    clone = _kept(definitions, environment)
    offered = {(c["key"], c["path"]): c for c in templates.candidates(clone.definitions)}
    chosen = []
    for p in body.params:
        if (p.key, p.path) not in offered:
            raise fail(422, "invalid", f"{p.key} has no {p.path} to make a parameter of.")
        chosen.append({"key": p.key, "path": p.path, "label": offered[p.key, p.path]["label"]})
    name = body.name.strip()
    if not name:
        raise fail(422, "invalid", "Give the template a name.")
    if await session.scalar(select(Template.id).where(Template.name == name)):
        raise fail(409, "name_taken", f"A template named {name} already exists.")
    record = await begin(request, "infra_template_save", "template", name,
                         {"from": label(environment)})  # fmt: skip
    row = Template(id=uuid.uuid4().hex, name=name, description=body.description.strip(),
                   provider=clone.definitions[0]["provider"], source=label(environment),
                   definitions=clone.definitions, params=chosen, prefix=body.prefix,
                   created_at=request.app.state.clock())  # fmt: skip
    session.add(row)
    try:
        await session.commit()
    except IntegrityError:
        await finish(request, record, False, "The name was taken.")
        raise fail(409, "name_taken", f"A template named {name} already exists.") from None
    await finish(request, record, True)
    return {"template": _out(row), "not_carried": [*left, *clone.not_carried]}


@router.delete("/templates/{template_id}", status_code=204)
async def delete_template(template_id: str, request: Request, session: Session) -> Response:
    if not scopes(identity_of(request), "infra", "operator").all:
        require(request, "infra", "operator")
    row = await session.get(Template, template_id)
    if row is None:
        raise fail(404, "not_found", "This template no longer exists.")
    record = await begin(request, "infra_template_remove", "template", row.name, {})
    await session.delete(row)
    await session.commit()
    await finish(request, record, True)
    return Response(status_code=204)


async def prepared(body: UseBody, request: Request, session):
    definitions, params, ask_prefix, name = await _template_or_404(session, body.template_id)
    not_state(body.service)
    await name_free(session, body.service, body.name)
    target = await target_of(request, session, body)
    prefix = body.prefix if ask_prefix else None
    if prefix and any(len(prefix) + 1 + len(d["key"]) > 40 for d in definitions):
        raise fail(
            422,
            "invalid",
            "That prefix makes a resource name longer than 40 characters. Use a shorter one.",
        )
    made, rows = templates.instantiate(definitions, params, target, body.values, prefix)
    return made, rows, target, name


@router.post("/templates/use/preview")
async def preview_use(body: UseBody, request: Request, session: Session) -> dict:
    """The form's rows and what would not travel, before anything is made."""
    made, rows, _, _ = await prepared(body, request, session)
    missing = any(r["missing"] for r in rows)
    problems = [] if missing else problems_of(request, made.definitions,
                                              await account_providers(session))  # fmt: skip
    return {"rows": rows, "not_carried": tidy(made, [])["not_carried"], "problems": problems}


@router.post("/templates/use/cost")
async def use_cost(body: UseBody, request: Request, session: Session) -> dict:
    """What the new environment would cost a month at list prices. Asked for apart, so a slow
    price list never holds the form."""
    made, rows, _, _ = await prepared(body, request, session)
    if any(r["missing"] for r in rows):
        return {"cost": None}
    lines, dates = await cost.estimate(request.app.state, await _accounts(request),
                                       made.definitions)  # fmt: skip
    return {"cost": _total(lines, dates)}


@router.post("/templates/use", status_code=201)
async def use_template(body: UseBody, request: Request, session: Session) -> dict:
    if not scopes(identity_of(request), "infra", "operator").all:
        require(request, "infra", "operator")  # a new environment belongs to the whole app
    made, rows, target, name = await prepared(body, request, session)
    for row in rows:
        if row["missing"]:
            raise fail(422, "pick_needed", f"Fill in {row['label']} of {row['key']}.")
    return await create_from(request, session, body.service, body.name, target, made.definitions,
                             tidy(made, [])["not_carried"], {"template": name})  # fmt: skip
