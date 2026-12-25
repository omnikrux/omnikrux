---
title: "Audit log reference"
---
# Audit log reference

How to read the log on screen is in [Audit and Settings](https://omnikrux.com/docs/user/audit-and-settings#audit). This page is the reference for reviewers.

## What gets a record

- Changes (with the exceptions below): in Kubernetes, Monitoring, Email, Calendar and Cloud, and to clusters, cloud accounts, mail accounts, notification channels, grants, tokens, single sign-on and settings.
- Sensitive reads: secret reveals (the key name, never the value), shells, debug containers, node shells, port-forwards, audit exports and Monitoring data exports.
- Sign-ins: successful and failed ones, the first setup and a reset of the local administrator account.
- [Backups](https://omnikrux.com/docs/user/compliance/backup-and-restore): every backup, restore, restore test and secret key export (`backup`, `restore`, `restore_test`, `key_export`). The actor is `command line`, with the name given with `--by`.
- The log itself: the start of the chain, retention changes and pruning.

A recorded change is written before it is applied, and refused if the log cannot be written. Records hold no reason for a change and no second approver, unless [compliance mode](https://omnikrux.com/docs/user/sign-in#compliance-mode) asked for a reason: it is then in `details`.

Not recorded:

- Mail drafts, signatures, snooze, scheduling or discarding a mail, and Cloud's drift and cost export settings.
- What is typed or shown in a shell, debug container or node shell. The record says who, where and when.
- Port-forward traffic, pod logs, mail reading and other ordinary reads.
- Sign-outs, expired or forged single sign-on responses, failed single sign-on attempts beyond 5 per address in 15 minutes, and local administrator sign-ins refused by the rate limit.

Grant removal and token revocation records hold only an internal ID, not the person, role or token name. Keep your own record of removals.

## Fields

| Field | Meaning |
| --- | --- |
| `id` | Record number |
| `started_at`, `finished_at` | UTC, with microseconds |
| `app` | `hub`, `kubernetes`, `monitoring`, `email`, `calendar`, `infra` (Cloud), `secops` (Security), `compliance`, `assistant` or `agents` |
| `actor` | The person's email, or `name (sso id)`, `name (break-glass)` (the local administrator), `token <name>`, `single sign-on` (a failed attempt), `shell in the hub container` (a reset of the local administrator account), `local` or `omnikrux` (the software itself) |
| `action` | What was done, such as `scale`, `secret_reveal`, `infra_apply`, `grant_add` or `sign_in` |
| `cluster_id`, `cluster_name`, `provider`, `namespace` | Where, when it is in a cluster or cloud |
| `kind`, `name` | What it was done to |
| `outcome` | `started`, `succeeded`, `failed`, `ended` or `unknown` |
| `message` | Result text, up to 2,000 characters |
| `diff`, `details` | What changed (`details` is a JSON text) |
| `opened_by` | The credential that opened a long-running record, such as a port-forward |
| `seq`, `prev`, `hash` | The begin event in the chain |
| `end_seq`, `end_prev`, `end_hash` | The end event, once finished |

In an edit's diff, env vars whose name suggests a secret are hidden. Other values, including ConfigMap data, are stored as they were.

## The hash chain

Each record makes a begin event and, when it finishes, an end event. Every event is hashed with SHA-256 over its fields and the hash of the event before it, so editing or removing a finished record breaks the chain. The page shows **Chain intact** or the first broken record, checked at most every five minutes; an export checks again at the moment you make it.

The hash input is the UTF-8 text of a JSON object with sorted keys and no spaces: `event` (`begin` or `end`), `seq`, `prev`, `id`, then for a begin event `started_at`, `app`, `actor`, `action`, `cluster_id`, `cluster_name`, `provider`, `namespace`, `kind`, `name`, `diff`, `details` and `opened_by`, and for an end event `outcome`, `message` and `finished_at`. For an end event, `seq` and `prev` are the record's `end_seq` and `end_prev`. The first event's `prev` is 64 zeros. After old records are pruned, the `audit_prune` record holds the last removed event number (`removed_through`) and its hash (`last_hash`).

### What the chain does not protect against

The chain has no secret key and no outside copy. Someone who can write to the hub's volume can rewrite records and recompute every hash. Removing the newest records from a file also cannot be seen from the file alone. To catch both, keep exports outside OmniKrux and note the last event number and hash of each: a later export must still hold the same hash at that number.

## Check an export offline

Export as JSON in the Audit page, then run this with Python 3.9 or newer (no packages needed). Export all dates to check the whole chain; with a shorter range, events that follow one outside the file are reported as not linked.

```python
import hashlib, json, sys

BEGIN = ("started_at", "app", "actor", "action", "cluster_id", "cluster_name",
         "provider", "namespace", "kind", "name", "diff", "details", "opened_by")
END = ("outcome", "message", "finished_at")

def digest(record, event, seq, prev, keys):
    body = {"event": event, "seq": seq, "prev": prev, "id": record["id"]}
    body.update({key: record[key] for key in keys})
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()

with open(sys.argv[1], encoding="utf-8") as file:
    records = json.load(file)["records"]

events, anchors, problems = {}, {0: "0" * 64}, []
for r in records:
    for event, seq, prev, own, keys in (("begin", "seq", "prev", "hash", BEGIN),
                                        ("end", "end_seq", "end_prev", "end_hash", END)):
        if r[seq] is None:
            continue
        if digest(r, event, r[seq], r[prev], keys) != r[own]:
            problems.append(f"record {r['id']}: the {event} hash does not match")
        events[r[seq]] = (r[prev], r[own], r["id"])
    if r["action"] == "audit_prune":
        details = json.loads(r["details"])
        anchors[details["removed_through"]] = details["last_hash"]

not_linked = 0
for seq, (prev, _, record_id) in sorted(events.items()):
    before = events[seq - 1][1] if seq - 1 in events else anchors.get(seq - 1)
    if before is None:
        not_linked += 1
    elif before != prev:
        problems.append(f"record {record_id}: does not follow event {seq - 1}")

for problem in problems:
    print(problem)
print(f"{len(records)} records, {len(events)} events, {len(problems)} problems, {not_linked} not linked")
if events:
    print(f"last event {max(events)}: {events[max(events)][1]}")
sys.exit(1 if problems else 0)
```

Records written before the chain was first started have no `seq` and are not covered. The CSV export also holds every hash, but it prefixes cells that start with `=`, `+`, `-`, `@`, a tab or a carriage return with `'`, so check the JSON.

## Retention

Finished records are kept 400 days by default, then deleted once a day and at start. An OmniKrux Admin can change it in Settings, **Audit log**, to for ever or to 90 days up to 100 years. With compliance mode on the minimum is 400 days, and an open audit period can raise it. `OMNIKRUX_AUDIT_KEEP_DAYS` overrides Settings. Records still open are not deleted.

## Who can do what

| Action | Needs |
| --- | --- |
| Read and export the log (all apps) | Auditor or Admin on the OmniKrux app |
| Change retention | Admin on the OmniKrux app |
| Edit or delete a record | Nothing in OmniKrux offers it; anyone with write access to the hub's volume can, which the chain check shows unless they also recompute it |
