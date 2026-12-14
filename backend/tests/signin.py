"""Signed in by default: a break-glass administrator with a session, for tests that are not
about signing in. The hub still checks every request; the test only holds a real session."""

from fastapi.testclient import TestClient

from omnikrux.hub.people.credentials import hash_password, new_totp_key
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import HEADER, Grant, Identity

USERNAME = "admin"
PASSWORD = "a long test password"
PASSWORD_HASH = hash_password(PASSWORD)  # once per run: scrypt is slow on purpose
TOTP_KEY = new_totp_key()


async def session_for(people) -> str:
    """The session secret of the break-glass administrator, created on first use."""
    user = await people.break_glass()
    if user is None:
        user = await people.create_break_glass(USERNAME, PASSWORD_HASH, TOTP_KEY, 0)
    return await people.start_session(user.id, "break_glass")


def sign_in(client: TestClient) -> str:
    """Give a started hub TestClient a signed-in session cookie."""
    secret = client.portal.call(lambda: session_for(client.app.state.people))
    client.cookies.set(SESSION_COOKIE, secret)
    return secret


class SignedInClient(TestClient):
    """A hub TestClient that is signed in once it has started."""

    def __enter__(self):
        client = super().__enter__()
        sign_in(client)
        return client


class SignedIn:
    """Around a served hub: requests to `port` without a cookie or bearer carry `secret`,
    like a browser that signed in. `secret` is filled in once the hub has started."""

    def __init__(self, app, port: int) -> None:
        self.app, self.port, self.secret = app, port, None

    async def __call__(self, scope, receive, send):
        served_here = (scope.get("server") or (None, None))[1] == self.port
        if self.secret and scope["type"] in ("http", "websocket") and served_here:
            names = {name for name, _ in scope["headers"]}
            if b"cookie" not in names and b"authorization" not in names:
                cookie = f"{SESSION_COOKIE}={self.secret}".encode()
                scope = {**scope, "headers": [*scope["headers"], (b"cookie", cookie)]}
        await self.app(scope, receive, send)


def as_person(
    app: str, role: str | None = "admin", person: str = "u-ada", email: str | None = None
) -> dict[str, str]:
    """For an app's own tests: the identity header the hub adds for a signed-in person with
    `role` on `app` (none: signed in with no grant there)."""
    grants = (Grant(role, app),) if role else ()
    who = Identity("user", person, person, person, "sso", grants, email)
    return {HEADER: who.encode()}
