---
title: "Security"
---
# Security

The Security app helps you find and fix risky settings in your CI/CD pipeline files, Dockerfiles, platform settings, organization identity and run history. It connects to GitHub, GitLab or Azure DevOps with a token, reads the files and settings that matter in each repository, and lists what it found, why it matters and how to fix it. When a fix can be written as a change to a file, Security can open it as a pull request on a new branch, so you review and merge it like any other change.

The first release brought the connections, the scans of files, the findings and the fix pull requests. The second adds platform settings, identity and run history to the same scans. The app's own screens for them come in a later release; until then the findings appear in the same findings list and the rail shows Security with a short note.

## What it scans

Security reads these files, in any folder of a repository:

| System | Files |
|---|---|
| GitHub Actions | `.github/workflows/*.yml` and `*.yaml`, composite actions `action.yml` |
| GitLab CI | `.gitlab-ci.yml`, `*.gitlab-ci.yml`, YAML files under `.gitlab/` |
| Azure Pipelines | `azure-pipelines*.yml`, YAML files under `.azure-pipelines/` and `.azuredevops/` |
| Jenkins | `Jenkinsfile`, `Jenkinsfile.*`, `*.jenkinsfile` (the file only, not a Jenkins server) |
| Docker | `Dockerfile`, `Dockerfile.*`, `*.Dockerfile`, `Containerfile` |

Each file is checked on its own. An include or template pulled from another repository is not followed; if it is not pinned to a commit, that is itself a finding. Examples of what the checks look for: actions pinned to a tag instead of a commit, workflows that run pull request code with write rights, token rights not narrowed, untrusted text such as an issue title inside a script, a script downloaded and piped into a shell, images by `latest`, containers that run as root, secrets kept in `ENV` or `ARG`.

Archived repositories are skipped. A connection covers every repository the token can see, or only the ones you choose, minus any you exclude. Security reads at most 500 of these files per repository; a larger repository is marked **partly checked**, and a file that was not read is never counted as passing. The same goes for a YAML file that repeats itself too much through aliases and merge keys, or is nested too deeply, to be read: the repository is **partly checked**, the file is named, and its earlier findings stay open.

Scans run in the background: the first one starts when you add a connection, then once a day, and you can start one at any time. Clusters, container images, cloud accounts and the other apps are read by a second daily scan, which starts with Security itself. When it cannot reach an app, for example because that app is still starting, it tries again after about 2, 10 and 30 minutes. **Scan now** works as soon as there is anything to read: a Git platform, a registry, a cluster or a cloud account. When a platform answers with a rate limit, the scan waits and goes on where it stopped.

## Settings, identity and run history

Besides files, each scan reads three more things, with the same token. All of it is read only.

**Repository settings.** Branch protection on the default branch (no protection, no required reviews or checks, force pushes allowed, admins who can skip the rules), whether a pipeline file has an owner in `CODEOWNERS`, whether pull requests from forks run without approval, whether the pipeline token can write by default, secrets that any branch can reach, self-hosted runners open to a public repository, deploy keys with write rights older than a year, and outside collaborators who can write.

**Organization identity.** Owners and members without multi-factor sign-in, an organization with more than five owners, installed apps with write rights on every repository, and organization keys with write rights older than a year. These findings belong to the organization, not to one repository.

**Run history.** Security keeps a summary of each pipeline run for 90 days: the pipeline, commit, branch, result, times and each job's times. It never stores run logs. From the summaries it works out the success rate, flaky jobs, slowest steps, queue time and minutes used. Minutes are added up from run times; no billing data is read, so they are an estimate. A pipeline with fewer than 10 runs is too small to judge. Findings come from jobs that flake on more than 5% of commits, dependencies fetched on every run with no cache, and long jobs without a timeout.

A new scan reads only the runs since the last complete read, with one day of overlap so a late run is not missed. When a platform answers with a rate limit part way through, the runs read so far are kept and the scan goes on later.

### What was not checked

A setting, organization or run history the token cannot read is never counted as passing. The finding it would feed is left as it was, and the part is listed as **not checked**, together with the right the token needs. Add the right to the token and the next scan checks it. Some parts are not read at all on some platforms and stay not checked, for example approval rules that need GitLab Premium.

| Part | GitHub | GitLab | Azure DevOps |
|---|---|---|---|
| Repository settings | Administration: read on the repository | Maintainer role on the project | Project Collection Administrator |
| Organization identity | Organization: members read | Group Owner role | Project Collection Administrator |
| Run history | Actions: read on the repository | Reporter role on the project | Build (read) on the project |

## Images and code

Security also looks at the container images you run and the code you keep, with Trivy and cosign. Trivy runs inside the Security app. Its vulnerability database is refreshed once a day; when it cannot be refreshed and is older than two days, images and code are listed as **not checked**, never as passing.

**Running images.** Security asks each cluster of the Kubernetes app which images run in it. This needs Trivy Operator in the cluster, which is how the vulnerabilities and packages of running images are read. A cluster without it, or one the Kubernetes app cannot reach, is listed as not checked.

**Registries.** Add GitHub Container Registry, Docker Hub, Harbor or Azure Container Registry to scan images that are not running yet. Choose all repositories, or only the ones you pick, minus any you exclude. Security scans the newest three tags of each repository, at most 30 new scans per run, and says when some wait for the next scan. The token is stored encrypted and never shown again. GitHub Container Registry organizations the token cannot list are shown as not checked, and a Docker Hub login that fails is shown as not checked in plain words. A repository the token may not read is listed as not checked, and the others are still scanned. Adding, changing or removing a registry starts a new images scan and is in the audit log.

**Findings for an image.** One finding per image (not per tag), titled by the image and its worst flaws (for example "nginx has 12 critical and 65 high flaws"), with the counts by severity, how many have a fix, where it runs, and its signature. When a fixable critical or high exists, Security looks at the next patch tags of the same version line, and says whether the newest of them has fewer problems and no new critical one. If a Dockerfile, manifest or Helm values file in a connected repository names the image, a fix pull request changes the tag there.

**Signatures.** Each image is checked with cosign: signed by someone you trust, signed by someone else, unsigned, or not checked. Trust defaults to the organizations and groups of the repositories your connections cover (their workflows sign with their own identity); an Admin can add cosign public keys and keyless identities under the signing settings.

**Code.** On every repository scan, Security also runs Trivy over dependency lockfiles, secrets and configuration files (Kubernetes and Helm files, Compose files). A secret is shown only in a masked form, in the findings and everywhere else. A vulnerable dependency whose fix is a plain version bump in `package.json`, `requirements.txt` or `go.mod` can be fixed by a pull request.

**Packages and search.** Security keeps the package list of each scanned image and repository, and the SBOM in CycloneDX form, which you can download. Search finds a package across all of them, for example `log4j` or `openssl < 3.0.8`.

## Clusters

Security also checks the Kubernetes you run, from two sources that work apart. **Files in a repository** (Argo CD and Flux objects, plain Kubernetes YAML) are checked without any cluster. **Live clusters** are read through the Kubernetes app, read only, and never include a Secret value, an environment variable value or the last-applied annotation. A page that needs a cluster says **No cluster connected** when there is none; it never shows zeros.

The checks cover GitOps (Argo CD and Flux: auto-sync without prune, no revision history, unpinned or failing sources), access (cluster-admin subjects and wide roles), workloads (privileged containers, root, host paths, added capabilities), network (namespaces with no NetworkPolicy), the CIS Kubernetes benchmark per section, and secrets and certificates. The same problem is listed once: a live object that Argo CD or Flux manages from a connected repository is shown on the file that declares it, with the cluster as a second place, and its fix pull request changes that file. Helm releases and Kustomize overlays are not rendered, so they are listed as not checked.

Anything that could not be read is listed under **Not checked** with the reason: the cluster or the Kubernetes app cannot be reached, a kind the service account may not list (with the `get` and `list` right it needs), Argo CD or Flux not installed, or the Trivy Operator compliance report off. The CIS benchmark needs `operator.clusterComplianceEnabled` in the Trivy Operator chart. A cluster that was only partly read keeps its earlier findings open instead of closing them.

### Suggested Kyverno policies

Security suggests eight Kyverno policies and shows, for each, whether it is on, in Audit mode, or waiting in a pull request, and which resources in your repository files and clusters it **would fail**. The check runs the Kyverno CLI in the Security app on a temporary copy of the files, deleted right after. **Turn on** (Operator) opens a pull request that adds the policy file to a repository and folder you choose. The repository defaults to the one holding your Argo CD or Flux files and the folder to where your policies already are, else `kyverno/`. The mode is Enforce when nothing would fail, else Audit. The policy is a ValidatingPolicy, which needs Kyverno 1.17 or later, or a ClusterPolicy when your cluster has Kyverno without that kind. Turn on is in the audit log. Security never installs Kyverno.

## Identity in the clouds and OmniKrux

Security also looks at who can get in. Five topics list what it found: **No MFA**, **Old keys**, **Unused admins**, **Too many owners** and **Root used**. The Identity page filters them by place: OmniKrux, each cloud account and each code platform connection.

- **OmniKrux** (read from the hub, never a secret): a local administrator account without an authenticator, a person with Admin on an app not seen for 90 days, more than 3 admins on one app, and a service token not used for 90 days where the hub knows its last use. Multi-factor sign-in of SSO users is set at your identity provider, so it is listed as not checked.
- **AWS** (the IAM credential report, which ReadOnlyAccess allows): root used in the last 90 days, root with access keys or without MFA, users with a console password and no MFA, access keys older than 90 days or unused for 90 days, and admins not used for 90 days.
- **Google Cloud**: service account keys older than 90 days, and more than 3 owners on one project.
- **Azure**: more than 3 Owners on a subscription, and a guest with Owner where Azure shows the guest flag. Azure MFA needs a paid Entra ID license, so it is listed as not checked.

The limits are fixed (90 days, more than 3 owners or admins). The fixes are written steps with where to change it, such as the People page of OmniKrux or the cloud's IAM page; Security never changes users, keys or grants. Only a Security Operator or higher sees names and emails. A Viewer sees the topics and counts ("3 users without MFA"), because the API leaves the names out, not only the screen. This holds for the code platform identity findings too.

## The home page

Security opens on one strip of counts: Critical, High and Medium. Each count opens Findings with that severity already chosen. Beside the counts are the sources they rest on (Code, Clusters, Identity, Exposure and Images), each marked read, partly read, not read or not set up. A count never stands alone when a source was not read: the line next to the number says so, for example "2 sources not read". A source that is not set up shows in its chip and in one setup prompt, and an area with nothing set up shows Not set up, never a zero.

Below the strip, one line per place says why a source could not be read and which sources it touches, for example "kind-prod: couldn't read the cluster (Clusters, Exposure)". The top right of every Security page says only the state of the last scan, or why Scan now is off.

Under that is **Fix first**. Equal findings of one cluster (same check, severity and reasons, in any namespace) make one row, for example "Falco: Warning and up, 12 pods" with the cluster and its namespaces under the title. The number is the real one, and the row opens to every single finding, each with its steps. Findings with different reasons never share a row. At the bottom, at most one prompt says what to set up next, such as connecting a code platform.

## Exposure and Fix first

**Exposure** lists the places where something can be reached from outside, and what runs behind each one. The entry points come from three sources that are read apart: the Ingress and Service files of your repositories, the live clusters (read through the Kubernetes app) and the exposure findings of the Cloud app (an open admin port, an open Kubernetes API, a public database, a load balancer). A live object that a connected repository declares is shown once, on the file. A LoadBalancer is internet facing unless its source ranges leave out 0.0.0.0/0. A NodePort or an external IP **may be reachable**: Security cannot see your network, so it says so and does not guess. A source that could not be read is listed with the reason, and its earlier entry points are kept.

Security downloads two free lists once a day over HTTPS: CISA's Known Exploited Vulnerabilities (KEV) and the EPSS scores of FIRST. They are matched to your image vulnerabilities by CVE id (a vulnerability with only a GHSA id has no exploit data). When a download fails, the old data stays and the page says when it was loaded and what failed. Two checks use them: **Known exploited vulnerability reachable from the internet** (critical) and **Likely exploited vulnerability reachable from the internet** (high, EPSS of 10% or more), one finding per entry point and vulnerability.

**Fix first** shows the few findings that matter most, in this order: internet facing with a KEV vulnerability behind it, internet facing with an EPSS of 10% or more, Cloud exposure of admin ports, all ports, a public database or an open Kubernetes API, a KEV vulnerability that is not internet facing, critical identity findings, then by severity and due date. Ties go to the higher EPSS. Without exploit data it falls back to severity and says so.

**Public on purpose** (Operator) keeps an entry point in the list with a reason, for a site that is meant to be public. It leaves the second and third group of Fix first, but a known exploited vulnerability behind it stays at the top. Marking and undoing are in the audit log, and the record is written first.

## Findings

Every finding has a severity, a status, an owner you can set and a due date that follows from the severity: critical in 7 days, high in 30, medium in 90, low without a date. A new critical finding also sends a notice to the bell.

A finding with an owner is that person's task until it is fixed, accepted or gone. It shows in **Work** in Compliance, on the board and on its due day in the Calendar. The owner is picked from the list of people, and the due date is optional. The list shows the owner and the due day, and the finding also says who gave it (**Given by**). **What was found** always says something: for a detection the event as named fields (masked ones are marked), and when there is nothing to show, one sentence saying why.

- **Fixed**: the next scan no longer finds it, for example after a fix pull request was merged.
- **Accepted**: an Operator can accept a finding with a reason and an end date at most a year away. Its page shows the reason, who accepted it and until when. When the date passes, the finding is open again.
- **Turned off**: an Admin can turn a check off for one repository or for all of them. Its findings are closed, and you can turn it back on.

Each repository gets a score from 0 to 100 from its open findings: a critical one weighs most, a low one least.

**The list.** Search, severity, status, area, repository or cluster and owner sit in one row. Every choice is kept in the address, so a link or the back button returns to the same list. The count reads like "38 of 268", and Clear filters resets all of them. Each row shows where the finding is and how long it has been open. Three different sentences tell an empty list apart: nothing found, nothing for these filters, and not read yet.

**One problem, counted once.** When Security's own check and Trivy report the same problem on the same line (a secret kept in ENV, a container that runs as root, a base image by latest, no healthcheck), the finding of Security's own check is the one you see. Its page says "Also found by Trivy" with Trivy's own rating, and the Trivy twin is closed with the words "Counted once".

**The finding page.** A Status card holds the state, the owner (an Operator can change it), the due date and the repository score. Accept risk opens its form on the same page and keeps a half-written reason if you close it. While a call runs, every button that changes something is off, so a double press does nothing twice. Open in GitLab, GitHub or Azure DevOps goes to the file and line on the platform.

**A repository that cannot be read.** A repository with no Dockerfile, pipeline or Kubernetes file shows "Nothing to check here" and no score. One the platform could not read shows "Could not be read. The next scan tries again." Neither is shown as clean.

## Tokens and the rights they need

The **How to get this** box on the connect form walks through making the token. The token is stored encrypted and is never shown again, not even to an Admin. To change it, type a new one. Scanning only reads; the write rights are needed only to open fix pull requests. The rights for settings, identity and run history are optional and listed under [what was not checked](#what-was-not-checked).

| Platform | To scan files | To open fix pull requests |
|---|---|---|
| GitHub and GitHub Enterprise Server | Fine-grained token: Metadata and Contents, read. Classic token: `repo` (`public_repo` for public repositories only) | Contents and Pull requests, read and write; Workflows, read and write, to change files under `.github/workflows`. Classic token: `repo` and `workflow` |
| GitLab and self-managed GitLab | `read_api` | `api`, and the Developer role or higher on the project |
| Azure DevOps and Azure DevOps Server | Code (Read) | Code (Read and write); on the repository, the Contribute, Create branch and Contribute to pull requests permissions |

For GitHub Enterprise Server and self-managed GitLab, give the server address. For Azure DevOps the address is the organization, for example `https://dev.azure.com/acme`, or the server address with the collection. Addresses must use `https`; plain `http` is accepted only for an address on the same machine.

## What a fix pull request does

A fix comes in two steps, and nothing reaches the platform before the second.

1. **Plan.** Security reads the file again at the commit it scanned, applies the fix and shows you the exact change as a diff. If the file changed since the scan, it asks you to scan again first.
2. **Open.** Security writes the audit record first; if the audit log cannot be written, nothing is sent. Then it creates a new branch named `omnikrux/fix-<check>-<random>` from that same commit, commits the changed files there and opens a pull request titled `Security fix: <finding>`. The description says what was found, why it matters, which file and line, and that it was opened from OmniKrux Security.

Security never pushes to the default branch and never changes platform settings. A settings, identity or run finding is never fixed by a pull request: it comes with written steps for you to follow on the platform. If the default branch moved since the scan, the pull request is not opened: scan again and plan the fix anew. A fix that needs an outside answer, such as the commit to pin an action to or the user a container should run as, comes as written steps instead of a pull request.

Once an hour Security looks at the fix pull requests it opened. A merged one starts a new scan of that repository, which marks the finding fixed. One closed without merging leaves the finding open with a note.

## SIEM: hosts and log sources

The **SIEM** page shows what Wazuh sees, next to what Security knows about your machines. Link a Wazuh you already run (its server API, its indexer and a read login) or install one in a cluster from the page. Without a SIEM, Findings, Exposure and Identity keep working.

**A Wazuh that is already in a cluster.** The page looks at every connected cluster you may read and lists each Wazuh it finds, by Service name, as "Wazuh is running in `cluster`, namespace `namespace`". A cluster it could not look at is named, so no answer is never read as "no Wazuh". **Link it** (Admins only) reads the logins from the Secrets that Wazuh's own pod uses and the certificate from the Secret that holds it, tests the manager and the indexer, and only then saves the link. You type nothing unless a part could not be read; then only that part is asked for. Reading the Secrets needs the right to act in that namespace, as revealing a Secret does, and it is written to the audit log (Secret names only, never a value) before the Secrets are read. The logins are stored encrypted and are never shown. OmniKrux finds a Wazuh whose manager answers on port 55000 and indexer on port 9200; one on other ports is linked by its addresses.

**Getting the values.** Every form that asks for a token, key or address has a **How to get this** box with short numbered steps, commands you can copy and a link to the maker's own page. It is open the first time and stays folded once you fold it. The steps are written against the maker's current pages; where a page cannot be confirmed the step links to it instead of describing it.

- **Hosts** lists your cloud machines and cluster nodes with their Wazuh agent, the alerts of the last 24 hours by level, and any other Security findings on the machine. Open a row for its latest alerts. Alerts show the rule, level, agent, time and place, never the raw log line.
- A machine with no agent can get one with **Install agent**, or in bulk with ticks. Where OmniKrux cannot run it, the reason is shown with a command to copy and run yourself. **Add agent to every node** runs one agent per node in a cluster. Installs show their plan first and are in the audit log; with the Compliance switch on they wait for a second person (the button then reads **Ask for approval**).
- **Log sources** lists cloud logs Wazuh can read (for example CloudTrail), whether each is reporting, and three steps to start: what to turn on in your cloud, a read only login for Wazuh, and the block for Wazuh's configuration. For a Wazuh OmniKrux installed, **Add to Wazuh** applies it and restarts the manager (about a minute); for a linked Wazuh you add the block yourself. OmniKrux never turns on cloud logging for you and never shares its own cloud logins.
- If the indexer cannot be reached, alerts are not read and the page says so; agents are still shown and numbers from before carry their time.
- Alerts of level 12 or higher, agents disconnected for more than a day, and machines with no agent for more than a day also become Security findings.

Viewers and Operators can see the page. Only Admins link, unlink or install Wazuh, and install agents. The Wazuh link and the destinations are in **Settings, SIEM**; passwords there are write only.

## Sending to a SIEM

An Admin can send what Security finds, and the OmniKrux audit log, to the tools your team already watches. A destination is one of Wazuh, Splunk, Elastic, Microsoft Sentinel or a syslog server over TLS.

- Only changes are sent: a finding that is new, changed, fixed, accepted or open again, and each audit record. Nothing old is sent when you add a destination.
- Each destination can send findings, the audit log, or both, and has a **Send test event** button that tells you in plain words what went wrong if it fails.
- Tokens, API keys and client secrets are write only: you can replace them but never read them back. To change a destination's address you enter the secret again.
- Addresses must use HTTPS (plain HTTP only to this machine). The certificate is always checked; if your server uses a private authority, paste its CA certificate. There is no switch to skip the check.
- If a receiver is down, events wait in a queue and are retried, from 30 seconds up to 30 minutes apart. The queue keeps 7 days or 200,000 events per destination; beyond that the oldest are dropped and the count is shown.
- The Wazuh destination writes to the Wazuh indexer, into the index `omnikrux-events-YYYY.MM`, directly for a Wazuh you linked and through the Kubernetes app for one OmniKrux installed.
- Sentinel bills ingestion per GB in your Azure account.

Viewers and Operators can see the destinations; only Admins add, change, test or remove them, and each of those is in the audit log.

## Detections

The **Detections** page shows what built-in rules found in the logs Security reads: the OmniKrux audit log, cloud audit logs, Kubernetes Events and, when installed, Falco alerts and the Kubernetes API audit log. It helps you find these events. It does not stop them.

- **Detections** lists them newest first. Filter by source, rule, state and time range. Open a row to see why it matters, what to check and the raw event. Operators and Admins can mark a detection as looked at, dismiss it or reopen it.
- **High and critical** detections also become findings and raise a bell notice. Medium and low ones stay on this page.
- **Rules** lists the built-in rules by source. Admins turn each on or off and set the night hours and the production-only option where a rule has them. Night hours are in server time (UTC). One setting leaves out the calls the Trivy Operator makes itself.
- **Sources** shows which logs are being read and when, and what is not connected yet. Falco is optional: an Admin installs it per cluster from this page through the usual plan and confirm step. On a self-run cluster the page also gives the steps to send the API audit log to Falco. On a managed cluster the cloud audit log is read instead.

A source that cannot be read is shown as not read, never as clean.

## Who can do what

| Role | Can |
|---|---|
| Viewer | See connections, repositories, findings and fix pull requests, without the names of owners and of people who accepted or started something |
| Operator | Also start scans, set owners, accept findings, open fix pull requests and mark an entry point public on purpose |
| Admin | Also add, change and remove connections and registries, set the signing trust, turn checks off and manage SIEM destinations |

Roles are granted per app in Settings, like the other apps; see [Sign-in and access](https://omnikrux.com/docs/user/sign-in). New and changed connections and registries, signing settings, owners, acceptances, checks turned off and opened pull requests are all in the audit log.
