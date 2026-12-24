"""The Access area: who reaches what, read only, through the hub. OmniKrux grants and tokens and
the directory from the hub; each cluster's RBAC bindings from the Kubernetes app and each cloud
account's IAM principals from the Cloud app, both through the relay. Compliance never changes
RBAC, IAM or the identity provider: removal goes through the app that owns the grant."""

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.compliance.checks import BY_ID, Check, _result, _task
from omnikrux.compliance.models import AccessState, Link, Review, ReviewItem, utc
from omnikrux.compliance.security import _words, relayable

STALE = timedelta(days=2)  # a read older than this shows as old and never passes a check
REVIEW_DAYS = 92  # each area is reviewed once a quarter
BINDINGS = {
    "RoleBinding": "rolebindings.rbac.authorization.k8s.io",
    "ClusterRoleBinding": "clusterrolebindings.rbac.authorization.k8s.io",
}
LISTED = 5  # names in a result's words, then "and N more"

LEAVERS = Check(
    "A1", "Nobody who left still has access", "blocker", ("ACC-2", "ACC-4"),
    _task("Remove what each person still reaches, through the app that owns it (Access, Leavers).",
          "Run the scan again: the check passes once the next read shows it gone."),
    lambda _: (False, ""),
)  # fmt: skip
REVIEWED = Check(
    "A2", "Access was reviewed this quarter", "warning", ("ACC-4",),
    _task("Start an access review for this area (Access, Access reviews) and pick a reviewer.",
          "The reviewer keeps or removes each grant in My tasks; removals go through the owning app."),
    lambda _: (False, ""),
)  # fmt: skip
# Both come from the read: a task marked done never passes them (they can't be attested).
BY_ID.update({c.id: c for c in (LEAVERS, REVIEWED)})


# Reads


async def _relay(state: Any, path: str, app: str, body: dict | None = None) -> dict | None:
    """One relayed read (a POST when it has a body); None when the app is not installed."""
    try:
        got = await state.hub.call(
            "GET" if body is None else "POST", f"/internal/relay/{path}", body
        )
    except HubAnswered as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "app_not_installed":
            return None
        return {"error": _words(exc, app)}
    except HubUnreachable as exc:
        return {"error": _words(exc, app)}
    return (
        got
        if isinstance(got, dict)
        else {"error": f"The {app} app gave an answer this can't read."}
    )


async def _hub(state: Any) -> dict:
    try:
        got = await state.hub.call("GET", "/internal/compliance/access")
    except (HubUnreachable, HubAnswered) as exc:
        return {"error": _words(exc, "OmniKrux")}
    return got if isinstance(got, dict) else {"error": "The hub gave an answer this can't read."}


async def mark_removed(state: Any, shown: dict) -> None:
    """A grant removed since the read still lists as it was until the next scan: say so, also after
    a reload. Nothing is marked when the hub can't be asked."""
    got = await _hub(state)
    if "error" in got:
        return
    live = {g["id"] for g in got.get("grants", [])}

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            r = x.get("revoke")
            if isinstance(r, dict) and r.get("kind") == "omnikrux" and r.get("grant") not in live:
                x["removed"] = True
            x = list(x.values())
        if isinstance(x, list):
            for y in x:
                walk(y)

    walk(shown)


async def read(state: Any, clusters: list[dict] | str, now: datetime) -> dict:
    """Everything at once; each part says in words when it did not answer."""
    known = [
        c for c in (clusters if isinstance(clusters, list) else ())
        if isinstance(c, dict) and isinstance(c.get("id"), str)
    ]  # fmt: skip

    async def cluster(c: dict) -> dict:
        name = c.get("name") or c["id"]
        if not relayable(c["id"]):
            return {"name": name, "error": "This cluster's id can't be sent through the hub."}
        got = await _relay(state, f"kubernetes/access/{c['id']}", "Kubernetes")
        return {"name": name, **(got or {"error": "The Kubernetes app is not installed."})}

    hub, cloud, *answers = await asyncio.gather(
        _hub(state), _relay(state, "infra/access", "Cloud"), *(cluster(c) for c in known)
    )
    return {
        "read_at": now.isoformat(),
        "clusters_error": clusters if isinstance(clusters, str) else None,
        "hub": hub,
        "clusters": {c["id"]: a for c, a in zip(known, answers, strict=True)},
        "cloud": cloud,
    }


# Who is who


def _fresh(stamp: Any, now: datetime) -> bool:
    try:
        return now - utc(datetime.fromisoformat(stamp)) <= STALE
    except (TypeError, ValueError):
        return False


def _after(stamp: Any, than: str) -> bool:
    try:
        return utc(datetime.fromisoformat(stamp)) > utc(datetime.fromisoformat(than))
    except (TypeError, ValueError):
        return False


LEFT = ("gone", "disabled")


class People:
    """Everyone known: directory people (key "d:<id>") and OmniKrux users not in the directory
    (key "u:<id>"), with indexes by email and group. An email two people share matches nobody."""

    def __init__(self, hub: dict, now: datetime):
        directory = hub.get("directory") if "error" not in hub else None
        self.directory = directory
        self.whole = bool(
            directory and directory.get("read_at") and _fresh(directory["read_at"], now)
        )
        self.by: dict[str, dict] = {}
        self.of_user: dict[str, str] = {}
        for p in (directory or {}).get("people", []):
            key = f"d:{p['id']}"
            self.by[key] = {
                "key": key, "name": p.get("name") or p.get("email") or p["id"], "email": p.get("email"),
                "status": "active" if p.get("active") else "disabled", "groups": list(p.get("groups") or []),
                "user": p.get("user_id"), "break_glass": False,
            }  # fmt: skip
            if p.get("user_id"):
                self.of_user[p["user_id"]] = key
        for u in hub.get("users", []):
            if u["id"] in self.of_user:
                self.by[self.of_user[u["id"]]]["break_glass"] = u.get("kind") == "break_glass"
                continue
            key = self.of_user[u["id"]] = f"u:{u['id']}"
            glass = u.get("kind") == "break_glass"
            # Not in a directory read: gone, unless no read says so or they first signed in after it.
            # Invited people have a local account, so a directory never lists them.
            read_at = (directory or {}).get("read_at")
            status = (
                "break_glass"
                if glass
                else "gone"
                if u.get("kind") == "removed"
                or (
                    read_at
                    and u.get("kind") != "local"
                    and not _after(u.get("created_at"), read_at)
                )
                else "unknown"
            )
            self.by[key] = {
                "key": key, "name": u.get("name") or u.get("email") or u["id"], "email": u.get("email"),
                "status": status, "groups": list(u.get("groups") or []), "user": u["id"], "break_glass": glass,
            }  # fmt: skip
        emails = Counter((p["email"] or "").casefold() for p in self.by.values() if p["email"])
        self.email = {
            p["email"].casefold(): k
            for k, p in self.by.items()
            if p["email"] and emails[p["email"].casefold()] == 1
        }
        groups = (directory or {}).get("groups") or {}
        names = Counter(n.casefold() for n in groups.values())
        self.group = {gid: gid for gid in groups} | {
            n.casefold(): gid for gid, n in groups.items() if names[n.casefold()] == 1
        }
        self.group_name = dict(groups)

    def aliases(self, key: str) -> list[str]:
        """Every key this person may have had: a user found in the directory moves from u: to d:."""
        user = self.by.get(key, {}).get("user")
        return [key, f"u:{user}"] if user and key.startswith("d:") else [key]

    def members(self, group: str) -> list[str]:
        gid = self.group.get(group) or self.group.get(group.casefold())
        if gid is None:  # OmniKrux users carry the claim value, which may be a name
            return [k for k, p in self.by.items() if k.startswith("u:") and group in p["groups"]]
        return [k for k, p in self.by.items() if gid in p["groups"] or group in p["groups"]]

    def find(self, name: str) -> tuple[str | None, str | None]:
        """A person by directory id or a unique email; never a guess."""
        if f"d:{name}" in self.by:
            return f"d:{name}", "directory id"
        if "@" in name and (key := self.email.get(name.casefold())):
            return key, "email"
        return None, None


# Rows: one grant each, with who holds it and how it is removed


def _omnikrux(hub: dict, people: People, rows: list[dict]) -> None:
    area = "omnikrux"
    for g in hub.get("grants", []):
        what = f"{g['role'].title()} on {g['app']}" + (f" ({g['scope']})" if g.get("scope") else "")
        revoke = {"kind": "omnikrux", "grant": g["id"]}
        if g["subject_kind"] == "user":
            person = people.of_user.get(g["subject"])
            rows.append(
                _row(
                    area,
                    f"g:{g['id']}",
                    "User",
                    people.by.get(person, {}).get("name", g["subject"]),
                    what,
                    revoke,
                    person,
                    "OmniKrux user",
                )
            )
            continue
        members = people.members(g["subject"])
        rows.append(
            _row(
                area,
                f"g:{g['id']}",
                "Group",
                people.group_name.get(g["subject"], g["subject"]),
                what,
                revoke,
            )
            | {"members": len(members)}
        )
        for person in members:
            rows.append(_row(area, f"m:{g['id']}:{person}", "Group member", people.by[person]["name"],
                             f"{what}, through the group {g['subject']}",
                             {"kind": "idp", "group": g["subject"], "person": person}, person, "group")
                        | {"group": f"g:{g['id']}"})  # fmt: skip
    for p in people.by.values():
        if p["break_glass"]:
            rows.append(_row(area, f"bg:{p['user']}", "User", p["name"], "Admin on omnikrux, always (break-glass)",
                             {"kind": "none"}, p["key"], "OmniKrux user"))  # fmt: skip
    for t in hub.get("tokens", []):
        if t.get("revoked_at"):
            continue
        for g in t.get("grants", []):
            what = f"{g['role'].title()} on {g['app']}" + (
                f" ({g['scope']})" if g.get("scope") else ""
            )
            row = _row(area, f"t:{t['id']}:{g['app']}:{g['role']}:{g.get('scope') or ''}", "Token", t["name"], what,
                       {"kind": "token", "token": t["id"]}, service=True, owner=t.get("created_by"))  # fmt: skip
            rows.append(row)


def _row(
    area,
    key,
    kind,
    name,
    what,
    revoke,
    person=None,
    match=None,
    *,
    service=False,
    owner=None,
    flags=None,
):
    return {
        "area": area, "key": key, "subject": {"kind": kind, "name": name}, "what": what, "revoke": revoke,
        "person": person, "match": match, "service": service, "owner": owner, "flags": flags,
    }  # fmt: skip


def _cluster(cluster_id: str, read: dict, prefix: str, people: People, rows: list[dict]) -> None:
    area = f"cluster:{cluster_id}"
    for b in read.get("items", []):
        if b.get("built_in"):
            continue
        role = f"{b['role']['kind']} {b['role']['name']}"
        where = f" in {b['namespace']}" if b.get("namespace") else ""
        for s in b["subjects"]:
            kind, name = s["kind"], s["name"]
            shown = (
                f"{s['namespace']}/{name}"
                if kind == "ServiceAccount" and s.get("namespace")
                else name
            )
            if kind != "ServiceAccount" and name.startswith("system:"):
                continue  # the cluster's own users and groups
            key = f"b:{b['kind']}/{b.get('namespace') or ''}/{b['name']}/{kind}/{s.get('namespace') or ''}/{name}"
            revoke = {"kind": "kubernetes", "cluster": cluster_id, "resource": BINDINGS[b["kind"]],
                      "namespace": b.get("namespace"), "name": b["name"], "uid": b.get("uid")}  # fmt: skip
            what = f"{role}{where}, through {b['kind']} {b['name']}"
            bare = (
                name.removeprefix(prefix)
                if prefix and name.startswith(prefix)
                else None
                if prefix
                else name
            )
            row = _row(
                area,
                key,
                kind,
                shown,
                what,
                revoke,
                flags=b.get("flags"),
                service=kind == "ServiceAccount",
            )
            row["subject"]["id"] = f"{kind}:{shown}"
            if kind == "User" and bare is not None:
                row["person"], row["match"] = people.find(bare)
            elif kind == "Group":
                members = people.members(bare) if bare is not None else []
                row["members"] = len(members)
                for person in members:
                    rows.append(row | {"key": f"m:{key}:{person}", "subject": {"kind": "Group member", "name": people.by[person]["name"], "id": row["subject"]["id"]},
                                       "what": f"{what}, through the group {bare}", "service": False,
                                       "revoke": {"kind": "idp", "group": bare, "person": person}, "person": person, "match": "group", "group": key})  # fmt: skip
            rows.append(row)


def _cloud(account: dict, people: People, rows: list[dict]) -> None:
    area = f"cloud:{account['id']}"
    for p in account.get("principals", []):
        name = p["name"]
        if p["type"].startswith("entra:"):  # Azure lists an object id; the directory has its name
            known = people.by.get(f"d:{p['native_id']}")
            name = known["name"] if known else people.group_name.get(p["native_id"], name)
        row = _row(area, f"p:{p['id']}", p["type"], name, f"{p['type']} in {account['name']}",
                   {"kind": "cloud", "resource": p["id"]}, service=not p["person"])  # fmt: skip
        row["subject"]["id"] = f"p:{p['id']}"
        if p["person"]:  # the directory id first: an email two people share matches nobody
            row["person"], row["match"] = people.find(p["native_id"])
            if row["person"] is None and p.get("email"):
                row["person"], row["match"] = people.find(p["email"])
        rows.append(row)


def view(read: dict | None, links: list[Link], prefixes: dict[str, str], now: datetime) -> dict:
    """Who reaches what, from the latest read and the Admins' links. A part that did not answer,
    was cut short, or is older than two days says so and makes no check pass."""
    if not read:
        return {
            "read_at": None,
            "stale": True,
            "areas": [],
            "people": [],
            "unmatched": [],
            "services": [],
            "leavers": [],
            "directory": None,
        }
    hub = read.get("hub") or {"error": "Not read."}
    people = People(hub, now)
    stale = not _fresh(read.get("read_at"), now)
    rows: list[dict] = []
    areas = [
        {
            "id": "omnikrux",
            "kind": "omnikrux",
            "name": "OmniKrux",
            "error": hub.get("error"),
            "truncated": False,
        }
    ]
    if "error" not in hub:
        _omnikrux(hub, people, rows)
    for cid, c in (read.get("clusters") or {}).items():
        areas.append({"id": f"cluster:{cid}", "kind": "cluster", "name": c.get("name") or cid, "error": c.get("error"),
                      "truncated": bool(c.get("truncated")), "prefix": prefixes.get(cid)})  # fmt: skip
        if "error" not in c:
            _cluster(cid, c, prefixes.get(cid) or "", people, rows)
    cloud = read.get("cloud")
    if isinstance(cloud, dict) and "error" in cloud:
        areas.append(
            {
                "id": "cloud",
                "kind": "cloud",
                "name": "Cloud",
                "error": cloud["error"],
                "truncated": False,
            }
        )
    for a in (cloud or {}).get("accounts", []):
        areas.append({"id": f"cloud:{a['id']}", "kind": "cloud", "name": a["name"], "provider": a["provider"],
                      # shortcut: IAM from AWS and Google Cloud inventories only, see infra/access.py
                      "error": _inventory(a, now) if a.get("iam") else "IAM not read yet for this provider.",
                      "truncated": bool(cloud.get("truncated")), "iam": bool(a.get("iam"))})  # fmt: skip
        _cloud(a, people, rows)

    linked = {(lk.area, lk.subject): lk for lk in links}
    unmatched, services = [], []
    for row in rows:
        lk = linked.get((row["area"], row["subject"].get("id", "")))
        if lk and not row["key"].startswith("m:"):
            row["service"], row["owner"] = lk.service, lk.owner if lk.service else row["owner"]
            row["person"], row["match"] = (None, None) if lk.service else (lk.person, "link")
            row["link"] = {"reason": lk.reason, "by": lk.by, "at": utc(lk.at).isoformat()}
        if row["service"]:
            services.append(row)
        elif row["person"] is None and (
            row["subject"]["kind"] != "Group" or not row.get("members")
        ):
            unmatched.append(row)
    held: dict[str, list[dict]] = {}
    for row in rows:
        if row["person"] and not row["service"]:
            held.setdefault(row["person"], []).append(row)
    marked = {lk.subject: lk for lk in links if lk.area == "people"}
    shown = []
    for key, own in held.items():
        p = people.by.get(key) or {
            "key": key,
            "name": key,
            "email": None,
            "status": "unknown",
            "break_glass": False,
        }
        mark = marked.get(key)
        shown.append({k: p[k] for k in ("key", "name", "email", "status", "break_glass")}
                     | {"marked": mark and {"reason": mark.reason, "by": mark.by}, "rows": own})  # fmt: skip
    shown.sort(key=lambda p: p["name"].casefold())
    leavers = [p["key"] for p in shown if p["status"] in ("gone", "disabled") and not p["marked"]]
    d = people.directory
    return {
        "read_at": read.get("read_at"), "stale": stale, "areas": areas, "groups": [r for r in rows if r["subject"]["kind"] == "Group"],
        "people": shown, "unmatched": unmatched, "services": services, "leavers": leavers,
        "directory": d and {"provider": d.get("provider"), "read_at": d.get("read_at"), "error": d.get("error"), "stale": not people.whole},
        "_rows": rows, "_aliases": {k: people.aliases(k) for k in people.by}, "_members": people.members,
    }  # fmt: skip


def kept(v: dict) -> dict:
    """What a scan keeps as evidence: counts, then each row's ids and match, dated."""
    return {
        "read_at": v["read_at"],
        "areas": [a | {"items": sum(r["area"] == a["id"] for r in v["_rows"])} for a in v["areas"]],
        "people": len(v["people"]), "unmatched": len(v["unmatched"]), "services": len(v["services"]),
        "leavers": v["leavers"],
        "rows": [{k: r[k] for k in ("area", "key", "person", "match", "service")} for r in v["_rows"]],
    }  # fmt: skip


def _inventory(account: dict, now: datetime) -> str | None:
    """Why the Cloud app's inventory of this account can't be trusted as current, or None."""
    if account.get("error"):
        return f"The last inventory failed: {account['error']}"
    if not account.get("updated_at"):
        return "The Cloud app has not read this account's inventory yet."
    if not _fresh(account["updated_at"], now):
        return f"The inventory was last read {account['updated_at']}, over two days ago."
    return None


# Checks


def _incomplete(v: dict) -> list[str]:
    """Why the read is not whole, in words; empty when it is."""
    why = [
        f"{a['name']}: {a['error']}"
        for a in v["areas"]
        if a["error"] and not (a["kind"] == "cloud" and a.get("iam") is False)
    ]
    why += [f"{a['name']}: only part of the list was read" for a in v["areas"] if a["truncated"]]
    if v["stale"]:
        why.append(f"the last read is from {v['read_at']}, over two days ago")
    d = v["directory"]
    if d is None:
        why.append("no directory read is set up (Settings, Sign-in), so leavers can't be seen")
    elif d["stale"]:
        why.append(
            f"the directory was last read {d['read_at'] or 'never'}"
            + (f" ({d['error']})" if d["error"] else "")
        )
    return why


def _some(names: list[str]) -> str:
    more = len(names) - LISTED
    return ", ".join(names[:LISTED]) + (f" and {more} more" if more > 0 else "")


def results(v: dict, reviews: list[Review], now: datetime) -> list[dict]:
    if not v["read_at"]:
        words = "Who reaches what was not read yet."
        return [_result(LEAVERS, "unread", words, anon=words)]
    gone = [p for p in v["people"] if p["key"] in v["leavers"]]
    why = _incomplete(v)
    if gone:
        words = "; ".join(
            f"{p['name']} ({'disabled in' if p['status'] == 'disabled' else 'gone from'} the directory) still reaches "
            + _some(sorted({r["what"] for r in p["rows"]}))
            for p in gone[:LISTED]
        )  # fmt: skip
        anon = f"People gone from or disabled in the directory who still reach access: {len(gone)}."
        more = f"; and {len(gone) - LISTED} more people" if len(gone) > LISTED else ""
        out = [_result(LEAVERS, "fail", words + more, anon=anon)]
    elif why:
        words = "Not all was read: " + "; ".join(why) + "."
        out = [_result(LEAVERS, "unread", words, anon=words)]
    else:
        words = "Nobody gone from or disabled in the directory still holds a grant."
        out = [_result(LEAVERS, "pass", words, anon=words)]
    since = now - timedelta(days=REVIEW_DAYS)
    for a in v["areas"]:
        if a["id"] == "cloud" or (a["kind"] == "cloud" and not a.get("iam")):
            continue
        title = f"{a['name']}: {REVIEWED.title.lower()}"
        done = [
            r for r in reviews
            if r.area == a["id"] and r.closed_at and not r.cancelled and utc(r.closed_at) >= since
        ]  # fmt: skip
        items = sum(r["area"] == a["id"] for r in v["_rows"])
        if done:
            last = max(done, key=lambda r: utc(r.closed_at))
            words = f"Reviewed by {last.reviewer}, finished {utc(last.closed_at).date()}."
            anon = f"A review was finished {utc(last.closed_at).date()}."
            out.append(_result(REVIEWED, "pass", words, a["id"], title, anon))
        elif a["error"] or a["truncated"]:
            words = a["error"] or "Only part of the list was read."
            out.append(_result(REVIEWED, "unread", words, a["id"], title, words))
        elif not items:
            words = "Nobody holds a grant here, so there is nothing to review."
            out.append(_result(REVIEWED, "pass", words, a["id"], title, words))
        else:
            words = f"No finished review in the last {REVIEW_DAYS} days; {items} grants to review."
            out.append(_result(REVIEWED, "fail", words, a["id"], title, words))
    return out


# Reviews


def ids(people: People, key: str) -> set[str]:
    """The ids a signed-in person carries ("u:<user id>", a lower-case email), for one person."""
    p = people.by.get(key) or {}
    found = {key} | ({f"u:{p['user']}"} if p.get("user") else set())
    return found | ({p["email"].casefold()} if p.get("email") else set())


def about(rows: list[dict], people: People) -> dict[str, set[str]]:
    """Whose access each row is, by `ids`: its holder or owner (a token's maker, a service's
    owner), and for a group grant every member."""

    def whose(r: dict) -> set[str]:
        owner = (r.get("owner") or "").strip()
        owner = owner if owner in people.by else people.email.get(owner.casefold())
        return set().union(*(ids(people, k) for k in (r["person"], owner) if k))

    out = {r["key"]: whose(r) for r in rows}
    for r in rows:
        if r.get("group") in out:
            out[r["group"]] |= out[r["key"]]
    return out


def holders(hub: dict, people: People, roles: set[str]) -> set[str]:
    """Who holds one of `roles` on the whole Compliance app, by a grant to them or a group."""
    out: set[str] = set()
    for g in hub.get("grants", []):
        if g["app"] != "compliance" or g["role"] not in roles or g.get("scope"):
            continue
        if g["subject_kind"] == "group":
            out.update(people.members(g["subject"]))
        elif g["subject"] in people.of_user:
            out.add(people.of_user[g["subject"]])
    return out


def kept_people(v: dict) -> set[str]:
    """The people an Admin marked as kept outside the directory on purpose: not leavers."""
    return {p["key"] for p in v["people"] if p["marked"]}


def deciders(hub: dict, people: People, keep: set[str]) -> list[set[str]]:
    """The ids of each Admin on Compliance who may decide a routed item: never break-glass (who
    is behind it is not known), never someone who left (unless `keep` marks them kept)."""
    return [ids(people, k) for k in holders(hub, people, {"admin"})
            if not people.by[k]["break_glass"] and (people.by[k]["status"] not in LEFT or k in keep)]  # fmt: skip


def ids_of(people: People, email: str) -> set[str]:
    """`ids` for a person named by their email, as a review stores its reviewer and deciders."""
    key = people.email.get(email.casefold())
    return {email.casefold()} | (ids(people, key) if key else set())


def reroute(v: dict, hub: dict, reviews: list[Review], items: list[ReviewItem], now: datetime):
    """After a whole people read: an open item routed to a starter who left (not in the read, gone,
    disabled and not marked kept, or no longer Operator on Compliance) goes to any Admin it is not about (with none, it
    stays: the review can only be cancelled). In memory; returns the items moved."""
    if not whole(v, "omnikrux"):
        return []
    people = People(hub, now)
    keep = kept_people(v)
    staying = {k for k in holders(hub, people, {"operator", "admin"})
               if people.by[k]["status"] not in LEFT or k in keep}  # fmt: skip
    admins = deciders(hub, people, keep)
    going = {r.id for r in reviews if not r.closed_at}
    moved = []
    for i in items:
        if (
            i.review_id not in going
            or i.decision
            or i.not_by is None
            or i.decider in (None, "admin")
        ):
            continue
        if people.email.get(i.decider) in staying:
            continue
        if any(not a & set(i.not_by) for a in admins):
            i.decider = "admin"
            moved.append(i)
    return moved


def whole(v: dict, area: str) -> bool:
    """Whether a read of this area can show a removal gone: whole, current, every part answered."""
    a = next((a for a in v["areas"] if a["id"] == area), None)
    if a is None or a["error"] or a["truncated"] or v["stale"]:
        return False
    return (
        area != "omnikrux"
        or bool(v["directory"] and not v["directory"]["stale"])
        or v["directory"] is None
    )


def _held(v: dict, present: set[str]) -> Callable[[ReviewItem], bool]:
    """Whether a cluster grant whose row is gone is still held. The row goes with a changed prefix
    too: the same person still has the same role through the same binding (the cluster renamed the
    subject), or the binding is there and they are still in the group the review found."""
    aliases = v.get("_aliases", {})

    def every(keys) -> set[str]:
        return {x for k in keys for x in (k, *aliases.get(k, ()))}

    same = {(r["area"], p, r["what"]) for r in v["_rows"]
            if r["area"].startswith("cluster:") and r["person"] for p in every([r["person"]])}  # fmt: skip
    groups: dict[str, set[str]] = {}

    def held(item: ReviewItem) -> bool:
        row = item.row or {}
        person = row.get("person")
        if not person:
            return False
        if (row.get("area"), person, row.get("what")) in same:
            return True
        if not item.key.startswith("m:") or row.get("group") not in present:
            return False
        name = row["revoke"]["group"]
        if name not in groups:
            groups[name] = every(v["_members"](name))
        return person in groups[name]

    return held


def settle(
    v: dict, reviews: list[Review], items: list[ReviewItem], now: datetime, close: bool = True
) -> None:
    """After a read: a removal not on a whole, later read is gone, and one seen again is not; with
    close, a review with every item decided and every removal gone is closed (in memory only:
    stored reviews close through close_done)."""
    present = {r["key"] for r in v["_rows"]}
    aliases = v.get("_aliases", {})
    for r in v["_rows"]:
        if r["key"].startswith("m:") and r["person"]:
            base = r["key"][: -len(r["person"]) - 1]
            present.update(f"{base}:{a}" for a in aliases.get(r["person"], ()))
    read_at = datetime.fromisoformat(v["read_at"]) if v["read_at"] else None
    held = _held(v, present)
    by_review: dict[str, list[ReviewItem]] = {}
    for item in items:
        by_review.setdefault(item.review_id, []).append(item)
    for review in reviews:
        if review.closed_at:
            continue
        own = by_review.get(review.id, [])
        # A group member's grant is only seen gone when the people and groups were read whole too.
        for item in own:
            if not (
                whole(v, review.area) and (not item.key.startswith("m:") or whole(v, "omnikrux"))
            ):
                continue
            if item.key in present or held(item):
                item.gone_at = None
            elif (item.decision == "remove" and not item.gone_at and read_at and item.decided_at
                    and utc(item.decided_at) < read_at):  # fmt: skip
                item.gone_at = now
        if close and all(
            i.decision == "keep" or (i.decision == "remove" and i.gone_at) for i in own
        ):
            review.closed_at = now


async def close_done(session, now: datetime) -> None:
    """Close every open review whose items are all kept or seen gone, in one statement, so a
    decision written at the same time is never lost under a close."""
    pending = (
        select(ReviewItem.review_id)
        .where(
            ReviewItem.review_id == Review.id,
            or_(
                ReviewItem.decision.is_(None),
                and_(ReviewItem.decision == "remove", ReviewItem.gone_at.is_(None)),
            ),
        )
        .exists()
    )
    await session.execute(
        update(Review).where(Review.closed_at.is_(None), ~pending).values(closed_at=now)
    )


async def stored(session) -> dict:
    """The latest read, the links, the cluster prefixes and the open and recent reviews."""
    values = {s.key: s.value for s in await session.scalars(select(AccessState))}
    reviews = list(await session.scalars(select(Review).order_by(Review.started_at)))
    open_ids = [r.id for r in reviews if not r.closed_at]
    items = list(
        await session.scalars(select(ReviewItem).where(ReviewItem.review_id.in_(open_ids)))
    )
    return {
        "read": values.get("read"),
        "prefixes": {
            k.removeprefix("prefix:"): v["prefix"]
            for k, v in values.items()
            if k.startswith("prefix:")
        },
        "links": list(await session.scalars(select(Link))),
        "reviews": reviews,
        "items": items,
    }
