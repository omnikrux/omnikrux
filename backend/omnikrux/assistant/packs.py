"""The other apps, as the Assistant sees them: their packs and the calls their tools make, all
through the hub's `/internal/assistant/<app>/...` route (spec D13, D14, D20).

Every call carries the identity header exactly as the hub sent it with the person's own call: the
hub reads the person back from it and cuts the call to their grants now. The Assistant never builds
an identity. The pack contract is `omnikrux.appkit_assistant` on the hub's side; the Assistant's
image has no hub, so the few rules it relies on are checked again here and the hub enforces the
rest (which app owns a path, GET or a plan step only)."""

import asyncio
import json
import re
import time
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp

from omnikrux.joinkey import HEADER as JOIN_HEADER
from omnikrux.security.identity import HEADER as IDENTITY_HEADER

HUB_SECONDS = 40  # above the hub's own 35 (ASSISTANT_SECONDS), so its answer arrives first
APPLY_SECONDS = 2 * HUB_SECONDS + 5  # the hub reads the draft and the pack, plans, then writes
PACK_SECONDS = 5
PACK_TTL = 60
READ_LIMIT = 4_000_000  # the hub's own limit for these answers
APPS = ("kubernetes", "monitoring", "email", "calendar", "infra", "secops", "compliance")
TITLES = {"kubernetes": "Kubernetes", "monitoring": "Monitoring", "email": "Email",
          "calendar": "Calendar", "infra": "Cloud", "secops": "Security",
          "compliance": "Compliance"}  # fmt: skip
NAME = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_SEGMENT = r"(?:[A-Za-z0-9_~-][A-Za-z0-9_.~-]*|\{[a-z][a-z0-9_]{0,47}\})"
API_PATH = re.compile(rf"^/api(?:/{_SEGMENT}){{1,12}}$")
PLACE = re.compile(r"\{([a-z][a-z0-9_]{0,47})\}")
GONE = (400, 401, 403, 404)  # not installed, no grant: no pack and nothing to say


class Hub:
    """Calls to the hub's assistant route with the Assistant's join key."""

    def __init__(self, url: str, join_key: str) -> None:
        self.url, self.join_key = url.rstrip("/"), join_key
        self.http: aiohttp.ClientSession | None = None
        self.packs: dict[tuple[str, str], tuple[float, dict]] = {}

    async def close(self) -> None:
        if self.http is not None:
            await self.http.close()

    async def call(
        self,
        method: str,
        app: str,
        path: str,
        identity: str,
        *,
        body: Any = None,
        query: dict | None = None,
        seconds: float = HUB_SECONDS,
    ) -> tuple[int, Any]:
        """(status, JSON answer or None); 503 when the hub or the app could not be reached."""
        url = f"{self.url}/internal/assistant/{app}{path.removeprefix('/api')}"
        if query:
            url += "?" + urlencode(query)
        return await self._send(method, url, identity, body, seconds)

    async def apply(self, draft_id: str, identity: str) -> tuple[int, Any]:
        """The hub applies the person's own agent's draft when its switch lets it (X172); only the
        id goes, the hub reads the draft and the pack itself."""
        url = f"{self.url}/internal/assistant-apply/{quote(draft_id, safe='')}"
        return await self._send("POST", url, identity, None, APPLY_SECONDS)

    async def _send(
        self, method: str, url: str, identity: str, body: Any, seconds: float
    ) -> tuple[int, Any]:
        if self.http is None:
            self.http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        headers = {JOIN_HEADER: self.join_key, IDENTITY_HEADER: identity}
        try:
            async with self.http.request(
                method, url, json=body, headers=headers, allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=seconds),
            ) as r:  # fmt: skip
                data = b""
                async for chunk in r.content.iter_any():
                    data += chunk
                    if len(data) > READ_LIMIT:
                        return 413, {"message": "That answer is too large to read."}
                try:
                    return r.status, json.loads(data) if data else None
                except ValueError:
                    return 503, None
        except (aiohttp.ClientError, TimeoutError, OSError):
            return 503, None

    async def pack(self, app: str, person: str, identity: str) -> dict | str | None:
        """The app's pack, checked; None when the person has none there (not installed, no
        grant); a sentence when the app did not answer."""
        cached = self.packs.get((person, app))
        if cached and cached[0] > time.monotonic():
            return cached[1]
        # shortcut: cached a minute per person and app, not per app version (the Assistant
        # doesn't know versions); upgrade when the hub tells apps about each other's versions
        status, answer = await self.call(
            "GET", app, f"/api/{app}/assistant/pack", identity, seconds=PACK_SECONDS
        )
        if status in GONE:
            return None
        pack = checked(app, answer) if status == 200 else None
        if pack is None:
            return f"{TITLES.get(app, app)} is not responding, so I could not check it."
        self.packs[(person, app)] = (time.monotonic() + PACK_TTL, pack)
        return pack

    async def packs_for(
        self, person: str, identity: str, apps: list[str]
    ) -> tuple[dict[str, dict], list[str]]:
        """The pack of each of `apps` this person has, and a sentence per app that did not
        answer."""
        found = await asyncio.gather(*(self.pack(a, person, identity) for a in apps))
        packs = {a: p for a, p in zip(apps, found, strict=True) if isinstance(p, dict)}
        return packs, [p for p in found if isinstance(p, str)]


def _schema(args: Any) -> dict | None:
    if not isinstance(args, dict) or args.get("type") != "object":
        return None
    props, required = args.get("properties"), args.get("required", [])
    if not isinstance(props, dict) or not isinstance(required, list):
        return None
    if not all(NAME.match(str(k)) for k in props) or not set(required) <= set(props):
        return None
    return {"type": "object", "properties": props, "required": required,
            "additionalProperties": False}  # fmt: skip


def _apply(app: str, apply: Any, args: dict) -> dict | None:
    """A change's write route when it is one of the app's own (under `/api/<app>/`, every place a
    required arg), else None: the draft is then shown but can't be applied. Kubernetes changes
    apply through the action pipeline, never this way."""
    if (
        app != "kubernetes" and isinstance(apply, dict)
        and apply.get("method") in ("POST", "PUT", "PATCH", "DELETE")
        and API_PATH.match(path := str(apply.get("path")))
        and path.startswith(f"/api/{app}/")
        and set(PLACE.findall(path)) <= set(args["required"])
    ):  # fmt: skip
        return {"method": apply["method"], "path": path}
    return None


def checked(app: str, pack: Any) -> dict | None:
    """The pack with only the tools and changes the Assistant can run safely, or None."""
    if not isinstance(pack, dict) or pack.get("app") != app:
        return None
    tools, changes = [], []
    for t in pack.get("tools") or []:
        if not isinstance(t, dict) or not isinstance(how := t.get("shape"), dict):
            continue
        keep, limit = how.get("keep"), how.get("limit")
        if (
            NAME.match(str(t.get("name"))) and t.get("method") == "GET"
            and API_PATH.match(str(t.get("path"))) and (args := _schema(t.get("args_schema")))
            and set(PLACE.findall(t["path"])) <= set(args["required"])
            and isinstance(keep, list) and keep and all(isinstance(k, str) for k in keep)
            and isinstance(limit, int) and 1 <= limit <= 200
        ):  # fmt: skip
            tools.append({**t, "args_schema": args, "description": str(t.get("description"))[:500]})
    for c in pack.get("changes") or []:
        plan = c.get("plan") if isinstance(c, dict) else None
        if (
            isinstance(plan, dict) and NAME.match(str(c.get("kind"))) and plan.get("method") == "POST"
            and API_PATH.match(str(plan.get("path"))) and plan["path"].endswith("/plan")
            and (args := _schema(c.get("args_schema")))
            and set(PLACE.findall(plan["path"])) <= set(args["required"])
            and "then" not in args["properties"]
        ):  # fmt: skip
            changes.append({**c, "args_schema": args, "description": str(c.get("description"))[:500],
                            "apply": _apply(app, c.get("apply"), args),
                            "destructive": c.get("destructive") is not False})  # fmt: skip
    return {"app": app, "summary": str(pack.get("summary") or "")[:1000],
            "instructions": str(pack.get("instructions") or "")[:4000],
            "tools": tools[:30], "changes": changes[:30]}  # fmt: skip


def fill(path: str, args: dict) -> tuple[str, dict]:
    """`path` with its `{places}` filled, each value one quoted segment, and the args left over.
    ValueError for a missing value, `.`, `..`, `/` or `\\` (a value can't move the call)."""

    def one(match: re.Match[str]) -> str:
        value = args.get(match[1])
        text = "" if value is None or isinstance(value, (dict, list)) else str(value)
        if text in ("", ".", "..") or "/" in text or "\\" in text:
            raise ValueError(f"{match[1]} can't be {text!r}")
        return quote(text, safe="")

    filled = PLACE.sub(one, path)
    used = set(PLACE.findall(path))
    return filled, {k: v for k, v in args.items() if k not in used}


def args_problem(schema: dict, args: Any, *, flat: bool) -> str | None:
    """Why `args` don't fit the tool's schema (the app checks them again), or None."""
    if not isinstance(args, dict):
        return "The arguments must be an object."
    if unknown := set(args) - set(schema["properties"]):
        return f"Unknown arguments: {', '.join(sorted(unknown))}."
    if missing := [r for r in schema["required"] if args.get(r) in (None, "")]:
        return f"Missing arguments: {', '.join(missing)}."
    fixed = {
        k: s["const"]
        for k, s in schema["properties"].items()
        if isinstance(s, dict) and "const" in s
    }
    if wrong := sorted(k for k, v in fixed.items() if k in args and args[k] != v):
        return f"These arguments must stay as the tool gives them: {', '.join(wrong)}."
    if flat and any(isinstance(v, (dict, list)) for v in args.values()):
        return "A read tool takes plain values only."
    return None
