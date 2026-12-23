"""The assistant pack: what an app tells the assistant about itself (the contract every app codes
against, spec 2026-12-16 section 6). An app serves its pack at `pack_path(app)`; its pack test
calls `validate_pack`. The JSON schema is `Pack.model_json_schema()`.

Rules the schema keeps, so no app can widen what the assistant may do:
- a read tool is a GET on the app's own browser paths; its args are flat values, filled into the
  path's `{name}` places (always through `fill_path`), the rest sent as the query string;
- a change names a POST to one of the app's plan steps (a path ending in `/plan`, a dry run), never
  a write; its args are the JSON body, minus the ones filled into the path; its `apply` names the
  app's own write route the person's browser calls after they review it (same path rules);
- `related` is the app's X71 `related` answer, asked through the hub (`/api/hub/across/related`).
"""

import re
from typing import Annotated, Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from omnikrux.hub import APP_PREFIXES, APP_SHARES, HUB_CLUSTER_PATHS, prefix_matches

NAME = r"^[a-z][a-z0-9_]{0,47}$"
# A browser path: plain segments or `{arg}` places; no `.` or `..` segment, no query.
_SEGMENT = r"(?:[A-Za-z0-9_~-][A-Za-z0-9_.~-]*|\{[a-z][a-z0-9_]{0,47}\})"
API_PATH = rf"^/api(?:/{_SEGMENT}){{1,12}}$"
PLAN_PATH = rf"^/api(?:/{_SEGMENT}){{0,11}}/plan$"
# A kept field: `name` or a dotted path into nested objects (`metadata.name`).
FIELD = r"^[A-Za-z0-9_-]{1,64}(?:\.[A-Za-z0-9_-]{1,64}){0,5}$"
# Words a kept field may not hold in any part, whatever the app: their values are secrets (D17).
# Matched in lower case without `_` and `-`, so `client_secret` and `stringData.x` are caught.
SECRET_WORDS = ("password", "secret", "token", "privatekey", "apikey", "credential", "stringdata")
PLACE = re.compile(r"\{([a-z][a-z0-9_]{0,47})\}")


def pack_path(app: str) -> str:
    """Where an app serves its pack (needs `/api/<app>` among the app's `APP_PREFIXES`)."""
    return f"/api/{app}/assistant/pack"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Arg(_Strict):
    """One read tool argument: a flat value, as it goes into a path or a query string."""

    type: Literal["string", "integer", "number", "boolean"]
    description: str | None = Field(default=None, max_length=300)
    enum: list[str | int | float | bool] | None = Field(default=None, min_length=1, max_length=50)
    minimum: float | None = None
    maximum: float | None = None
    maxLength: int | None = Field(default=None, ge=1, le=2000)
    pattern: str | None = Field(default=None, max_length=300)


class _Args(_Strict):
    type: Literal["object"]
    required: list[str] = Field(default=[], max_length=30)
    additional: Literal[False] = Field(alias="additionalProperties")

    @model_validator(mode="after")
    def _known(self) -> "_Args":
        if missing := set(self.required) - set(self.properties):  # type: ignore[attr-defined]
            raise ValueError(f"required names no property: {sorted(missing)}")
        return self


class ReadArgs(_Args):
    """JSON schema of a read tool's args: an object of flat values, nothing else."""

    properties: dict[Annotated[str, Field(pattern=NAME)], Arg] = Field(max_length=30)


class ChangeArgs(_Args):
    """JSON schema of a change's args (the plan body): any schema per property, which the app's
    plan step checks again."""

    properties: dict[Annotated[str, Field(pattern=NAME)], dict[str, Any]] = Field(max_length=30)


class Shape(_Strict):
    """How the assistant cuts a read tool's answer before the model sees it."""

    # Field names or dotted paths kept from each row; naming the `items` key itself keeps rows
    # whole, and its other names are then read from the answer beside the list.
    keep: list[Annotated[str, Field(pattern=FIELD)]] = Field(min_length=1, max_length=40)
    limit: int = Field(ge=1, le=200)
    # The key holding the list in the answer; null: the answer is a list itself, or one object.
    items: str | None = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$", default=None)
    # The key holding what the tool could not read, as X71 gaps ([{name, why}]); the assistant
    # must name every gap and never call a partial answer healthy (X69). Null: the tool reads
    # one source, so a failed call is its only gap.
    coverage: str | None = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")

    @field_validator("keep")
    @classmethod
    def _no_secrets(cls, keep: list[str]) -> list[str]:
        plain = [(k, k.lower().replace("_", "").replace("-", "")) for k in keep]
        if bad := [k for k, p in plain if any(w in p for w in SECRET_WORDS)]:
            raise ValueError(f"a read tool never keeps secret fields: {bad}")
        return keep


class Tool(_Strict):
    name: str = Field(pattern=NAME)
    description: str = Field(min_length=1, max_length=500)
    args_schema: ReadArgs
    method: Literal["GET"]
    path: str = Field(pattern=API_PATH)
    shape: Shape


class Plan(_Strict):
    method: Literal["POST"]
    path: str = Field(pattern=PLAN_PATH)


class Apply(_Strict):
    """The write route that already exists, which the person's browser calls once they apply."""

    method: Literal["POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(pattern=API_PATH)


class Change(_Strict):
    kind: str = Field(pattern=NAME)
    description: str = Field(min_length=1, max_length=500)
    args_schema: ChangeArgs
    plan: Plan
    # Outside Kubernetes (whose changes run through the action pipeline): without it, the draft
    # is shown but can't be applied.
    apply: Apply | None = None
    destructive: bool  # true: the person types the object's name (or the plan's `confirm_text`) before it applies (D28)

    @field_validator("args_schema")
    @classmethod
    def _then_is_ours(cls, args: ChangeArgs) -> ChangeArgs:
        if "then" in args.properties:
            raise ValueError("`then` is the assistant's own change arg")
        return args


class Related(_Strict):
    path: Literal["/internal/hub/related"]  # the X71 route every app shares `related` on


class Pack(_Strict):
    app: str = Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+([-+][0-9A-Za-z.+-]*)?$")
    summary: str = Field(min_length=1, max_length=1000)
    instructions: str = Field(max_length=4000)
    tools: list[Tool] = Field(max_length=30)
    changes: list[Change] = Field(default=[], max_length=30)
    related: Related | None = None

    @model_validator(mode="after")
    def _own_paths(self) -> "Pack":
        if self.app not in APP_PREFIXES or self.app == "assistant":
            raise ValueError(f"{self.app!r} is not an app the assistant reads")
        if len({t.name for t in self.tools}) < len(self.tools):
            raise ValueError("tool names repeat")
        if len({c.kind for c in self.changes}) < len(self.changes):
            raise ValueError("change kinds repeat")
        if (self.related is not None) != ("related" in APP_SHARES.get(self.app, ())):
            raise ValueError(
                "related is set exactly when the hub asks this app for it (APP_SHARES)"
            )
        if self.app == "kubernetes" and any(c.apply for c in self.changes):
            raise ValueError("Kubernetes changes apply through the action pipeline, not `apply`")
        # The browser checks the same prefix before it writes (frontend `assistant/review.tsx`).
        if bad := [c.kind for c in self.changes if c.apply and not
                   c.apply.path.startswith(f"/api/{self.app}/")]:  # fmt: skip
            raise ValueError(f"apply must be under /api/{self.app}/: {bad}")
        for path, args in (
            [(t.path, t.args_schema) for t in self.tools]
            + [(c.plan.path, c.args_schema) for c in self.changes]
            + [(c.apply.path, c.args_schema) for c in self.changes if c.apply]
        ):
            if _owner(path) != self.app:
                raise ValueError(f"{path} is not one of {self.app}'s paths")
            if loose := set(PLACE.findall(path)) - set(args.required):
                raise ValueError(f"{path}: {sorted(loose)} must be required args")
        return self


def _owner(path: str) -> str | None:
    """The app the hub would send `path` to: the longest declared prefix wins, as for heartbeats."""
    parts = path.split("/")
    if (
        parts[1:3] == ["api", "clusters"]
        and len(parts) > 4
        and parts[4].startswith(HUB_CLUSTER_PATHS)
    ):
        return None  # the hub's own paths below a cluster
    fits = [
        (len(p), app) for app, ps in APP_PREFIXES.items() for p in ps if prefix_matches(p, path)
    ]
    return max(fits)[1] if fits else None


def fill_path(app: str, path: str, args: dict[str, Any]) -> str:
    """A tool's or plan's `path` with its `{places}` filled from `args`, each value one quoted
    segment. Raises ValueError for a missing value, `.`, `..`, a `/` or a `\\`, or a filled path
    the hub would not send to `app` (a value can't move a call into another app or the hub)."""

    def one(match: re.Match[str]) -> str:
        value = args.get(match[1])
        text = "" if value is None else str(value)
        if text in ("", ".", "..") or "/" in text or "\\" in text:
            raise ValueError(f"{match[1]} can't be {text!r}")
        return quote(text, safe="")

    filled = PLACE.sub(one, path)
    if _owner(filled) != app:  # values hold no `/`, so the hub's decoded path has these segments
        raise ValueError(f"{filled} is not one of {app}'s paths")
    return filled


def validate_pack(data: dict[str, Any]) -> Pack:
    """The pack, checked; raises `pydantic.ValidationError` on anything outside the contract."""
    return Pack.model_validate(data)
