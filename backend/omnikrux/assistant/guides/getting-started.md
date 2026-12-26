---
title: "Getting started"
---
# Getting started

This guide takes you from nothing to a running console that shows your clusters.

## What you need

- Docker with Compose (or a Kubernetes cluster and Helm, see [Install with Helm](#install-with-helm)).
- A kubeconfig with at least one working context (usually `~/.kube/config`), only if you use the Kubernetes app. Without it, name the other apps (`sh install.sh monitoring calendar`) and nothing asks for a cluster.

At first start OmniKrux prints a setup code to the hub's log; the first screen asks for it and creates the administrator (see [Sign-in and access](https://omnikrux.com/docs/user/sign-in)). The commands below publish the console on `127.0.0.1` only, and the Helm chart gives it a `ClusterIP` Service. Reach it from other machines only over HTTPS.

## How it is put together

OmniKrux is a hub plus apps, each in its own container. The hub holds the shell, your clusters, cloud accounts, settings and the audit log, and it is the only part you open in the browser. You start the apps you want, and the hub shows them in the left rail. An app that is not started simply does not appear. The apps are:

- [Kubernetes](https://omnikrux.com/docs/user/kubernetes): clusters, resources, logs, shells and safe changes.
- [Monitoring](https://omnikrux.com/docs/user/monitoring): dashboards, metrics, logs and alerts.
- [Email](https://omnikrux.com/docs/user/email): your Microsoft 365, Gmail and IMAP mail.
- [Calendar](https://omnikrux.com/docs/user/calendar): events, a task board, on-call and change windows.
- [Cloud](https://omnikrux.com/docs/user/cloud-resources): what runs in your cloud accounts, and changes through plans.
- [Compliance](https://omnikrux.com/docs/user/compliance/process): checks of your installation against ISO 27001 and SOC 2 controls.
- [Security](https://omnikrux.com/docs/user/security): risks in pipelines, images, code and clusters, and security events.

## Install with one command

Linux and macOS (not tried on macOS yet):

```bash
curl -fsSL https://raw.githubusercontent.com/omnikrux/omnikrux/main/install.sh | sh
```

Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/omnikrux/omnikrux/main/install.ps1 | iex
```

The script makes a folder `omnikrux` where you run it, gets `docker-compose.yml`, writes the missing join keys into `.env` (readable only by you), starts the hub and Kubernetes, waits for the hub and prints the address and the command that reads the setup code. You need no clone and no Git program. To read the script before you run it, download it first:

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

- Name apps to start them, or `all`: `sh install.sh monitoring calendar`, `powershell -ExecutionPolicy Bypass -File .\install.ps1 all`, or `curl ... | sh -s -- all`.
- Run it again from the same place to add an app or to rebuild the apps you have from the newest code. It keeps every key and volume and never overwrites your `docker-compose.yml`; delete that file to get a newer one.
- Set these before the first run to change them: `OMNIKRUX_PORT` (default 8080), `OMNIKRUX_REF` (the branch or tag, default `main`). They are kept in `.env`, except `OMNIKRUX_REF`, which is kept as `OMNIKRUX_SOURCE`, the address Compose builds from.
- On macOS the script publishes port-forwards on `127.0.0.1`, so while one is open, other containers on the Mac can reach it. To stop that, run `sudo ifconfig lo0 alias 127.0.0.2` yourself (again after a restart), remove `OMNIKRUX_PORT_FORWARD_HOST` from `.env` and run the script again.

The later commands on this page run inside the `omnikrux` folder.

### A sample cluster to look around

No cluster of your own? Ask for a small local one, with three apps that work and four that are broken on purpose, each for you to find:

```bash
curl -fsSL https://raw.githubusercontent.com/omnikrux/omnikrux/main/install.sh | sh -s -- --sample
```

It needs [kind](https://kind.sigs.k8s.io/docs/user/quick-start/), which the script does not download. The first time, it downloads about 430 MB, and the cluster uses about 900 MB of memory while it runs. It appears in OmniKrux as the cluster **Sample**. It has its own kubeconfig file in the `omnikrux` folder: your `~/.kube/config`, your current context and your other clusters are not touched. It has no metrics-server, so CPU and memory readings are not shown for it.

To add it later, or to remove it, run these inside the `omnikrux` folder (on Windows, in Git Bash):

```bash
curl -fsSLO https://raw.githubusercontent.com/omnikrux/omnikrux/main/scripts/sample-cluster.sh
sh sample-cluster.sh
sh sample-cluster.sh remove
```

### What it takes

Measured on 25 December 2026 on one machine (12 cores, 16 GB of memory, Windows with Docker Desktop), with a small demo cluster. Your numbers will differ.

| | Kubernetes only | All apps |
| --- | --- | --- |
| Images on disk | about 320 MB | about 1.1 GB |
| Memory, idle for ten minutes | about 260 MB | about 1.1 GB |
| From `up` to the first screen, images already built | 17 to 20 s | 40 to 46 s, with other work running |

The first build without a cache was not measured, and neither was anything on macOS, where the installer has not been tried.

## Install with Compose

To do the steps yourself instead, each app has its own join key, a secret it shares only with the hub, so the hub knows which app is calling and an app can act only as itself. The keys stay in a `.env` file next to `docker-compose.yml`. Get the code and make the keys.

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

You only need a key for each app you start; the loop above makes all nine, which is the easy way (`AGENTS` is for the agent terminal, which `all` does not start). The hub runs with any of them, or none. An app with no key stops at start, and `docker compose logs <app>` says which variable to set; a missing key never stops the hub, which logs the apps that have no key. Cloud's key is `INFRA` and Security's is `SECOPS`. Each key you do set must be at least 32 characters and different from the others; the hub refuses to start otherwise and says which key is wrong.

Upgrading from a single `OMNIKRUX_JOIN_KEY`: replace that line in `.env` with one line per app you run. Until you do, the hub stops and says so. Upgrading an install that already has its own join keys: for an app you add later (`COMPLIANCE`, `SECOPS`, `ASSISTANT`, or `AGENTS` for the agent terminal), add its line with a new key of its own. That app waits until you do.

These commands build from source; to skip the build, see [Ready images](#ready-images). To start small, with only Kubernetes, you need just `OMNIKRUX_JOIN_KEY_KUBERNETES` in `.env`:

```bash
docker compose --profile kubernetes up -d --build
```

For every app:

```bash
docker compose --profile all up -d --build
```

Then open http://localhost:8080. The first build takes a few minutes. The first screen asks for the setup code from the hub's log:

```bash
docker compose logs hub | grep "Setup code"
```

In Windows PowerShell:

```powershell
docker compose logs hub | Select-String "Setup code"
```

The hub reads your kubeconfig from `~/.kube` and keeps its state in the `hub-data` volume. Every app except Kubernetes keeps its own in a volume named after it (`monitoring-data`, `email-data`, `calendar-data`, `infra-data`, `compliance-data`, `secops-data`, `assistant-data`). Keep them all between runs.

### Ready images

The hub, Kubernetes, Email, Calendar, Compliance, the Assistant and the agent terminal (two images) have public, signed images for amd64 and arm64, under `ghcr.io/omnikrux/`. **Monitoring, Cloud and Security have none yet.** There is no `latest` tag: you name the release. `main` can be ahead of the images, so some of what this guide describes may be only in a build from source. The images are for a new install: do not switch an install built from `main` to them, its database is newer and the apps will not start.

To use them, you need only `docker-compose.yml` in a folder, no clone. Put these two lines in `.env` next to the join keys:

```bash
OMNIKRUX_IMAGES=ghcr.io/omnikrux/omnikrux
OMNIKRUX_TAG=0.1.0-alpha.4
```

Then start the apps with `--no-build`, for example `docker compose --profile kubernetes up -d --no-build --wait`. The [README](https://github.com/omnikrux/omnikrux#ready-images) has the whole sequence for an empty folder.

To run Monitoring, Cloud or Security beside them, build just that app from the same release. For Monitoring, add its join key and the source to build from to `.env`, then build and start:

```bash
echo "OMNIKRUX_JOIN_KEY_MONITORING=$(openssl rand -hex 32)" >> .env
echo "OMNIKRUX_SOURCE=https://github.com/omnikrux/omnikrux.git#hub-v0.1.0-alpha.4" >> .env
docker compose --profile kubernetes --profile monitoring build monitoring
docker compose --profile kubernetes --profile monitoring up -d --no-build --wait
```

In Windows PowerShell:

```powershell
Add-Content .env "OMNIKRUX_JOIN_KEY_MONITORING=$([guid]::NewGuid().ToString('N'))$([guid]::NewGuid().ToString('N'))"
Add-Content .env "OMNIKRUX_SOURCE=https://github.com/omnikrux/omnikrux.git#hub-v0.1.0-alpha.4"
docker compose --profile kubernetes --profile monitoring build monitoring
docker compose --profile kubernetes --profile monitoring up -d --no-build --wait
```

Cloud (`infra`, key `OMNIKRUX_JOIN_KEY_INFRA`) and Security (`secops`, key `OMNIKRUX_JOIN_KEY_SECOPS`) work the same way. Leave `--build` off these commands, or every app is built, and do not run `docker compose pull` with these three profiles: there is nothing to pull for them. To move to a newer release, change the tag in both lines of `.env`, build those apps again and run `up`.

To check that an image was built by the OmniKrux publish workflow, with the [GitHub CLI](https://cli.github.com) signed in:

```bash
gh attestation verify oci://ghcr.io/omnikrux/omnikrux-hub:0.1.0-alpha.4 --repo omnikrux/omnikrux --signer-workflow omnikrux/omnikrux/.github/workflows/publish.yml
```

### Choose your apps

The profile picks the apps. The hub always starts.

| Command | Starts |
| --- | --- |
| `docker compose --profile all up -d` | the hub and all eight apps |
| `docker compose --profile kubernetes up -d` | the hub and Kubernetes |
| `docker compose --profile monitoring up -d` | the hub and Monitoring |
| `docker compose --profile email up -d` | the hub and Email |
| `docker compose --profile calendar up -d` | the hub and Calendar |
| `docker compose --profile infra up -d` | the hub and Cloud |
| `docker compose --profile compliance up -d` | the hub and Compliance |
| `docker compose --profile secops up -d` | the hub and Security |
| `docker compose --profile assistant up -d` | the hub and the Assistant |
| `docker compose --profile agents up -d` | the hub and the agent terminal (not part of `all`, see [Agent terminal](https://omnikrux.com/docs/user/agent-terminal)) |

Repeat `--profile` to start several, for example `docker compose --profile kubernetes --profile email up -d`. The hub alone, with no app, is `docker compose up -d hub`.

Run the command again later with another profile to add an app. To drop one, run `docker compose stop monitoring` and then `docker compose rm -f monitoring`. Running the command again with fewer profiles, even with `--remove-orphans`, does not remove a running app. The app shows as not responding in Settings, Apps and versions until you remove it from the list there. Removing an app from the list deletes nothing in its volume.

### Moving from the single image

Older OmniKrux ran as one image with one `omnikrux-data` volume. Move that data once, before the first start of the new setup:

```bash
docker compose --profile migrate run --rm migrate
```

Clusters, cloud accounts and the audit log go to the hub's volume and the Monitoring tables to Monitoring's. The old volume is only read and stays as it was, so you can go back. If it has another name, set `OMNIKRUX_OLD_VOLUME` first.

### Things to know about Compose

- Host port 8080 busy? Put `OMNIKRUX_PORT=8090` in `.env`.
- OmniKrux only answers to `localhost`, `127.0.0.1`, `[::1]` and `*.localhost`. To use another name, add `OMNIKRUX_ALLOWED_HOSTS: omnikrux.example,localhost` under the hub's `environment`.
- A kubeconfig server on `127.0.0.1` or `localhost` (kind, minikube, k3d) points at the container itself, so OmniKrux rewrites it to `host.docker.internal` and says so on the cluster's band.
- Port-forwards use the range `docker-compose.yml` publishes for the Kubernetes app (30000 to 30019). See [port-forwards](https://omnikrux.com/docs/user/kubernetes#port-forwards).
- Cloud logins: uncomment the read-only mounts under the hub in `docker-compose.yml`, or enter them in Settings.
- Each app sits on its own network with the hub, so the apps cannot reach each other.
- Every container runs as uid 10001 with a read-only root filesystem and no Linux capabilities; only `/data` and `/tmp` are writable. Volumes from earlier versions already belong to uid 10001, so upgrading needs no step.

### Linux specifics

- `~/.kube/config` is normally mode 0600, but the containers run as uid 10001 and cannot read it. OmniKrux logs a warning and starts without it. Copy it somewhere readable and point the hub's volume line at that folder:

  ```bash
  mkdir -p ~/.omnikrux-kube && install -m 644 ~/.kube/config ~/.omnikrux-kube/config
  ```

- kind publishes its API server on the host's `127.0.0.1`, which `host.docker.internal` cannot reach on Linux. Create the kind cluster with an `apiServerAddress` the containers can reach, or run OmniKrux from source (see [Setup](https://omnikrux.com/docs/developer/setup)).

## Install with Helm

The chart in `deploy/helm/omnikrux` runs the hub and the apps you choose in a cluster. It needs the image of the hub and of each app you turn on (`omnikrux-hub`, `omnikrux-kubernetes`, `omnikrux-monitoring`, and so on) in a registry the cluster can pull from; set `hub.image`, `kubernetes.image`, `monitoring.image` and the others to match. For the [ready images](#ready-images), set each one's `repository` (`ghcr.io/omnikrux/omnikrux-hub`, `...-kubernetes` and so on) and `tag` (`0.1.0-alpha.4`), for example `--set hub.image.tag=0.1.0-alpha.4` (the agent terminal's shell image is `agents.shell.image`); keep Monitoring off (`monitoring.enabled=false`), or push your own build of it to your registry.

```bash
helm install omnikrux deploy/helm/omnikrux -n omnikrux --create-namespace --set monitoring.enabled=false
kubectl -n omnikrux port-forward svc/omnikrux-omnikrux-hub 8080:8080
```

The first screen asks for the setup code from the hub's log (`kubectl -n omnikrux logs deploy/omnikrux-omnikrux-hub | grep "Setup code"`; in Windows PowerShell use `Select-String` in place of `grep`). Open http://localhost:8080 and add your clusters in Settings with Add from a kubeconfig; nothing is mounted from your machine.

- **Apps:** `kubernetes.enabled` and `monitoring.enabled` (both `true` by default); `email.enabled`, `calendar.enabled`, `infra.enabled` (Cloud), `compliance.enabled`, `secops.enabled` (Security) and `assistant.enabled` (the Assistant) are `false` by default. Change one with `helm upgrade --set monitoring.enabled=true`; the other pods are not restarted.
- **Join keys:** the chart makes one key on first install, keeps it on upgrades and derives each app's own key from it. To keep it, Helm reads the Secret back, so the account that runs Helm needs read access to Secrets in that namespace. Argo CD and `helm template` cannot read the Secret back, so there the chart refuses to render until you set `joinKey` (at least 32 characters, from your own secret store) or `existingJoinKeySecret`. That is your own Secret with the entries `join-key-kubernetes`, `join-key-monitoring`, `join-key-email`, `join-key-calendar`, `join-key-infra`, `join-key-compliance`, `join-key-secops` and `join-key-assistant` (and `join-key-agents` when `agents.enabled`), each at least 32 characters and all different. Upgrading from a version with one shared key: a Secret with only the old shared key stops the upgrade with a message; add the eight entries, and `join-key-agents` too when the agent terminal is on (`openssl rand -hex 32` each) and upgrade again. The chart checks every one of them: if your Secret lacks one, for example because it was made before the Compliance or Security app, the upgrade stops and names each missing entry. Pods restart when `joinKey` changes.
- **Storage:** the hub and every app you turn on, except Kubernetes, get a PersistentVolumeClaim (`hub.persistence`, `monitoring.persistence`, and so on). Helm keeps them when you uninstall, so a reinstall finds your data; delete them yourself to start clean.
- **Reach:** only the hub has a Service for people, `ClusterIP` by default (`hub.service.type`). NetworkPolicies (`networkPolicy.enabled`, on by default) let only the hub reach the apps and only the apps reach the hub's internal port. The hub's web port takes no traffic from other pods unless you list the sources in `networkPolicy.hubIngressFrom` (NetworkPolicy `from` entries, for example your ingress controller's namespace); `kubectl port-forward` still works. The chart has no Ingress; if you add one, list it there, set `allowedHosts` to its host name and serve it over HTTPS. App pods may reach the hub, other pods in the cluster, DNS and the internet, but never the cloud metadata addresses; `networkPolicy.appEgressExcept` lists those blocked ranges (default `169.254.0.0/16` and `100.100.100.200/32`), so add to it if your cloud uses another address.
- **Agent terminal:** off by default (`agents.enabled=false`). Turn it on with `--set agents.enabled=true`: the chart then runs the agent app and a separate shell pod with its own 10 Gi home volume, kept when you uninstall. The shell has no sign-in of its own and runs the programs a person starts, so its network rules are its only gate: it reaches DNS, the hub's web port and the internet, but not the rest of the cluster or private ranges (open single ranges with `agents.shell.egressAllow`). Turn on `networkPolicy.enabled` and check that your network plugin enforces it before you let anyone use it. With `allowedHosts` set, keep `localhost` in it. See [Agent terminal](https://omnikrux.com/docs/user/agent-terminal).
- **Security:** every pod runs as uid 10001 with a read-only root filesystem, a `/tmp` emptyDir, no Linux capabilities, the runtime's default seccomp profile and no service account token.
- **Extra settings:** `extraEnv` is a map of environment variables for every pod (for example `OMNIKRUX_AUDIT_KEEP_DAYS`, or `OMNIKRUX_DEBUG_IMAGE` on a cluster with no internet). For one pod only, use `hub.extraEnv` or `<app>.extraEnv`; the pod's own value wins. With `existingJoinKeySecret`, change `joinKeyVersion` (any text) after you rotate that Secret, so every pod restarts and picks up the new keys.
- **Health:** every pod has a liveness probe, so Kubernetes restarts one that stops answering. Each app also has a readiness probe (`/api/ready`) that checks its database answers, so a pod that cannot read its data gets no traffic. A startup probe gives a first start up to 20 minutes (a large database update) before that check begins. On stop, open streams are closed after 8 seconds; the Kubernetes app gets 40 seconds to finish. Compose does not restart an unhealthy container by itself.
- **Port-forwards:** a port-forward made from the console listens inside the Kubernetes app's pod, so it is not reachable from your machine in this setup.

## How clusters get in

On every start OmniKrux imports the contexts in `/kube/config`. A context that is no longer in the file is removed again, but only when every configured file was read; a missing or unreadable mount never removes clusters. You can also add a kubeconfig from Settings (see [Audit and Settings](https://omnikrux.com/docs/user/audit-and-settings)) or connect a cloud account (see [Cloud accounts](https://omnikrux.com/docs/user/cloud)).

If Home says "No clusters yet", add one in Settings: paste a kubeconfig, or connect a cloud account to find yours. To use a file instead, the kubeconfig must be found at `/kube/config` in the hub: check the hub's `volumes` line in `docker-compose.yml` and restart.

## First look around

After you sign in you land on **Today**, and the OmniKrux logo at the top of the rail (`Alt 0`) brings you back to it:

1. **Needs attention.** What needs someone in every app you may use: failing Pods and unreachable clusters, firing alerts, findings to fix first, Cloud and Compliance issues. A line above the list says how many apps answered. An app that did not answer in time is named there, so an empty list never hides one that is down. A Security finding or a Compliance issue says who has it (**Owner**) or **Nobody yet**.
2. **On call and My work.** Who is on call now, and your work: what is given to you in Security, Compliance and Calendar and is overdue, then your next seven days (your meetings, maintenance windows and what falls due), then up to five things given to you that are due later, then up to five with no date. Each line opens its item. Your meetings are shown only to you.
3. **Recently changed.** The latest entries of the audit log, for auditors and administrators.
4. **Team.** The people with the most recent sign-ins, for those who may see People.
5. **Get started.** For administrators, the first steps (connect a cluster, a cloud account, mail and calendar, invite someone, set up Monitoring), each marked done from what is really set up. Hide it when you no longer need it.
6. **Incidents.** Open incidents, one sentence each, and **See all** for the full page.

The left rail shows each app you started, then Audit and Settings. A red dot on an app means critical findings, an amber dot means warnings, and a hollow grey dot means the app could not be read, so it is never shown as clean. Point at the icon to read the exact words. The numbers are the ones Today already shows. Settings, Apps and versions lists them and their state. For example:

| App | Key |
| --- | --- |
| Today | `Alt 0` |
| Kubernetes | `Alt 1` |
| Monitoring | `Alt 2` |
| Email | `Alt 3` |
| Calendar | `Alt 4` |
| Cloud | `Alt 5` |
| Compliance | `Alt 6` |
| Security | `Alt 7` |
| Chat | (no number) |
| Agent terminal | (no number) |
| Audit | `Alt 8` |
| Settings | `Alt 9` |

Kubernetes opens on Home:

1. **Search.** Press `/` and type a pod, deployment, node or cluster name. `↑` `↓` choose a result and `Enter` opens it.
2. **Clusters.** One tile per cluster, the ones with a problem first, with its failing Pods and **Open** to go and look.
3. **Discovered clusters.** Clusters found through connected cloud accounts.

From a cluster you can press `:` to jump to any kind, `Ctrl K` for the command palette, or `?` for every shortcut available on the current screen.

`Ctrl K` works in every app, not only Kubernetes. Type two letters or more and it also asks the other apps: clusters, people, mail subjects, calendar events, findings and controls, plus the settings pages and "Go to Today". An app that cannot answer is listed as not read, never as nothing found. If you may change Calendar, `task call bank fri` adds a task with that date: the row shows the title and the date before you press Enter, and `Tab` keeps every word as the title with no date. The rail's chevron shows the app names, and `Alt 1` to `Alt 9` open the apps even while a field has focus. On a narrow screen the bar at the bottom holds Today, Alerts (with its count), On call, Mail and More; the More sheet also holds the assistant, and wide tables and logs scroll sideways.


Next: [Kubernetes](https://omnikrux.com/docs/user/kubernetes).

## Stopping and resetting

Run `docker compose --profile all down` (add `-v` only to also delete the data volumes). Port-forwards stop with it, and a node shell that was never closed stops by itself after 15 minutes (see [Kubernetes](https://omnikrux.com/docs/user/kubernetes#logs-and-shells)).

Tabs and pinned kinds are saved in the browser, not on the server. Clearing this site's data in your browser resets them; it does not touch the clusters in the data volume.
