"""Two ways back from a shell in the hub's container, both audited:

`python -m omnikrux.hub reset-break-glass`: a new password and authenticator key for the
break-glass administrator; ends its sessions.
`python -m omnikrux.hub compliance-off`: turns compliance mode off, for when nobody can sign in
to do it (for example over plain HTTP)."""

import asyncio
import getpass
from collections.abc import Callable
from datetime import UTC, datetime

from omnikrux.audit.store import AppAuditEntry, AuditLog
from omnikrux.clusters.registry import ClusterRegistry
from omnikrux.config import Settings, load_settings
from omnikrux.db import HUB_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.hub.people.credentials import (
    hash_password,
    new_totp_key,
    otpauth,
    password_problem,
    totp_step,
)
from omnikrux.hub.people.store import People
from omnikrux.security.secrets import SecretBox

SHELL = "shell in the hub container"


async def reset(settings: Settings, ask: Callable[[str], str], say: Callable[[str], None]) -> int:
    engine = make_engine(settings.db_url)
    try:
        await init_db(engine, (HUB_CHAIN,))
        sessionmaker = make_sessionmaker(engine)
        box = SecretBox.from_settings(settings)
        people = People(sessionmaker, box)
        user = await people.break_glass()
        if user is None:
            say("OmniKrux is not set up yet: use the setup code from the log in the browser.")
            return 1
        password = ask(f"New password for {user.subject}: ")
        if problem := password_problem(password, user.subject):
            say(problem)
            return 1
        if ask("The same password again: ") != password:
            say("The passwords don't match. Nothing changed.")
            return 1
        key = new_totp_key()
        say(f"Add this key to your authenticator app: {key}")
        say(f"Or open this link on the phone: {otpauth(key, 'break-glass')}")
        step = totp_step(key, ask("The 6-digit code it shows: "))
        if step is None:
            say("That code doesn't match. Nothing changed.")
            return 1
        audit = AuditLog(sessionmaker, ClusterRegistry(sessionmaker, box))
        audit.stream = await people.strict()  # setting 5: on, this record goes to stdout too
        record = await audit.begin_app(
            AppAuditEntry(
                actor=SHELL,
                app="hub",
                action="break_glass_reset",
                kind="Sign-in",
                name=user.subject,
            )
        )
        try:
            await people.reset_break_glass(hash_password(password), key, step)
        except Exception as exc:
            await audit.finish(record, "failed", f"Couldn't save it ({type(exc).__name__}).")
            raise
        await audit.finish(record, "succeeded")
        say(
            "Done. The old password and key no longer work, and its sessions and service tokens ended."
        )
        return 0
    finally:
        await engine.dispose()


async def compliance_off(
    settings: Settings, ask: Callable[[str], str], say: Callable[[str], None]
) -> int:
    from omnikrux.hub.compliance import CONFIRM, NAME

    engine = make_engine(settings.db_url)
    try:
        await init_db(engine, (HUB_CHAIN,))
        sessionmaker = make_sessionmaker(engine)
        box = SecretBox.from_settings(settings)
        people = People(sessionmaker, box)
        if not await people.strict():
            say("Compliance mode is already off. Nothing changed.")
            return 1
        reason = ask("Why is compliance mode turned off? ").strip()[:500]
        if not reason:
            say("Say why. Nothing changed.")
            return 1
        if ask(f"Type {CONFIRM} to confirm: ").strip().lower() != CONFIRM:
            say("Not confirmed. Nothing changed.")
            return 1
        audit = AuditLog(sessionmaker, ClusterRegistry(sessionmaker, box))
        audit.stream = True  # on until this change: its record goes to stdout too
        entry = AppAuditEntry(SHELL, "hub", "compliance_off", "Setting", NAME, {"reason": reason})
        record = await audit.begin_app(entry)
        value = {
            "on": False,
            "scan_id": None,
            "changed_at": datetime.now(UTC).isoformat(),
            "changed_by": SHELL,
            "reason": reason,
        }
        try:
            await people.save_compliance(value)
        except Exception as exc:
            await audit.finish(record, "failed", f"Couldn't save it ({type(exc).__name__}).")
            raise
        await audit.finish(record, "succeeded")
        say("Done. Restart the hub container so the running hub reads it.")
        return 0
    finally:
        await engine.dispose()


def main(
    settings: Settings | None = None,
    ask: Callable[[str], str] = getpass.getpass,
    say: Callable[[str], None] = print,
    command=reset,
) -> int:
    try:
        return asyncio.run(command(settings or load_settings(), ask, say))
    except (EOFError, KeyboardInterrupt):  # Ctrl-D, Ctrl-C or no terminal: stop before any change
        say("Cancelled. Nothing changed.")
        return 1
