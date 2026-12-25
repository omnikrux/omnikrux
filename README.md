<p align="center">
  <a href="https://omnikrux.com"><img src="docs/assets/omnikrux-banner.svg" alt="OmniKrux: one place for everything" width="100%"></a>
</p>

<p align="center">
  <a href="https://omnikrux.com"><b>omnikrux.com</b></a>
  &nbsp;·&nbsp; <a href="#quick-start">Quick start</a>
  &nbsp;·&nbsp; <a href="https://omnikrux.com/docs/">Documentation</a>
  &nbsp;·&nbsp; <a href="CONTRIBUTING.md">Contributing</a>
</p>

OmniKrux is a web console for your infrastructure that runs on your own machine or in a cluster. A small hub holds the shell, sign-in, Today and the audit log, and each app (Kubernetes, Monitoring, Email, Calendar, Cloud, Compliance, Security and the Assistant) runs in its own container next to it. Install only the apps you want. Point it at your kubeconfig, cloud logins and mail accounts, and it shows what needs someone in one place, with safe ways to change it.

> **Early alpha.** Sign in with your single sign-on provider, or with the break-glass administrator created from the setup code in the log at first start. Each person gets a role on each app: Admin, Operator (changes things), Viewer (looks), Auditor (reads the audit trail), and Member (Compliance only). Give Operator and Admin only to people you trust with that app.

## What it does

| App | What you get |
| --- | --- |
| **Kubernetes** | Every cluster and every kind, custom resources included. Live logs, shells, port-forwards, CPU and memory. Changes (edit, scale, restart, roll back, drain, delete) are shown as a diff first and run only after you confirm. |
| **Monitoring** | Connects to the Prometheus and Loki you already run. Ready-made views, your own dashboards, Explore for metrics and logs, alerts and incidents. Imports dashboards from a file or straight from Grafana. |
| **Email** | Your own mail accounts: read, search, write and send, with invites that reach Calendar. |
| **Calendar** | Meetings, tasks and on call, with freezes that Kubernetes and Monitoring respect. |
| **Cloud** | Connects Azure, AWS, Google Cloud, Oracle Cloud, Hetzner and DigitalOcean, grades their security, and finds the Kubernetes clusters of the first four for you. |
| **Compliance** | Checks your setup against ISO 27001 and SOC 2 controls and tracks the work. It helps you meet controls; it does not certify anything. |
| **Security** | Findings from your clusters and accounts in one list. |
| **Assistant** | Answers questions about what the other apps show, using a model you choose. |
| **Today** | One page across the apps you installed: what needs attention, what changed, your work. |
| **Agent terminal** | Terminals and agent programs on your server, in your browser. Off by default: start it with `--profile agents`. |
| **Audit** | A record of every change, shell and secret reveal, with how it ended. |

Everything works from the keyboard: `Ctrl K` opens commands, `:` jumps to a kind, `?` lists every shortcut.

## Quick start

You need Docker with Compose and a kubeconfig (usually `~/.kube/config`).

**1. Get the code and make the join keys**

Each app has its own join key, a secret it shares only with the hub, so the hub knows which app is calling. The keys stay in a `.env` file next to `docker-compose.yml`.

Linux and macOS:

```bash
git clone https://github.com/omnikrux/omnikrux.git && cd omnikrux
for app in KUBERNETES MONITORING EMAIL CALENDAR INFRA COMPLIANCE SECOPS ASSISTANT AGENTS; do echo "OMNIKRUX_JOIN_KEY_$app=$(openssl rand -hex 32)"; done > .env
```

Windows PowerShell:

```powershell
git clone https://github.com/omnikrux/omnikrux.git; cd omnikrux
"KUBERNETES","MONITORING","EMAIL","CALENDAR","INFRA","COMPLIANCE","SECOPS","ASSISTANT","AGENTS" | ForEach-Object { "OMNIKRUX_JOIN_KEY_$_=$([guid]::NewGuid().ToString('N'))$([guid]::NewGuid().ToString('N'))" } | Out-File -Encoding ascii .env
```

You only need a key for each app you start; the one-line loop above makes all nine, which is the easy way (`AGENTS` is for the agent terminal, which `all` does not start). The hub runs with any of them, or none. An app with no key stops at start and its log says which one to set (`docker compose logs <app>`); a missing key never stops the hub. The hub logs the apps that have no key. Cloud's key is `INFRA` and Security's is `SECOPS`.

Upgrading from a single `OMNIKRUX_JOIN_KEY`: replace it with one line per app you run. The hub then refuses that single key and says so.

Upgrading an install that already has its own join keys: for an app you add later (`COMPLIANCE`, `SECOPS`, `ASSISTANT`, or `AGENTS` for the agent terminal), add its line with a new key of its own. That app waits until you do.

**2. Build and start it**

There are no ready-made images yet, so Compose builds from source.

To start small, with only Kubernetes, you need just `OMNIKRUX_JOIN_KEY_KUBERNETES` in `.env`:

```bash
docker compose --profile kubernetes up -d --build
```

For every app:

```bash
docker compose --profile all up -d --build
```

The first build takes a few minutes. Pick the apps with the profile: `all`, or any of `kubernetes`, `monitoring`, `email`, `calendar`, `infra` (Cloud), `compliance`, `secops` (Security) and `assistant`. The hub is always started. The hub alone is `docker compose up -d hub`, and you can add apps later, for example `docker compose --profile email --profile calendar up -d`.

To drop an app: `docker compose stop <app>`, then `docker compose rm -f <app>`, then remove its entry in Settings, Apps and versions. Running again with fewer profiles does not remove a running app, and `--remove-orphans` does not either.

**3. Open http://localhost:8080**

Your clusters appear on Home. The `hub-data` volume keeps your clusters, settings and audit log, and every app except Kubernetes keeps its own in a volume named after it (`monitoring-data`, `email-data` and so on). Keep them all between runs.

**Coming from the single image?** Move your old data in once, before the first start (the old volume, `omnikrux-data` by default, is only read, never changed):

```bash
docker compose --profile migrate run --rm migrate
```

If your old volume has another name, set `OMNIKRUX_OLD_VOLUME` first.

**In a cluster?** A Helm chart is in [deploy/helm/omnikrux](deploy/helm/omnikrux). Install the hub with only the Kubernetes app, and add Monitoring later with `--set monitoring.enabled=true`:

```bash
helm install omnikrux deploy/helm/omnikrux -n omnikrux --create-namespace --set monitoring.enabled=false
kubectl -n omnikrux port-forward svc/omnikrux-omnikrux-hub 8080:8080
```

The chart has an image for the hub and one for each of the eight apps. It expects the hub's and the enabled apps' images in a registry your cluster can pull from (set `hub.image`, `kubernetes.image`, `monitoring.image` and so on). Only `kubernetes` and `monitoring` are on by default; turn another on with `--set <app>.enabled=true`. Port-forwards made from the console stay inside the pod in this setup.

## Good to know

- **Port 8080 taken?** Change the hub's published port in `docker-compose.yml`, for example `127.0.0.1:8090:8080`.
- **On Linux** the container cannot read a private `~/.kube/config`, and kind clusters need the host network. [Getting started](https://omnikrux.com/docs/user/getting-started#linux-specifics) has the commands.
- **Port-forwards** use the port range `docker-compose.yml` publishes for the Kubernetes app (30000 to 30019). See [Port-forwards](https://omnikrux.com/docs/user/kubernetes#port-forwards).
- **Cloud logins** are mounted read-only (uncomment the lines in `docker-compose.yml`), or entered in Settings and stored encrypted. See [Cloud accounts](https://omnikrux.com/docs/user/cloud).
- **Secrets** stay masked until you reveal a single key, and each reveal is written to Audit.

## Documentation

| Guide | Read it to |
| --- | --- |
| [Getting started](https://omnikrux.com/docs/user/getting-started) | Run OmniKrux, connect your clusters and look around. |
| [Kubernetes](https://omnikrux.com/docs/user/kubernetes) | Browse, troubleshoot and change things safely. |
| [Monitoring](https://omnikrux.com/docs/user/monitoring/) | Set up projects and sources, build dashboards, explore, alert, import from Grafana. |
| [Cloud accounts](https://omnikrux.com/docs/user/cloud) | Connect Azure, AWS, Google Cloud, Oracle Cloud, Hetzner or DigitalOcean. |
| [Audit and Settings](https://omnikrux.com/docs/user/audit-and-settings) | Read the audit log and manage clusters, accounts and preferences. |

Working on the code? Start with [developer setup](https://omnikrux.com/docs/developer/setup), then [testing](https://omnikrux.com/docs/developer/testing) and [architecture](https://omnikrux.com/docs/developer/architecture). All guides are listed in [omnikrux.com/docs](https://omnikrux.com/docs/).

## Built with

FastAPI and Python on the backend, React and TypeScript on the frontend, shipped as one image per part: the hub and each app.

## Status

OmniKrux is in early alpha and changes quickly. Each app has its own versions: see the [tags](https://github.com/omnikrux/omnikrux/tags).

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first: it explains how changes are reviewed and the [Contributor License Agreement](CLA.md) you sign on your first pull request.

## Security

Please report security problems privately, as described in [SECURITY.md](SECURITY.md), not in a public issue.

## License

OmniKrux is free and open source under the [GNU Affero General Public License v3.0](LICENSE). You can use it, run it for your company and change it. If you offer a modified version to others, including as a hosted service, you must share your changes under the same license.

Need a commercial license without these terms? Open an issue and ask.
