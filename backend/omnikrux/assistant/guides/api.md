---
title: "Read OmniKrux from a script"
---
# Read OmniKrux from a script

A script, a spreadsheet or a dashboard can read OmniKrux as you, with a read token. A read token can only read, only the apps you pick, and never more than you can see at that moment.

These addresses and fields are kept. Everything else may change without notice.

## Make a read token

1. Open **Settings**, then **My account**.
2. Under **Read tokens**, choose **Create read token**.
3. Give it a name, pick the apps it reads and how long it lasts (up to 366 days, 90 in compliance mode).
4. Copy the token now. It is shown once and stored only as a hash.

Only apps you can read are offered: Kubernetes, Monitoring, Cloud, Compliance and Security. A read token never reaches Email, Calendar, the Assistant, settings, people or other tokens, and it never opens a terminal. In every app it reads as a Viewer, inside the same clusters and environments you may see. When you lose an app, the token loses it at once; when your account is switched off or removed, the token stops. Read tokens and connected agents share the limit of 10 tokens per person.

The list on **My account** shows when each token was last used. **Revoke** stops it at once. Administrators see read tokens under **Settings**, **Service tokens**, marked **Read only**.

## Send it

Put the token in a variable and send it as a Bearer header:

```bash
export OMNIKRUX_TOKEN=okx_...
curl -H "Authorization: Bearer $OMNIKRUX_TOKEN" https://omnikrux.example.com/api/monitoring/checks
```

Every answer is JSON, except the status page file. An answer may gain fields over time, so read the fields you need and ignore the rest.

## Errors

An error has a status and a `detail` with a `code` and a `message`:

```json
{ "detail": { "code": "read_only_token", "message": "This token can only read." } }
```

| Status | Code | When |
|---|---|---|
| 401 | `signed_out` | No token, or the token expired or was revoked. |
| 403 | `read_only_token` | Anything but a read: a POST, PUT, PATCH or DELETE, a live view, or an address that is not for read tokens. |
| 403 | `forbidden` | The token has no grant for that app or that cluster. |

## The kept addresses

| Address | Fields kept |
|---|---|
| `GET /api/health` | `status` |
| `GET /api/hub/me` | `user`, `grants` |
| `GET /api/clusters` | a list; each has `id`, `name`, `state`, `kubernetes_version` |
| `GET /api/clusters/<cluster>/assistant/resources/pods` | `items` (each has `namespace`, `name`, `status`, `ready`), `more` |
| `GET /api/monitoring/alerts/overview` | `counts`, `firing`, `engine` |
| `GET /api/monitoring/incidents` | `items`, `next` |
| `GET /api/monitoring/checks` | a list; each has `id`, `name`, `kind`, `state` |
| `GET /api/monitoring/status-page/file` | the [public status page](https://omnikrux.com/docs/user/monitoring/alerts#the-public-status-page), an HTML file, not JSON |
| `GET /api/infra/grade/findings` | `items`, `total`, `saving` |
| `GET /api/infra/costs` | `environments` |
| `GET /api/compliance/process` | `on`, `issues`, `passed`, `open_blockers` |
| `GET /api/secops/findings` | `findings` |

Where a list's items are not named above, only the list itself is kept for now. The examples below show the kept fields only.

### Health

`GET /api/health`

```json
{ "status": "ok" }
```

### Who the token is

`GET /api/hub/me` names the token and the grants it holds now.

```json
{
  "user": { "kind": "token", "name": "weekly report", "method": "read_token" },
  "grants": [
    { "role": "viewer", "app": "monitoring", "scope": null },
    { "role": "viewer", "app": "kubernetes", "scope": null }
  ]
}
```

### Clusters

`GET /api/clusters` lists the clusters the token may see. `state` is `unknown`, `syncing`, `ready` or `error`.

```json
[
  { "id": "3dd5bd6fd09c466ba0830f54e620c53e", "name": "prod-eu", "state": "ready", "kubernetes_version": "v1.31.4" }
]
```

### Pods

`GET /api/clusters/<cluster>/assistant/resources/pods` takes a cluster id from the list above. `more` is true when there are more pods than one answer holds.

```json
{
  "items": [
    { "namespace": "shop", "name": "web-7d9c-x2k4p", "status": "Running", "ready": "2/2" }
  ],
  "more": false
}
```

### Alerts

`GET /api/monitoring/alerts/overview`

```json
{
  "counts": { "rules": 24, "firing": 1, "firing_unsilenced": 1, "pending": 0, "cant_check": 0, "not_applied": 0 },
  "firing": [],
  "engine": { "enabled": true, "running": true, "last_tick_at": "2026-12-26T09:14:00Z", "rules": 24, "behind": 0 }
}
```

### Incidents

`GET /api/monitoring/incidents` gives one page of incidents; `next` is the cursor for the next page, or `null`.

```json
{ "items": [], "next": null }
```

### Checks

`GET /api/monitoring/checks`. `kind` is `web` or `job`; `state` is `new`, `ok`, `failing` or `cert_soon`.

```json
[
  { "id": "chk_4f1a", "name": "Shop front page", "kind": "web", "state": "ok" }
]
```

### Cloud findings

`GET /api/infra/grade/findings`. `saving` is the monthly amount in US dollars the findings could save, and how many findings had no price.

```json
{ "items": [], "total": 0, "saving": { "usd": 0, "unknown": 0 } }
```

### Cloud costs

`GET /api/infra/costs`

```json
{ "environments": [] }
```

### Compliance

`GET /api/compliance/process`. `on` is true when compliance mode is on, false when it is off, and `null` before the first scan.

```json
{ "on": null, "issues": [], "passed": [], "open_blockers": 0 }
```

### Security findings

`GET /api/secops/findings`

```json
{ "findings": [] }
```
