"""Identity checks (S5d): OmniKrux's own people and the people of cloud accounts. Pure: no network,
no database. A `None` field was not read, so it gives no finding. Evidence lists names after the
first ": " (`hide_names` relies on that); every other text here is free of names."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

from .base import Hit, hit, register

STALE = timedelta(
    days=90
)  # keys, unused admins and unused tokens; fixed in code, not a setting yet
MAX_ADMINS = 3  # more owners or admins than this is "too many"

register(
    "any",
    [
        ("idn.break-glass-no-totp", "high", "A break-glass account has no authenticator"),
        ("idn.admin-unused", "medium", "An admin has not been seen for 90 days"),
        ("idn.too-many-admins", "low", "Many admins on one app"),
        ("idn.token-unused", "low", "A service token has not been used for 90 days"),
        ("idn.root-used", "critical", "The cloud root account was used in the last 90 days"),
        ("idn.root-keys", "critical", "The cloud root account has access keys"),
        ("idn.root-no-mfa", "critical", "The cloud root account has no multi-factor sign-in"),
        ("idn.user-no-mfa", "high", "Users with a console password and no multi-factor sign-in"),
        ("idn.key-old", "medium", "Access keys older than 90 days"),
        ("idn.key-unused", "low", "Access keys not used for 90 days"),
        ("idn.cloud-admin-unused", "medium", "Admins not used for 90 days"),
        ("idn.cloud-owners", "low", "Many owners in a cloud account"),
        ("idn.guest-owner", "high", "A guest account is an owner"),
    ],
    area="identity",
)

# The topic tabs of the Identity page. S2's code platform checks are listed here too.
TOPICS = {
    "no_mfa": ("idn.break-glass-no-totp", "idn.root-no-mfa", "idn.user-no-mfa",
               "id.owner-no-mfa", "id.member-no-mfa"),
    "old_keys": ("idn.key-old", "id.old-write-key"),
    "unused_admins": ("idn.admin-unused", "idn.token-unused", "idn.key-unused",
                      "idn.cloud-admin-unused"),
    "too_many_owners": ("idn.too-many-admins", "idn.cloud-owners", "idn.guest-owner",
                        "id.too-many-owners", "id.broad-app"),
    "root_used": ("idn.root-used", "idn.root-keys"),
}  # fmt: skip
NAMING = frozenset({"plat.outside-writer"})  # not identity, but it lists people: masked like it
TOPIC_OF = {c: t for t, cs in TOPICS.items() for c in cs}

# What a provider's "not checked" entry stops us judging: those findings stay as they were.
HELD = {
    "mfa": {"idn.user-no-mfa", "idn.root-no-mfa"},
    "key_age": {"idn.key-old"},
    "key_use": {"idn.key-unused", "idn.cloud-admin-unused"},
    "owners": {"idn.cloud-owners"},
    "guests": {"idn.guest-owner"},
    "root": {"idn.root-used", "idn.root-keys", "idn.root-no-mfa"},
    "token_use": {"idn.token-unused"},
}

OMNIKRUX_STEPS = "Open the People page in OmniKrux (Settings, People) and "
CLOUD_STEPS = "Open the IAM page of this cloud account's console and "


def _when(text) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _old(text, now: datetime) -> bool:
    d = _when(text)
    return d is not None and now - d > STALE


def _names(xs: Sequence[str], n: int = 8) -> str:
    return ", ".join(xs[:n]) + (f" and {len(xs) - n} more" if len(xs) > n else "")


def _ev(label: str, names: Sequence[str]) -> str:
    """Evidence: the count first, so it survives the 300 character cut of the names."""
    return f"{len(names)} {label}: {_names(names)}"


def _add(out: list[Hit], cid: str, why: str, evidence: str, steps: str, place: str, path: str = ""):
    out.append(hit(cid, path, None, why, evidence, steps=steps, place=place))


def check_omnikrux(people: Mapping, now: datetime) -> list[Hit]:
    """`people` is the hub's people read: users, grants and tokens, never a secret."""
    out: list[Hit] = []
    users = {
        str(u.get("id")): u for u in people.get("users") or [] if u.get("kind") != "removed"
    }  # a removed person is gone
    label = lambda u: str(u.get("name") or u.get("email") or u.get("id"))
    place = "OmniKrux people"
    nototp = [label(u) for u in users.values() if u.get("kind") == "break_glass" and u.get("totp") is False]  # fmt: skip
    if nototp:
        _add(out, "idn.break-glass-no-totp",
             "A break-glass account is the way in when everything else fails. A stolen password "
             "alone opens it.",
             _ev("without an authenticator", nototp),
             OMNIKRUX_STEPS + "turn on the authenticator for these accounts.", place)  # fmt: skip
    admins: dict[str, set[str]] = {}
    for g in people.get("grants") or []:
        if g.get("role") == "admin" and str(g.get("user_id")) in users:
            admins.setdefault(str(g.get("app")), set()).add(str(g["user_id"]))
    unused: dict[str, list[str]] = {}
    for app, ids in sorted(admins.items()):
        for uid in sorted(ids):
            u = users[uid]
            seen = u.get("last_seen_at") or u.get("created_at")  # never seen: since it was made
            if _old(seen, now):
                unused.setdefault(uid, []).append(app)
        if len(ids) > MAX_ADMINS:
            _add(out, "idn.too-many-admins",
                 "Each admin can change everything in the app, so each is one more account to lose.",
                 _ev(f"admins (more than {MAX_ADMINS})", sorted(label(users[i]) for i in ids)),
                 OMNIKRUX_STEPS + "lower the role of those who do not need Admin.",
                 f"OmniKrux people, {app}", app)  # fmt: skip
    if unused:
        _add(out, "idn.admin-unused",
             "An admin account nobody uses is easy to forget, and nobody notices if it is taken over.",
             _ev("not seen for 90 days", [f'{label(users[u])} ({", ".join(a)})' for u, a in unused.items()]),
             OMNIKRUX_STEPS + "remove the Admin role or the account.", place)  # fmt: skip
    idle = [str(t.get("name") or t.get("id")) for t in people.get("tokens") or []
            if t.get("last_used_at") and _old(t["last_used_at"], now)]  # fmt: skip
    if idle:
        _add(out, "idn.token-unused",
             "A token nobody uses is a way in nobody watches.",
             _ev("unused for 90 days", idle),
             OMNIKRUX_STEPS + "revoke these service tokens.", place)  # fmt: skip
    return out


def omnikrux_not_checked(people: Mapping) -> list[dict]:
    out = [{"check": "sso_mfa", "reason": "Multi-factor sign-in of SSO users is set at your "
            "identity provider, so OmniKrux does not check it."}]  # fmt: skip
    tokens = people.get("tokens") or []
    if tokens and not any(t.get("last_used_at") for t in tokens):
        out.append({"check": "token_use", "reason": "OmniKrux does not record when a service "
                    "token was last used, so unused tokens are not checked."})  # fmt: skip
    return out


def check_cloud(acc: Mapping, now: datetime) -> list[Hit]:
    """One cloud account of the Cloud app's identity read."""
    out: list[Hit] = []
    place = f"Cloud account {acc.get('name') or acc.get('account_id')}"
    steps = CLOUD_STEPS
    root = acc.get("root")
    if root:
        if (seen := _when(root.get("last_used"))) and now - seen <= STALE:
            _add(out, "idn.root-used", "The root account can do anything and cannot be limited. "
                 "Using it for daily work means one stolen password is the end.",
                 f"root last used {root['last_used']}",
                 steps + "stop using the root account; sign in as a named user.", place)  # fmt: skip
        if (root.get("keys") or 0) > 0:
            _add(out, "idn.root-keys", "Access keys of the root account can do anything and are "
                 "never needed.", f"root has {root['keys']} access key(s)",
                 steps + "delete the root access keys.", place)  # fmt: skip
        if root.get("mfa") is False:
            _add(
                out,
                "idn.root-no-mfa",
                "A stolen root password alone gives away the account.",
                "root has no MFA",
                steps + "turn on MFA for the root account.",
                place,
            )
    principals = acc.get("principals") or []
    nomfa = [str(p.get("name")) for p in principals
             if p.get("kind") == "user" and p.get("console") and p.get("mfa") is False]  # fmt: skip
    if nomfa:
        _add(
            out,
            "idn.user-no-mfa",
            "One phished password is enough to sign in to the console.",
            _ev("without MFA", nomfa),
            steps + "ask these users to turn on MFA, or remove their console password.",
            place,
        )
    unseen = any(n.get("check") == "key_use" for n in acc.get("not_checked") or [])
    old, idle = [], []
    for p in principals:
        for k in p.get("keys") or []:
            if not k.get("active"):
                continue
            tag = f"{p.get('name')} (…{k.get('hint')})"
            if _old(k.get("created"), now):
                old.append(tag)
                if k.get("last_used") is None or _old(k["last_used"], now):
                    idle.append(tag)  # shortcut: a key never used counts once it is 90 days old
            elif k.get("last_used") and _old(k["last_used"], now):
                idle.append(tag)
    if old:
        _add(out, "idn.key-old", "A key that never changes is easy to forget, and nobody notices "
             "if it leaks.", _ev("older than 90 days", old),
             steps + "make a new key, move what uses it, then delete the old one.", place)  # fmt: skip
    if idle and not unseen:  # the cloud cannot say when a key was used (GCP): no guess
        _add(
            out,
            "idn.key-unused",
            "A key nobody uses is a way in nobody watches.",
            f"unused for 90 days: {_names(idle)}",
            steps + "delete these keys.",
            place,
        )
    gone = [str(p.get("name")) for p in principals
            if p.get("admin") and p.get("last_used") and _old(p["last_used"], now)]  # fmt: skip
    if gone:
        _add(out, "idn.cloud-admin-unused", "An admin nobody uses is easy to forget, and nobody "
             "notices if it is taken over.", _ev("not used for 90 days", gone),
             steps + "remove the admin rights of these accounts.", place)  # fmt: skip
    gcp = acc.get("provider") == "gcp"
    scopes: dict[str, list[str]] = {}  # owners per project (GCP ids are `<project>#<email>`)
    for p in principals:
        if p.get("owner"):
            scope = str(p.get("id") or "").partition("#")[0].rsplit("/", 1)[-1] if gcp else ""
            names = scopes.setdefault(scope, [])
            if str(p.get("name")) not in names:
                names.append(str(p.get("name")))
    big = [f"{n} ({s})" if s else n for s, ns in scopes.items() if len(ns) > MAX_ADMINS for n in ns]
    if big:
        _add(out, "idn.cloud-owners", "Each owner can change everything, so each is one more "
             "account to lose.",
             _ev(f"owners (more than {MAX_ADMINS} in one {'project' if gcp else 'account'})", big),
             steps + "keep a few owners and give the others a lower role.", place)  # fmt: skip
    guests = list(
        dict.fromkeys(str(p.get("name")) for p in principals if p.get("owner") and p.get("guest"))
    )
    if guests:
        _add(out, "idn.guest-owner", "A guest account is managed by someone else's directory, "
             "and it can change everything here.", _ev("guest owners", guests),
             steps + "remove the Owner role of these guests.", place)  # fmt: skip
    return out


def cloud_not_checked(acc: Mapping) -> list[dict]:
    out = [dict(n) for n in acc.get("not_checked") or [] if isinstance(n, Mapping)]
    if acc.get("provider") == "azure" and not any(n.get("check") == "mfa" for n in out):
        out.append({"check": "mfa", "reason": "Azure multi-factor status needs a paid Entra ID "
                    "license, so it is not checked."})  # fmt: skip
    return out


def unread(acc: Mapping) -> set[str]:
    """Checks whose input came back null: their findings stay as they were, never closed."""
    held: set[str] = set()
    root = acc.get("root")
    if root is None:
        held |= HELD["root"]
    elif root.get("mfa") is None:
        held.add("idn.root-no-mfa")
    ps = acc.get("principals") or []
    users = [p for p in ps if p.get("kind") == "user" and p.get("console")]
    if users and all(p.get("mfa") is None for p in users):
        held.add("idn.user-no-mfa")
    admins = [p for p in ps if p.get("admin")]
    if admins and all(p.get("last_used") is None for p in admins):
        held.add("idn.cloud-admin-unused")
    return held


def held_by(not_checked: Sequence[Mapping]) -> set[str]:
    return set().union(*(HELD.get(str(n.get("check")), set()) for n in not_checked), set())


# --- names for people who may not see them ---------------------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|arn:aws[\w-]*:[^\s,;]+")
_MORE = re.compile(r" and (\d+) more$")


def count_items(evidence: str) -> int:
    """How many people or things an evidence line lists (one when it lists none)."""
    _, sep, tail = evidence.partition(": ")
    if not sep:
        return 1
    if lead := re.match(r"(\d+) ", evidence):  # our own evidence says how many first
        return int(lead[1])
    more = _MORE.search(tail)
    base = tail[: more.start()] if more else tail
    return len(re.split(r",\s+(?![^()]*\))", base)) + (int(more[1]) if more else 0)


def scrub(text: str) -> str:
    return _EMAIL.sub("(email hidden)", text)


def hide_names(evidence: str) -> str:
    """Evidence for a Viewer: the part before the first ": " and how many, never the names."""
    head, sep, _ = evidence.partition(": ")
    if not sep:
        return scrub(evidence)
    n = (
        "" if re.match(r"\d+ ", evidence) else f"{count_items(evidence)} "
    )  # S2's evidence has no count
    return f"{n}{scrub(head)}: names are shown to Security operators"
