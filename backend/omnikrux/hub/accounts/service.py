"""What the hub does with accounts beyond storing them: the needs a sign-in asks for, which apps
miss a need, and lending short-lived sign-ins to apps (contract section 2)."""

import asyncio
import contextlib
import logging
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import Request

from omnikrux.hub import APP_NEEDS
from omnikrux.hub.accounts.nextcloud import NextcloudSignIns
from omnikrux.hub.accounts.oauth import OAuthError, SignIns, TokenSet, refresh
from omnikrux.hub.accounts.providers import GRANTABLE, OAUTH_PROVIDERS, TITLES, ordered
from omnikrux.hub.accounts.store import Account, AccountStore
from omnikrux.hub.apps import AppDirectory
from omnikrux.hub.notify.notices import Notices, iso
from omnikrux.hub.people.store import People, Person
from omnikrux.security.identity import HEADER, Identity, identity_of, signed_out

log = logging.getLogger(__name__)

LEND_MARGIN = timedelta(minutes=5)  # a lent token has at least this long left
SETTINGS_LINK = "/#/settings/mail-accounts"
HUB = ("hub", "OmniKrux")  # the hub's own use: the Email channel
VERBS = {
    "mail.read": "read mail from",
    "mail.send": "send mail from",
    "calendar": "use the calendar of",
}


def who_uses(account: Account, users: list[dict]) -> list[str]:
    """The ids of the people who may use the account now (E18: who can claim a mail in it)."""
    return [
        u["id"]
        for u in users
        if (None if u["kind"] == "break_glass" else u["id"]) == account.owner_id
        or any(
            (s["kind"] == "user" and s["id"] == u["id"])
            or (s["kind"] == "group" and s["id"] in u["groups"])
            for s in account.shared_with
        )
    ]


class LendError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class AccountService:
    def __init__(
        self,
        store: AccountStore,
        http: httpx.AsyncClient,
        directory: AppDirectory,
        notices: Notices,
        people: People,
    ) -> None:
        self.store = store
        self.http = http
        self.directory = directory
        self.notices = notices
        self.people = people
        self.signins = SignIns()
        self.nextcloud = NextcloudSignIns()
        self._tokens: dict[str, TokenSet] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def title(self, app_id: str) -> str:
        if app_id == HUB[0]:
            return HUB[1]
        app = self.directory.get(app_id)
        return app.title if app else app_id

    def wanted(self, account: Account | None = None) -> list[str]:
        """What a sign-in asks for: every registered app's needs, plus the account's own when
        signing in again. With no app declaring needs, sending mail (the Email channel)."""
        needs = {need for app in self.directory.apps() for need in app.needs}
        if account is not None:
            needs |= set(account.needs)
        return ordered(needs) or ["mail.send"]

    def out(self, account: Account) -> dict:
        """The browser's shape (no secret)."""
        missing = []
        for app in self.directory.apps():
            lacking = (GRANTABLE[account.provider] & set(app.needs)) - set(account.needs)
            if lacking:
                missing.append({"id": app.id, "title": app.title, "needs": ordered(lacking)})
        return {
            "id": account.id,
            "provider": account.provider,
            "address": account.address,
            "name": account.name,
            "state": account.state,
            "needs": account.needs,
            "missing": missing,
            "used_by": [{"id": app, "title": self.title(app)} for app in account.used_by],
            "last_used_at": iso(account.last_used_at),
            "last_error": account.last_error,
            "server": account.server,
            "signin": (account.server or {}).get("signin")
            or (account.provider if account.provider in OAUTH_PROVIDERS else "password"),
        }

    async def person(self, request: Request) -> Person:
        """The signed-in person on the public port; 401 for no one."""
        person = await self.people.person_of(identity_of(request))
        if person is None:
            raise signed_out()
        return person

    async def person_for_app(self, request: Request) -> Person | None:
        """On the internal port: the person an app asks for (the identity it was given), or
        None for the app's own background work."""
        header = request.headers.get(HEADER)
        if header is None:
            return None
        try:
            identity = Identity.decode(header)
        except (ValueError, TypeError, KeyError):
            raise LendError(400, "bad_identity", "The person on this request can't be read.")
        person = await self.people.person_of(identity)
        if person is None:  # gone since: they may use nothing
            return Person("", frozenset(), False)
        return person

    async def usable(self, request: Request) -> list[Account]:
        """The accounts the signed-in person may use: theirs and those shared with them."""
        person = await self.person(request)
        return [a for a in await self.store.list() if a.usable_by(person)]

    async def accounts_for(self, app_id: str, person: Person | None = None) -> list[dict]:
        """The contract's shape: accounts that can grant at least one of the app's needs; with a
        person, only those they may use."""
        app = self.directory.get(app_id)
        wants = set(app.needs) & APP_NEEDS.get(app_id, set()) if app else set()
        listed = []
        users = [u for u in await self.people.users() if u["kind"] != "removed"]
        for account in await self.store.list():
            grantable = GRANTABLE[account.provider] & wants
            if not grantable or (person is not None and not account.usable_by(person)):
                continue
            listed.append(
                {
                    "id": account.id,
                    "provider": account.provider,
                    "address": account.address,
                    "name": account.name,
                    "state": account.state,
                    "needs": account.needs,
                    "missing": ordered(grantable - set(account.needs)),
                    "mine": person is not None and account.owned_by(person),
                    "people": who_uses(account, users),
                }
            )
        return listed

    def remember(self, account_id: str, tokens: TokenSet) -> None:
        self._tokens[account_id] = tokens

    def lock(self, account_id: str) -> asyncio.Lock:
        """Held while an account's tokens change (a refresh, or a sign-in again)."""
        return self._locks.setdefault(account_id, asyncio.Lock())

    def drop(self, account_id: str) -> None:
        # shortcut: the lock stays (one idle Lock per removed account until a restart), so a
        # refresh still running and a new request can never hold two different locks.
        self._tokens.pop(account_id, None)

    async def lend(
        self, account_id: str, app_id: str, need: str, person: Person | None = None
    ) -> dict:
        """`person`: the caller an app lends for, who must be allowed to use the account. None
        is the app's own background work (a sync, a reminder), which shows no one the result."""
        account = await self.store.get(account_id)
        if account is None or (person is not None and not account.usable_by(person)):
            raise LendError(404, "account_not_found", "This account isn't connected any more.")
        app = self.directory.get(app_id)
        declared = (
            {"mail.send"}
            if app_id == HUB[0]
            else set(app.needs) & APP_NEEDS.get(app_id, set())
            if app
            else set()
        )
        if need not in declared:
            raise LendError(
                403,
                "need_not_declared",
                f"{self.title(app_id)} didn't say it needs to {VERBS[need]} accounts.",
            )
        if need not in account.needs:
            raise LendError(
                403,
                "need_not_granted",
                f"Sign in again in Settings to let {self.title(app_id)} {VERBS[need]} "
                "this account.",
            )
        if account.provider in OAUTH_PROVIDERS:
            tokens = await self._token(account)
            answer = {
                "kind": "oauth",
                "provider": account.provider,
                "access_token": tokens.access_token,
                "expires_at": iso(tokens.expires_at),
                "address": account.address,
            }
        else:
            server = account.server or {}
            secret = await self.store.secret(account.id)
            answer = {
                "kind": "password",
                "provider": account.provider,
                "address": account.address,
                "username": server.get("username", account.address),
                "password": secret["password"],
            } | {key: server[key] for key in ("imap", "smtp", "caldav") if key in server}
            if "cert_sha256" in secret:  # contract: the pin rides inside imap and smtp
                for part in ("imap", "smtp"):
                    if part in answer:
                        answer[part] = answer[part] | {"fingerprint": secret["cert_sha256"]}
        await self.store.mark_used(account.id, app_id)
        return answer

    async def _token(self, account: Account) -> TokenSet:
        # One refresh at a time per account: Microsoft rotates the refresh token, and two
        # parallel refreshes would race to save it.
        async with self.lock(account.id):
            cached = self._tokens.get(account.id)
            if cached and cached.expires_at - datetime.now(UTC) > LEND_MARGIN:
                return cached
            title = TITLES[account.provider]
            current = await self.store.get(account.id)
            if current is None:
                self.drop(account.id)
                raise LendError(404, "account_not_found", "This account isn't connected any more.")
            expired = LendError(
                409,
                "sign_in_expired",
                f"{title} sign-in for {account.address} expired. Sign in again in Settings.",
            )
            if current.state == "sign_in_expired":
                raise expired
            client = await self.store.client(account.provider)
            if client is None or client[1] is None:
                raise LendError(
                    409,
                    "client_not_set",
                    f"The {title} client ID and secret are not set in Settings.",
                )
            secret = await self.store.secret(account.id)
            try:
                tokens = await refresh(
                    self.http,
                    account.provider,
                    client[0],
                    client[1],
                    secret["refresh_token"],
                    current.needs,
                )
            except OAuthError as exc:
                if exc.code == "invalid_grant":
                    self._tokens.pop(account.id, None)  # a revoked grant lends nothing more
                    before = await self.store.set_state(account.id, "sign_in_expired", exc.message)
                    if before != "sign_in_expired":
                        await self.notices.add(
                            "hub",
                            f"{title} sign-in for {account.address} expired",
                            None,
                            SETTINGS_LINK,
                            "warning",
                            account.id,
                        )
                    raise expired from None
                await self.store.set_state(account.id, "unreachable", exc.message)
                raise LendError(502, "provider_unreachable", exc.message) from None
            if tokens.refresh_token and tokens.refresh_token != secret["refresh_token"]:
                await self.store.save_refresh_token(account.id, tokens.refresh_token)
            if current.state != "connected":
                with contextlib.suppress(KeyError):
                    await self.store.set_state(account.id, "connected")
            # Removed while the refresh ran: caching now would bring back what drop() cleared.
            if await self.store.get(account.id) is None:
                self.drop(account.id)
                raise LendError(404, "account_not_found", "This account isn't connected any more.")
            self._tokens[account.id] = tokens
            return tokens
