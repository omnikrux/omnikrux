"""What may be sent to a provider (spec D18).

A local engine gets everything. A remote one gets only the apps in its allowlist, and Email and
Calendar contents only after the consent is recorded (who, when). Withdrawing it ends it on the
next turn, because every turn asks here."""

from omnikrux.assistant.models import Provider

SENSITIVE = ("email", "calendar")
APPS = ("kubernetes", "monitoring", "email", "calendar", "infra", "secops", "compliance")
DEFAULT_ALLOW = [a for a in APPS if a not in SENSITIVE] + ["hub"]


def refusal(provider: Provider, app: str) -> str | None:
    """None when `app`'s data may go to this provider, else the sentence to show."""
    if provider.local:
        return None
    if app not in provider.data_allow and app not in SENSITIVE:
        return f"{provider.name} is not allowed to see {app} data."
    if app in SENSITIVE and (app not in provider.data_allow or provider.mail_consent_at is None):
        return (
            f"{app.capitalize()} contents are not sent to {provider.name} until an admin "
            "records consent for it."
        )
    return None
