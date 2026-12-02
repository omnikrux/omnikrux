"""What each provider can grant, and the scopes that ask for it (contract section 1)."""

from collections.abc import Iterable
from dataclasses import dataclass

NEEDS = ("mail.read", "mail.send", "calendar")
OAUTH_PROVIDERS = ("microsoft", "google")
TITLES = {"microsoft": "Microsoft", "google": "Google", "imap": "IMAP", "caldav": "CalDAV"}
GRANTABLE = {
    "microsoft": set(NEEDS),
    "google": set(NEEDS),
    "imap": {"mail.read", "mail.send"},
    "caldav": {"calendar"},
}
_GOOGLE = "https://www.googleapis.com/auth/"
SCOPES = {
    "microsoft": {
        "mail.read": "Mail.ReadWrite",
        "mail.send": "Mail.Send",
        "calendar": "Calendars.ReadWrite",
    },
    "google": {
        "mail.read": _GOOGLE + "gmail.modify",
        "mail.send": _GOOGLE + "gmail.send",
        "calendar": _GOOGLE + "calendar",
    },
}
ALWAYS = {
    "microsoft": ("offline_access", "openid", "email", "User.Read"),
    "google": ("openid", "email"),
}


def ordered(needs: Iterable[str]) -> list[str]:
    wanted = set(needs)
    return [need for need in NEEDS if need in wanted]


def scopes_for(provider: str, needs: Iterable[str]) -> list[str]:
    return [SCOPES[provider][need] for need in ordered(needs)] + list(ALWAYS[provider])


def needs_granted(provider: str, scopes: Iterable[str]) -> list[str]:
    """The needs a token's granted scopes cover. Microsoft answers scopes in any case and may
    answer them as full resource URIs (https://graph.microsoft.com/Mail.Send)."""

    def last(scope: str) -> str:
        return scope.lower().rsplit("/", 1)[-1]

    have = {last(scope) for scope in scopes}
    return [need for need, scope in SCOPES[provider].items() if last(scope) in have]


@dataclass(frozen=True)
class OAuthEndpoints:
    authorize: str
    token: str


MICROSOFT = OAuthEndpoints(
    "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
    "https://login.microsoftonline.com/common/oauth2/v2.0/token",
)
GOOGLE = OAuthEndpoints(
    "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
)
ENDPOINTS = {"microsoft": MICROSOFT, "google": GOOGLE}
GOOGLE_REVOKE = "https://oauth2.googleapis.com/revoke"
