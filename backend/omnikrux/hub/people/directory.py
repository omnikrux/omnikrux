"""The sign-in provider's directory, read only: its people and groups, so the Compliance app counts
everyone, not only who signed in. OmniKrux never writes, invites or disables anything there.
Read once a day and on "Read now", one read at a time; a failed read keeps the last good list.
The credentials are stored encrypted and never leave the hub: not in answers, logs, audit or facts."""

import asyncio
import base64
import json
import logging
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlsplit

import google.auth.crypt
import google.auth.jwt
import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.hub.api import audited_change
from omnikrux.hub.models import HubSetting, UserRecord
from omnikrux.stamp import guard

log = logging.getLogger(__name__)
router = APIRouter()

CONFIG_KEY = "directory"
READ_KEY = "directory_read"
# shortcut: a read stops (and fails, keeping the last list) past 50,000 people or groups, and
# reads each group's members with its own calls; page by delta queries when a customer is larger.
CAP = 50_000
DAY = timedelta(days=1)
CHECK_SECONDS = 3600
GRAPH = "https://graph.microsoft.com/v1.0"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_DIRECTORY = "https://admin.googleapis.com/admin/directory/v1"
GOOGLE_SCOPES = " ".join(
    "https://www.googleapis.com/auth/admin.directory." + s
    for s in ("user.readonly", "group.readonly")
)
# Entra and Keycloak may reuse the sign-in app's client and secret; the others need their own.
REUSES_SIGN_IN = {"entra", "keycloak"}
TENANT = re.compile(r"[A-Za-z0-9.-]{1,100}")


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _now() -> datetime:
    return datetime.now(UTC)


class DirectoryError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _origin(issuer: str) -> str:
    parts = urlsplit(issuer)
    return f"{parts.scheme}://{parts.netloc}"


def _said(body: Any) -> str | None:
    """The provider's own short reason in an error answer, if it gave one."""
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    for said in (
        body.get("error_description"),
        error.get("message") if isinstance(error, dict) else error,
        body.get("errorSummary"),
        body.get("detail"),
    ):
        if isinstance(said, str) and said:
            return said  # cut only after the secret is scrubbed
    return None


def _person(
    pid: Any, email: Any, name: Any, active: bool, groups: list[str]
) -> dict[str, Any] | None:
    if not isinstance(pid, str) or not pid:
        return None
    email = email if isinstance(email, str) and "@" in email else None
    name = name if isinstance(name, str) and name.strip() else email or pid
    return {"id": pid, "email": email, "name": name.strip(), "active": active, "groups": groups}


class Reader:
    """One read against one provider. `secret` is only used here and scrubbed from messages."""

    def __init__(self, http: httpx.AsyncClient, secret: str | None) -> None:
        self._http = http
        self._secret = secret

    def _clean(self, text: str) -> str:
        return text.replace(self._secret, "[secret]") if self._secret else text

    async def _call(self, method: str, url: str, **options: Any) -> tuple[httpx.Response, Any]:
        try:
            answer = await self._http.request(method, url, **options)
        except httpx.HTTPError as exc:
            raise DirectoryError(f"The directory didn't answer ({type(exc).__name__}).") from None
        try:
            body = answer.json()
        except ValueError:
            body = None
        if answer.status_code != 200:
            said = _said(body)
            said = said and self._clean(said)[:200].rstrip(".") + "."
            hint = (
                " Check the permissions granted to OmniKrux."
                if answer.status_code
                in (
                    401,
                    403,
                )
                else ""
            )
            raise DirectoryError(
                self._clean(
                    f"The directory answered {answer.status_code}"
                    + (f": {said}" if said else ".")
                    + hint
                )
            )
        if body is None:
            raise DirectoryError("The directory's answer isn't JSON.")
        return answer, body

    async def token(self, url: str, form: dict[str, str]) -> str:
        _, body = await self._call("POST", url, data=form, headers={"Accept": "application/json"})
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str):
            raise DirectoryError("The provider sent no access token.")
        return token

    async def every(
        self,
        url: str,
        headers: dict[str, str],
        params: dict[str, str] | None,
        items: Callable[[Any], Any],
        after: Callable[[httpx.Response, Any, dict[str, str] | None, list], Any],
        base: str,
    ) -> list[dict[str, Any]]:
        """Every page to the end. `after` gives the next (url, params) or None; a next page must
        stay under `base`, so the credentials never go to another address."""
        found: list[dict[str, Any]] = []
        for _ in range(1000):  # an endless chain of empty pages still ends
            answer, body = await self._call("GET", url, headers=headers, params=params)
            page = items(body)
            if not isinstance(page, list):
                raise DirectoryError("The directory's answer isn't a list of entries.")
            found += [p for p in page if isinstance(p, dict)]
            if len(found) > CAP:
                raise DirectoryError(f"The directory holds more than {CAP:,} entries.")
            following = after(answer, body, params, page)
            if following is None:
                return found
            url, params = following
            if not isinstance(url, str) or not url.startswith(base):
                raise DirectoryError("The directory sent a next page at another address.")
        raise DirectoryError("The directory keeps sending pages.")


def _by_link(answer: httpx.Response, body: Any, params: Any, page: list) -> Any:
    """Microsoft Graph's @odata.nextLink, or Okta's Link header: the whole next address."""
    link = body.get("@odata.nextLink") if isinstance(body, dict) else None
    link = link or answer.links.get("next", {}).get("url")
    return (link, None) if link else None


def _member_index(members: dict[str, list[dict[str, Any]]]) -> dict[str, list[str]]:
    groups_of: dict[str, list[str]] = defaultdict(list)
    for gid, rows in members.items():
        for row in rows:
            if isinstance(row.get("id"), str):
                groups_of[row["id"]].append(gid)
    return groups_of


Read = tuple[list[dict[str, Any]], dict[str, str]]


async def _members(groups: dict[str, str], read: Callable[[str], Any]) -> dict[str, list[str]]:
    return _member_index({gid: await read(quote(gid, safe="")) for gid in groups})


async def read_entra(reader: Reader, issuer: str, client_id: str, secret: str, _: Any) -> Read:
    parts = urlsplit(issuer)
    tenant = parts.path.strip("/").split("/")[0]
    if parts.hostname not in (
        "login.microsoftonline.com",
        "sts.windows.net",
    ) or not TENANT.fullmatch(tenant):
        # shortcut: Entra's global cloud only; add the national clouds' Graph addresses on request.
        raise DirectoryError("Only Microsoft Entra ID in the global cloud can be read.")
    token = await reader.token(
        f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": secret,
            "scope": "https://graph.microsoft.com/.default",
        },
    )
    headers = {"Authorization": f"Bearer {token}"}

    async def graph(path: str, select_: str) -> list[dict[str, Any]]:
        params = {"$select": select_, "$top": "999"}
        return await reader.every(
            f"{GRAPH}/{path}", headers, params, lambda b: b.get("value"), _by_link, GRAPH + "/"
        )

    users = await graph("users", "id,displayName,mail,userPrincipalName,accountEnabled,userType")
    groups = {
        g["id"]: g.get("displayName") or g["id"]
        for g in await graph("groups", "id,displayName")
        if isinstance(g.get("id"), str)
    }
    groups_of = await _members(groups, lambda gid: graph(f"groups/{gid}/transitiveMembers", "id"))
    people = [
        _person(
            u.get("id"),
            u.get("mail") or u.get("userPrincipalName"),
            u.get("displayName"),
            u.get("accountEnabled") is True,
            groups_of.get(u.get("id"), []),
        )
        for u in users
        if u.get("userType") != "Guest"  # external guests (auditors among them) never count
    ]
    return [p for p in people if p], groups


async def read_google(reader: Reader, issuer: str, client_id: str, secret: str, admin: Any) -> Read:
    info = google_key(secret)
    now = int(time.time())
    claims = {
        "iss": info["client_email"],
        "sub": admin,
        "scope": GOOGLE_SCOPES,
        "aud": GOOGLE_TOKEN,
        "iat": now,
        "exp": now + 600,
    }
    signer = google.auth.crypt.RSASigner.from_service_account_info(info)
    token = await reader.token(
        GOOGLE_TOKEN,
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": google.auth.jwt.encode(signer, claims).decode(),
        },
    )
    headers = {"Authorization": f"Bearer {token}"}

    async def admin_sdk(path: str, field: str, **params: str) -> list[dict[str, Any]]:
        def after(answer: Any, body: Any, sent: Any, page: list) -> Any:
            more = body.get("nextPageToken")
            return (url, {**params, "pageToken": more}) if isinstance(more, str) else None

        url = f"{GOOGLE_DIRECTORY}/{path}"
        return await reader.every(url, headers, params, lambda b: b.get(field, []), after, url)

    users = await admin_sdk("users", "users", customer="my_customer", maxResults="500")
    groups = {
        g["id"]: g.get("name") or g.get("email") or g["id"]
        for g in await admin_sdk("groups", "groups", customer="my_customer", maxResults="200")
        if isinstance(g.get("id"), str)
    }

    async def members(gid: str) -> list[dict[str, Any]]:
        rows = await admin_sdk(
            f"groups/{gid}/members", "members", maxResults="200", includeDerivedMembership="true"
        )
        return [r for r in rows if r.get("type") == "USER"]

    groups_of = await _members(groups, members)
    people = [
        _person(
            u.get("id"),
            u.get("primaryEmail"),
            (u.get("name") or {}).get("fullName"),
            not u.get("suspended") and not u.get("archived"),
            groups_of.get(u.get("id"), []),
        )
        for u in users
    ]
    return [p for p in people if p], groups


async def read_okta(reader: Reader, issuer: str, client_id: str, secret: str, _: Any) -> Read:
    base = _origin(issuer)
    headers = {"Authorization": f"SSWS {secret}", "Accept": "application/json"}

    async def okta(path: str) -> list[dict[str, Any]]:
        return await reader.every(
            f"{base}/api/v1/{path}",
            headers,
            {"limit": "200"},
            lambda b: b,
            _by_link,
            f"{base}/api/v1/",
        )

    users = await okta("users")  # deprovisioned people are not listed, so they drop out
    groups = {
        g["id"]: (g.get("profile") or {}).get("name") or g["id"]
        for g in await okta("groups")
        if isinstance(g.get("id"), str)
    }
    groups_of = await _members(groups, lambda gid: okta(f"groups/{gid}/users"))
    people = []
    for u in users:
        profile = u.get("profile") or {}
        full = " ".join(n for n in (profile.get("firstName"), profile.get("lastName")) if n)
        people.append(
            _person(
                u.get("id"),
                profile.get("email") or profile.get("login"),
                profile.get("displayName") or full,
                u.get("status") in OKTA_ACTIVE,
                groups_of.get(u.get("id"), []),
            )
        )
    return [p for p in people if p], groups


async def read_keycloak(reader: Reader, issuer: str, client_id: str, secret: str, _: Any) -> Read:
    root, sep, realm = issuer.rstrip("/").rpartition("/realms/")
    if not sep or not realm or "/" in realm:
        raise DirectoryError("The issuer isn't a Keycloak realm (…/realms/<name>).")
    token = await reader.token(
        f"{root}/realms/{realm}/protocol/openid-connect/token",
        {"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret},
    )
    headers = {"Authorization": f"Bearer {token}"}
    admin = f"{root}/admin/realms/{realm}"
    size = 500

    async def keycloak(path: str) -> list[dict[str, Any]]:
        def after(answer: Any, body: Any, sent: Any, page: list) -> Any:
            return (
                (url, {**sent, "first": str(int(sent["first"]) + size)})
                if len(page) == size
                else None
            )

        url = f"{admin}/{path}"
        params = {"first": "0", "max": str(size), "briefRepresentation": "true"}
        return await reader.every(url, headers, params, lambda b: b, after, url)

    users = await keycloak("users")
    # shortcut: top-level groups only; read subgroups when a customer filters on one.
    groups = {
        g["id"]: g.get("name") or g["id"]
        for g in await keycloak("groups")
        if isinstance(g.get("id"), str)
    }
    groups_of = await _members(groups, lambda gid: keycloak(f"groups/{gid}/members"))
    people = [
        _person(
            u.get("id"),
            u.get("email"),
            " ".join(n for n in (u.get("firstName"), u.get("lastName")) if n) or u.get("username"),
            u.get("enabled") is True,
            groups_of.get(u.get("id"), []),
        )
        for u in users
        if not str(u.get("username", "")).startswith("service-account-")
    ]
    return [p for p in people if p], groups


async def read_authentik(reader: Reader, issuer: str, client_id: str, secret: str, _: Any) -> Read:
    url = f"{_origin(issuer)}/api/v3/core/users/"
    headers = {"Authorization": f"Bearer {secret}", "Accept": "application/json"}

    def after(answer: Any, body: Any, sent: Any, page: list) -> Any:
        more = (body.get("pagination") or {}).get("next")
        return (url, {**sent, "page": str(more)}) if isinstance(more, int) and more > 0 else None

    users = await reader.every(
        url, headers, {"page": "1", "page_size": "100"}, lambda b: b.get("results"), after, url
    )
    groups: dict[str, str] = {}
    people = []
    for u in users:
        if u.get("type", "internal") != "internal":  # external, service accounts
            continue
        mine = [g for g in u.get("groups_obj") or [] if isinstance(g, dict) and g.get("pk")]
        groups |= {str(g["pk"]): g.get("name") or str(g["pk"]) for g in mine}
        # Authentik's default sub is the user's hashed id, which the API calls uid.
        people.append(
            _person(
                u.get("uid"),
                u.get("email"),
                u.get("name") or u.get("username"),
                u.get("is_active") is True,
                [str(g["pk"]) for g in mine],
            )
        )
    return [p for p in people if p], groups


# Okta statuses of someone who can sign in (STAGED and PROVISIONED have not activated yet).
OKTA_ACTIVE = ("ACTIVE", "PASSWORD_EXPIRED", "LOCKED_OUT", "RECOVERY")

READERS = {
    "entra": read_entra,
    "google": read_google,
    "okta": read_okta,
    "keycloak": read_keycloak,
    "authentik": read_authentik,
}


def google_key(secret: str) -> dict[str, Any]:
    """The service account key's fields this needs, or DirectoryError."""
    try:
        info = json.loads(secret)
        google.auth.crypt.RSASigner.from_service_account_info(info)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise DirectoryError(
            "That isn't a Google service account key (the JSON file Google gives)."
        ) from None
    if not isinstance(info.get("client_email"), str):
        raise DirectoryError("The service account key has no client_email.")
    return info


class Directory:
    """The saved credentials and the last read, in hub settings, for the current sign-in provider
    only: a config or read made for another provider or issuer counts as none."""

    def __init__(self, sessionmaker, box, people, http: httpx.AsyncClient, audit) -> None:
        self._sessionmaker = sessionmaker
        self._box = box
        self._people = people
        self._http = http
        self._audit = audit
        self.reading = asyncio.Lock()

    async def _get(self, key: str) -> dict[str, Any] | None:
        async with self._sessionmaker() as session:
            row = await session.get(HubSetting, key)
        return json.loads(row.value) if row else None

    async def _put(self, key: str, value: dict[str, Any]) -> None:
        async with self._sessionmaker() as session:
            await session.merge(HubSetting(key=key, value=json.dumps(value)))
            await session.commit()

    async def _current(self, key: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """The sign-in settings and the saved `key` when it belongs to them."""
        sso = await self._people.sso()
        saved = await self._get(key)
        same = (
            sso
            and saved
            and (saved.get("provider"), saved.get("issuer")) == (sso["provider"], sso["issuer"])
        )
        return sso, saved if same else None

    async def config(self) -> dict[str, Any] | None:
        """The saved settings without the secret, plus whether one is saved."""
        _, saved = await self._current(CONFIG_KEY)
        if saved is None:
            return None
        return {k: v for k, v in saved.items() if k != "secret_enc"} | {
            "secret_saved": bool(saved.get("secret_enc"))
        }

    async def last(self) -> dict[str, Any] | None:
        _, read = await self._current(READ_KEY)
        return read

    async def save(self, fields: dict[str, Any], secret: str | None) -> None:
        """`secret` None keeps the saved one (only for the same provider and issuer)."""
        sso, saved = await self._current(CONFIG_KEY)
        enc = (
            base64.b64encode(self._box.encrypt(secret.encode())).decode()
            if secret
            else (saved or {}).get("secret_enc")
        )
        value = {"provider": sso["provider"], "issuer": sso["issuer"], **fields, "secret_enc": enc}
        await self._put(CONFIG_KEY, value)

    async def remove(self) -> None:
        async with self.reading, self._sessionmaker() as session:  # never under a running read
            await session.execute(
                delete(HubSetting).where(HubSetting.key.in_([CONFIG_KEY, READ_KEY]))
            )
            await session.commit()

    async def _credentials(self, sso: dict[str, Any], saved: dict[str, Any]) -> tuple[str, str]:
        secret = (
            self._box.decrypt(base64.b64decode(saved["secret_enc"])).decode()
            if saved.get("secret_enc")
            else None
        )
        client_id = saved.get("client_id")
        if saved["provider"] in REUSES_SIGN_IN:
            secret = secret or await self._people.sso_secret()
            client_id = client_id or sso["client_id"]
        return client_id or "", secret or ""

    async def read(self, actor: str, trigger: str) -> None:
        """One read, audited. Raises AuditUnavailable before reading when the log can't be
        written, LookupError when nothing is set up; a failed read is recorded and kept."""
        async with self.reading:
            sso, config = await self._current(CONFIG_KEY)
            if config is None:
                raise LookupError("no directory")
            record = await self._audit.begin_app(
                AppAuditEntry(
                    actor=actor,
                    app="hub",
                    action="directory_read",
                    kind="Directory",
                    name=config["provider"],
                    details={"trigger": trigger},
                )
            )
            last = await self.last() or {"read_at": None, "people": [], "groups": {}}
            base = {"provider": config["provider"], "issuer": config["issuer"]}
            try:
                client_id, secret = await self._credentials(sso, config)
                if not secret:
                    raise DirectoryError("No credentials are saved for the directory.")
                reader = Reader(self._http, secret)
                people, groups = await READERS[config["provider"]](
                    reader, config["issuer"], client_id, secret, config.get("admin_email")
                )
                # Either would count nobody, or the wrong people, and look current.
                if not people:
                    raise DirectoryError(
                        "The directory listed nobody. Check the permissions granted to OmniKrux."
                    )
                if config.get("group") and config["group"] not in groups:
                    raise DirectoryError(
                        "The group chosen for who counts is no longer in the directory. "
                        "Pick another."
                    )
            except Exception as exc:  # noqa: BLE001 (any failure keeps the last good list)
                message = (
                    exc.message
                    if isinstance(exc, DirectoryError)
                    else f"Couldn't read the directory ({type(exc).__name__})."
                )
                if not isinstance(exc, DirectoryError):
                    log.warning("The directory read failed (%s)", type(exc).__name__)
                await self._put(
                    READ_KEY, last | base | {"error": message, "failed_at": _now().isoformat()}
                )
                await self._audit.finish(record, "failed", message)
                return
            await self._put(
                READ_KEY,
                base
                | {
                    "read_at": _now().isoformat(),
                    "error": None,
                    "failed_at": None,
                    "people": people,
                    "groups": groups,
                },
            )
            counted = len(self._who_counts(people, config.get("group")))
            await self._audit.finish(
                record,
                "succeeded",
                f"Read {len(people)} people and {len(groups)} groups; {counted} count.",
            )

    @staticmethod
    def _who_counts(people: list[dict[str, Any]], group: str | None) -> list[dict[str, Any]]:
        """Active people, and with a group set, only its members."""
        return [p for p in people if p["active"] and (not group or group in p["groups"])]

    async def matched(self, people: list[dict[str, Any]], issuer: str) -> dict[str, str]:
        """Directory person id to OmniKrux user id, for everyone in the read: by the provider's
        stable id, else by an email that only one directory person and one user here have, and
        only to a user no one else matched. Missing: never signed in."""
        async with self._sessionmaker() as session:
            users = list(await session.scalars(select(UserRecord).where(UserRecord.kind == "sso")))
        by_id = {u.directory_id or u.subject: u.id for u in users if u.issuer == issuer}
        found = {p["id"]: by_id[p["id"]] for p in people if p["id"] in by_id}
        claimed = set(found.values())
        mine = Counter(u.email.casefold() for u in users if u.email)
        by_email = {
            u.email.casefold(): u.id for u in users if u.email and mine[u.email.casefold()] == 1
        }
        theirs = Counter(p["email"].casefold() for p in people if p["email"])
        for p in people:
            email = (p["email"] or "").casefold()
            user = by_email.get(email)
            if p["id"] not in found and user and user not in claimed and theirs[email] == 1:
                found[p["id"]] = user
        return found

    async def status(self) -> dict[str, Any]:
        """What Settings shows: never a secret."""
        sso = await self._people.sso()
        provider = sso["provider"] if sso else None
        config, read = await self.config(), await self.last()
        people = (read or {}).get("people", [])
        matched = await self.matched(people, sso["issuer"]) if sso else {}
        group = (config or {}).get("group")
        counted = self._who_counts(people, group)
        return {
            "provider": provider,
            "supported": provider in READERS,
            "reuses_sign_in": provider in REUSES_SIGN_IN,
            "settings": config
            and {k: config.get(k) for k in ("client_id", "admin_email", "group", "secret_saved")},
            "reading": self.reading.locked(),
            "read_at": (read or {}).get("read_at"),
            "error": (read or {}).get("error"),
            "failed_at": (read or {}).get("failed_at"),
            "people": len(people),
            "counted": len(counted),
            "signed_in": sum(1 for p in counted if p["id"] in matched),
            "groups": sorted(
                ({"id": k, "name": v} for k, v in ((read or {}).get("groups") or {}).items()),
                key=lambda g: g["name"].casefold(),
            ),
        }

    async def facts(self) -> dict[str, Any] | None:
        """For the Compliance app: the people who count, or None when no directory is set up."""
        config = await self.config()
        if config is None:
            return None
        read = await self.last() or {}
        groups = read.get("groups") or {}
        group = config.get("group")
        counted = self._who_counts(read.get("people", []), group)
        users = await self.matched(read.get("people", []), config["issuer"])
        return {
            "provider": config["provider"],
            "read_at": read.get("read_at"),
            "error": read.get("error"),
            "failed_at": read.get("failed_at"),
            "group": groups.get(group, group) if group else None,
            "people": [{"id": p["id"], "user_id": users.get(p["id"])} for p in counted],
        }

    async def everyone(self) -> dict[str, Any] | None:
        """For the Compliance Access area: the whole last read, disabled people included, each
        with the OmniKrux user matched to them; None when no directory is set up."""
        config = await self.config()
        if config is None:
            return None
        read = await self.last() or {}
        people = read.get("people", [])
        users = await self.matched(people, config["issuer"])
        return {
            "provider": config["provider"],
            "read_at": read.get("read_at"),
            "error": read.get("error"),
            "failed_at": read.get("failed_at"),
            "groups": read.get("groups") or {},
            "people": [p | {"user_id": users.get(p["id"])} for p in people],
        }

    async def due(self) -> bool:
        if self.reading.locked() or await self.config() is None:
            return False
        read = await self.last() or {}
        tries = [
            datetime.fromisoformat(t) for t in (read.get("read_at"), read.get("failed_at")) if t
        ]
        return not tries or _now() - max(tries) >= DAY

    async def run(self) -> None:
        """The daily read: checked every hour."""
        while True:
            await asyncio.sleep(CHECK_SECONDS)
            try:
                if await self.due():
                    await self.read("hub", "daily")
            except Exception as exc:  # noqa: BLE001 (the next hour tries again)
                log.warning("The daily directory read didn't run (%s)", type(exc).__name__)


# Settings, People and roles (the gate: Viewer reads, Admin on OmniKrux changes)


def _directory(request: Request) -> Directory:
    return request.app.state.sso_directory


class DirectoryIn(BaseModel):
    client_id: str | None = Field(default=None, max_length=300)
    admin_email: str | None = Field(default=None, max_length=200)
    group: str | None = Field(default=None, max_length=300)
    secret: str | None = Field(default=None, max_length=20_000)  # a Google key file is ~2 KB
    provider: str | None = Field(
        default=None, max_length=40
    )  # the provider the form was opened for


@router.get("/api/hub/sso/directory")
async def get_directory(request: Request) -> dict[str, Any]:
    return await _directory(request).status()


@router.put("/api/hub/sso/directory")
async def put_directory(body: DirectoryIn | None, request: Request) -> dict[str, Any]:
    """Saves the credentials for the sign-in provider's directory; an empty body removes them
    and the last read."""
    directory = _directory(request)
    if body is None:
        if directory.reading.locked():
            raise _fail(409, "reading", "A read is running. Stop reading when it ends.")
        async with (
            guard("sso_directory"),
            audited_change(request, "directory_change", "Setting", "Directory", None),
        ):
            await directory.remove()
        return await directory.status()
    async with guard("sso_directory"):
        sso = await request.app.state.people.sso()
        if sso is None or sso["provider"] not in READERS:
            raise _fail(
                409, "no_directory", "This sign-in provider has no directory OmniKrux reads."
            )
        provider = sso["provider"]
        if (
            body.provider is not None and body.provider != provider
        ):  # a key for another provider must not be stored
            raise _fail(
                409,
                "changed",
                "The sign-in provider changed since you opened this. Close it and open it again.",
            )
        return await _save_directory(body, request, directory, provider)


async def _save_directory(
    body: DirectoryIn, request: Request, directory: Directory, provider: str
) -> dict[str, Any]:
    saved = await directory.config()
    secret = body.secret.strip() if body.secret and body.secret.strip() else None
    has_secret = bool(secret or (saved and saved["secret_saved"]))
    # Separate values: a field that was not sent keeps what is saved; an empty one clears it.
    fields = {
        k: (
            (getattr(body, k) if k in body.model_fields_set else (saved or {}).get(k)) or ""
        ).strip()
        or None
        for k in ("client_id", "admin_email", "group")
    }
    if provider == "google":
        if not fields["admin_email"] or "@" not in fields["admin_email"]:
            raise _fail(422, "admin_needed", "Give the address of an admin to read as.")
        if secret:
            try:
                google_key(secret)
            except DirectoryError as exc:
                raise _fail(422, "bad_key", exc.message) from None
    if provider not in REUSES_SIGN_IN and not has_secret:
        raise _fail(422, "secret_needed", "Give the credentials for the directory.")
    known = ((await directory.last()) or {}).get("groups", {})
    if (
        fields["group"]
        and fields["group"] not in known
        and fields["group"] != (saved or {}).get("group")
    ):
        raise _fail(422, "unknown_group", "Pick a group from the last read.")
    details = fields | {
        "provider": provider,
        "secret": "new" if secret else ("kept" if has_secret else "none"),
    }
    async with audited_change(request, "directory_change", "Setting", "Directory", details):
        await directory.save(fields, secret)
    return await directory.status()


@router.post("/api/hub/sso/directory/read")
async def read_now(request: Request) -> dict[str, Any]:
    directory = _directory(request)
    if directory.reading.locked():
        raise _fail(409, "reading", "A read is already running.")
    try:
        await directory.read(actor_of(request), "read now")
    except AuditUnavailable as exc:
        raise _fail(503, "audit_unavailable", no_audit_message(exc)) from None
    except LookupError:
        raise _fail(409, "not_set_up", "Save the directory's credentials first.") from None
    return await directory.status()
