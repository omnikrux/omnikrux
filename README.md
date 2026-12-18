<p align="center">
  <a href="https://omnikrux.com"><img src="docs/assets/omnikrux-banner.svg" alt="OmniKrux: one place for everything" width="100%"></a>
</p>

<p align="center">
  <a href="https://omnikrux.com"><b>omnikrux.com</b></a>
  &nbsp;·&nbsp; <a href="#quick-start">Quick start</a>
  &nbsp;·&nbsp; <a href="https://omnikrux.com/docs/">Documentation</a>
  &nbsp;·&nbsp; <a href="CONTRIBUTING.md">Contributing</a>
</p>

OmniKrux is a web console for your infrastructure that runs on your own machine or in a cluster. A small hub holds the shell, your clusters and the audit log, and each app (Kubernetes, Monitoring) runs in its own container next to it. Point it at your kubeconfig and cloud logins, and it shows every cluster in one place: what is running, what is failing, its logs and metrics, and safe ways to change it.

> **Early alpha.** Sign in with your single sign-on provider, or with the break-glass administrator created from the setup code in the log at first start. Roles inside each app are still coming: anyone with access to an app can change things in it, so give app access only to people you trust with it.

## What it does

| App | What you get |
| --- | --- |
| **Kubernetes** | Every cluster and every kind, custom resources included. Live logs, shells, port-forwards, CPU and memory. Changes (edit, scale, restart, roll back, drain, delete) are shown as a diff first and run only after you confirm. |
| **Monitoring** | Connects to the Prometheus and Loki you already run. Ready-made views, your own dashboards, Explore for metrics and logs, and alerts. Imports dashboards from a file or straight from Grafana. |
| **Cloud accounts** | Connects Azure, AWS, Google Cloud, Oracle Cloud, Hetzner and DigitalOcean, and finds the Kubernetes clusters of the first four for you. |
| **Audit** | A record of every change, shell and secret reveal, with how it ended. |

Everything works from the keyboard: `Ctrl K` opens commands, `:` jumps to a kind, `?` lists every shortcut.

## Quick start

You need Docker with Compose and a kubeconfig (usually `~/.kube/config`).

**1. Get the code and make the join keys**

Each app has its own join key, a secret it shares only with the hub, so the hub knows which app is calling. The keys stay in a `.env` file next to `docker-compose.yml`.

Linux and macOS:

```bash
git clone https://github.com/omnikrux/omnikrux.git && cd omnikrux
for app in KUBERNETES MONITORING EMAIL CALENDAR INFRA COMPLIANCE SECOPS ASSISTANT; do echo "OMNIKRUX_JOIN_KEY_$app=$(openssl rand -hex 32)"; done > .env
```

Windows PowerShell:

```powershell
git clone https://github.com/omnikrux/omnikrux.git; cd omnikrux
"KUBERNETES","MONITORING","EMAIL","CALENDAR","INFRA","COMPLIANCE","SECOPS","ASSISTANT" | ForEach-Object { "OMNIKRUX_JOIN_KEY_$_=$([guid]::NewGuid().ToString('N'))$([guid]::NewGuid().ToString('N'))" } | Out-File -Encoding ascii .env
```

Upgrading from a single `OMNIKRUX_JOIN_KEY`: replace it with these eight lines. Compose stops and names the missing key until you do.

Upgrading an install that already has its own join keys: add the lines it is missing, `OMNIKRUX_JOIN_KEY_COMPLIANCE`, `OMNIKRUX_JOIN_KEY_SECOPS` or `OMNIKRUX_JOIN_KEY_ASSISTANT`, each with a new key of its own, before the hub starts again. Cloud's key is `INFRA` and Security's is `SECOPS`.

**2. Build and start it**

```bash
docker compose --profile all up -d --build
```

The first build takes a few minutes. Pick the apps with the profile: `all`, or any of `kubernetes`, `monitoring`, `email`, `calendar`, `infra` (Cloud), `compliance`, `secops` (Security) and `assistant`. The hub is always started. To change the choice later, run the command again with another profile and `--remove-orphans`.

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

The chart expects the three images in a registry your cluster can pull from (set `hub.image`, `kubernetes.image` and `monitoring.image`). Port-forwards made from the console stay inside the pod in this setup.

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
