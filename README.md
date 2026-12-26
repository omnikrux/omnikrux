<p align="center">
  <a href="https://omnikrux.com"><img src="docs/assets/omnikrux-banner.svg" alt="OmniKrux: one place for everything" width="100%"></a>
</p>

<p align="center">
  <a href="https://omnikrux.com"><b>omnikrux.com</b></a>
  &nbsp;·&nbsp; <a href="#quick-start">Quick start</a>
  &nbsp;·&nbsp; <a href="https://omnikrux.com/docs/">Documentation</a>
  &nbsp;·&nbsp; <a href="CONTRIBUTING.md">Contributing</a>
</p>

OmniKrux is a web console for your infrastructure that runs on your own machine or in a cluster. A small hub holds the shell, sign-in, Today and the audit log, and each app (Kubernetes, Monitoring, Email, Calendar, Cloud, Compliance, Security and the Assistant) runs in its own container next to it. Install only the apps you want. Point it at the kubeconfig, cloud logins or mail accounts you want it to read, and it shows what needs someone in one place, with safe ways to change it.

> **Early alpha.** Sign in with your single sign-on provider, or with the break-glass administrator created from the setup code in the log at first start. Each person gets a role on each app: Admin, Operator (changes things), Viewer (looks), Auditor (reads the audit trail), and Member (Compliance only). Give Operator and Admin only to people you trust with that app.

<p align="center">
  <img src="docs/assets/today.jpg" alt="Today: the critical findings and the crashing Pod that need someone, what changed, and the steps to get started" width="100%">
</p>
<p align="center">
  <img src="docs/assets/kubernetes-pod.jpg" alt="Kubernetes: a crash looping Pod with its containers, the reason it was killed, its events, and buttons for logs, shell and port-forward" width="32%">
  <img src="docs/assets/monitoring-dashboard.jpg" alt="Monitoring: the ready-made cluster health dashboard with nodes, Pods, CPU and memory requested" width="32%">
  <img src="docs/assets/security-findings.jpg" alt="Security: a list of findings, worst first, each with where it was found and who owns it" width="32%">
</p>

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
| **Incidents** | One page for everyone signed in: what is broken now and what was fixed in the last 7 days. Needs Monitoring. |
| **Assistant** | Answers questions about what the other apps show, using a model you choose. |
| **Today** | One page across the apps you installed: what needs attention, what changed, your work. |
| **Agent terminal** | Terminals and agent programs on your server, in your browser. Off by default: start it with `--profile agents`. |
| **Audit** | A record of every change, shell and secret reveal, with how it ended. |

Everything works from the keyboard: `Ctrl K` opens commands, `:` jumps to a kind, `?` lists every shortcut.

## Quick start

You need Docker with Compose. A kubeconfig (usually `~/.kube/config`) only if you use the Kubernetes app; without it, run `sh install.sh monitoring calendar` and nothing asks for one. No clone, no Git program and no keys by hand.

Linux and macOS (not tried on macOS yet):

```bash
curl -fsSL https://raw.githubusercontent.com/omnikrux/omnikrux/main/install.sh | sh
```

Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/omnikrux/omnikrux/main/install.ps1 | iex
```

The script makes a folder `omnikrux` where you run it, gets `docker-compose.yml`, writes a random join key for every app into `.env` (only you can read it), starts the hub and Kubernetes and prints the address, `http://localhost:8080`, with the command that reads the setup code. The script builds from the newest code, so the first run takes several minutes; on a new install, to skip the build, use the [ready images](#ready-images).

**Read it first**, if you prefer:

```bash
curl -fsSLO https://raw.githubusercontent.com/omnikrux/omnikrux/main/install.sh
less install.sh
sh install.sh
```

```powershell
irm https://raw.githubusercontent.com/omnikrux/omnikrux/main/install.ps1 -OutFile install.ps1
notepad install.ps1
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

**More apps:** name them, or `all`: `sh install.sh monitoring calendar` or `powershell -ExecutionPolicy Bypass -File .\install.ps1 all`. From the one-line form: `curl ... | sh -s -- all`. The apps are `kubernetes`, `monitoring`, `email`, `calendar`, `infra` (Cloud), `compliance`, `secops` (Security), `assistant` and `agents` (the agent terminal, which `all` does not start).

**Run it again** from the same place at any time: it keeps every key and every volume, and rebuilds the apps you have from the newest code of the branch you installed. Your `docker-compose.yml` is never overwritten; delete it to get a newer one. Another port: set `OMNIKRUX_PORT` before the first run.

**On macOS**, while a port-forward is open, other containers on the Mac can reach it; to stop that, run `sudo ifconfig lo0 alias 127.0.0.2` (lost at a restart), remove `OMNIKRUX_PORT_FORWARD_HOST` from `omnikrux/.env` and run the script again.

**From a clone:** `git clone https://github.com/omnikrux/omnikrux.git`, then, from the folder you cloned into, `sh omnikrux/install.sh` (or `powershell -ExecutionPolicy Bypass -File .\omnikrux\install.ps1`) builds your copy.

Each app has its own join key, a secret it shares only with the hub. To manage them yourself, see [Getting started](https://omnikrux.com/docs/user/getting-started). Upgrading from a single `OMNIKRUX_JOIN_KEY`: run the script, or add one line per app.

To drop an app: `docker compose stop <app>`, then `docker compose rm -f <app>`, then remove its entry in Settings, Apps and versions. Running again with fewer profiles does not remove a running app, and `--remove-orphans` does not either.

Then open http://localhost:8080: with the Kubernetes app, your clusters appear on Home. The `hub-data` volume keeps your clusters, settings and audit log, and every app except Kubernetes keeps its own in a volume named after it (`monitoring-data`, `email-data` and so on). Keep them all between runs.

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

### Ready images

The hub, Kubernetes, Email, Calendar, Compliance, the Assistant and the agent terminal have public, signed images (amd64 and arm64). **Monitoring, Cloud and Security have none yet**: [build those from source](https://omnikrux.com/docs/user/getting-started#ready-images). The images are a release, so `main` can be ahead of them. There is no `latest` tag; to update, change `OMNIKRUX_TAG`.

They are for a new install: do not switch an install built from `main` to them, its database is newer and the apps will not start.

In a new, empty folder (not named like an older install's folder, or Compose reuses its data), on Linux and macOS (not tried on macOS yet; there, also add the line `OMNIKRUX_PORT_FORWARD_HOST=127.0.0.1` to `.env` before `up`, see above):

```bash
curl -fsSLO https://raw.githubusercontent.com/omnikrux/omnikrux/main/docker-compose.yml
(umask 077; printf '%s\n' OMNIKRUX_IMAGES=ghcr.io/omnikrux/omnikrux OMNIKRUX_TAG=0.1.0-alpha.4 "OMNIKRUX_JOIN_KEY_KUBERNETES=$(openssl rand -hex 32)" > .env)
docker compose --profile kubernetes up -d --no-build --wait
docker compose logs hub | grep "Setup code"
```

Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/omnikrux/omnikrux/main/docker-compose.yml -OutFile docker-compose.yml
"OMNIKRUX_IMAGES=ghcr.io/omnikrux/omnikrux", "OMNIKRUX_TAG=0.1.0-alpha.4", "OMNIKRUX_JOIN_KEY_KUBERNETES=$([guid]::NewGuid().ToString('N'))$([guid]::NewGuid().ToString('N'))" | Out-File -Encoding ascii .env
docker compose --profile kubernetes up -d --no-build --wait
docker compose logs hub | Select-String "Setup code"
```

Then open http://localhost:8080. For another app, add its key to `.env` (`OMNIKRUX_JOIN_KEY_EMAIL`, `_CALENDAR`, `_COMPLIANCE`, `_ASSISTANT` or `_AGENTS`, each different) and its `--profile` to the command.

**In a cluster,** from a clone, the chart takes the same images:

```bash
helm install omnikrux deploy/helm/omnikrux -n omnikrux --create-namespace --set monitoring.enabled=false \
  --set hub.image.repository=ghcr.io/omnikrux/omnikrux-hub --set hub.image.tag=0.1.0-alpha.4 \
  --set kubernetes.image.repository=ghcr.io/omnikrux/omnikrux-kubernetes --set kubernetes.image.tag=0.1.0-alpha.4
```

## What it takes

Measured on 25 December 2026 on one machine (12 cores, 16 GB of memory, Windows with Docker Desktop), with a small demo cluster. Your numbers will differ.

| | Kubernetes only | All apps |
| --- | --- | --- |
| Images on disk | about 320 MB | about 1.1 GB |
| Memory, idle for ten minutes | about 260 MB | about 1.1 GB |
| From `up` to the first screen, images already built | 17 to 20 s | 40 to 46 s, with other work running |

The first build without a cache was not measured, and neither was anything on macOS, where the installer has not been tried.

## Good to know

- **Port 8080 taken?** Put `OMNIKRUX_PORT=8090` in `.env`, or set it before you run the script.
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
