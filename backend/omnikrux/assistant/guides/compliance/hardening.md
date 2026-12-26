---
title: "Hardening"
---
# Hardening

Do these before OmniKrux holds production credentials.

## HTTPS in front

OmniKrux serves plain HTTP and has no TLS of its own. Keep it on `127.0.0.1`, or put a reverse proxy or Ingress with TLS in front of it.

- Forward the `Host` header and list your name in `OMNIKRUX_ALLOWED_HOSTS` (Helm: `allowedHosts`). Never set it to `*`.
- Send `X-Forwarded-Proto: https`, so the session cookie is marked Secure. OmniKrux believes this header from whoever connects, so let only the proxy reach its port.
- Add `Strict-Transport-Security` at the proxy. OmniKrux does not send it.
- Allow WebSocket upgrades.
- Save the https address under [Public address](https://omnikrux.com/docs/user/accounts-and-notifications#public-address).

## The secret key

Stored credentials (kubeconfigs, cloud keys, mail passwords, tokens of connected accounts, single sign-on client secret, authenticator keys) are encrypted. By default the key is a file, `secret.key`, on the same volume as the data, so a copy of the volume holds both.

To keep the key elsewhere, set `OMNIKRUX_SECRET_KEY` from your secret store:

- The hub, Monitoring, Cloud, Compliance, Security and Assistant each encrypt their own data, so each needs it. Each reads its own `secret.key` today.
- On a new install, make a key for each before the first start. On a running install, set each service's variable to the current content of its own `secret.key`; a different key makes the stored credentials unreadable.
- With Compose, add the variable under each service's `environment`. The Helm chart has no value for it yet.

A new key, in the expected format:

```bash
openssl rand -base64 32 | tr '+/' '-_'
```

There is no key rotation yet. Mail headers, calendar data and inventory are stored unencrypted, so encrypt the disks under the volumes.

## Join keys

Each app has its own join key, at least 32 characters. Keep `.env` private; with Helm, use `existingJoinKeySecret` to take the keys from your secret manager.

## Compose

The Compose file runs every container as a non-root user with a read-only root filesystem, no Linux capabilities and no privilege gain, gives each app its own network with the hub, and publishes on `127.0.0.1` only. Keep those lines and mount cloud login folders only if you use them.

Cloud also runs OpenTofu closed in with Linux Landlock: a run can open its own folder, the provider cache and what OpenTofu needs to start, not the app's database or environment. This needs a host kernel of 5.13 or newer with Landlock on. Without it runs still work, and the Cloud log says once that they are not closed in.

- It also publishes ports 30000-30019 for port-forwards, on `127.0.0.2` so other containers can't reach them through Docker Desktop. While a forward is open, anyone on that machine can use it without signing in.
- It mounts `~/.kube` read-only and imports every context in `~/.kube/config`, often an admin credential. On a shared install, remove that mount or point it at a kubeconfig with only the rights you want.

## Helm

The chart runs every pod as a non-root user with a read-only root filesystem, no capabilities, the default seccomp profile and no service account token.

- NetworkPolicies are on by default. They control incoming traffic only, and only work if your network plugin enforces them.
- List in `networkPolicy.hubIngressFrom` only your ingress controller.
- Restrict outgoing traffic with your own policies to the systems in [Data and subprocessors](https://omnikrux.com/docs/user/compliance/subprocessors).
- Limit who can read Secrets in the namespace.

## Sign-in

- Turn on [single sign-on](https://omnikrux.com/docs/user/sign-in#single-sign-on) and require MFA at your provider.
- Give grants to provider groups, with the least [role](https://omnikrux.com/docs/user/compliance/roles) that works.
- Keep the local administrator password and authenticator offline, held by named people.
- Shorten sessions if your policy asks for it (Settings, **Sessions**).
- Give service tokens short lifetimes and only the grants they need.

A change to someone's groups at the provider applies at their next sign-in. A person disabled at the provider keeps an open session until it times out; there is no automatic user sync.

## Clusters, clouds and mail

- OmniKrux acts with the credential you give it, whoever is signed in. Give each kubeconfig and cloud account only the rights you want the console to have.
- Do not use kubeconfigs that skip certificate checks or connect over plain http.
- Add mail servers with TLS or STARTTLS, never unencrypted.
- Use `https` for Monitoring sources that are reached across a network.

## Audit

Set the retention your policy needs, export on a schedule and keep the files where OmniKrux cannot change them. See [Audit log reference](https://omnikrux.com/docs/user/compliance/audit-log). A value of `OMNIKRUX_AUDIT_KEEP_DAYS` below the minimum (90 days, 400 in compliance mode) is raised to it; `0` keeps records for ever.

## Backups

Back up every app's volume on a schedule, keep the secret keys apart from the backups and run a restore test at least once a year. See [Backup and restore](https://omnikrux.com/docs/user/compliance/backup-and-restore).

## Updates

OmniKrux is in early alpha: fixes go into the main branch and the next release of each app. With the [ready images](https://omnikrux.com/docs/user/getting-started#ready-images), set `OMNIKRUX_TAG` to the new release and redeploy. For Monitoring, Cloud and Security, which have none, or if you build from source, pull and rebuild the images (which also picks up newer pinned base images) and redeploy. If you build from a release through `OMNIKRUX_SOURCE`, change the tag there too. Sync the host clock with NTP.
