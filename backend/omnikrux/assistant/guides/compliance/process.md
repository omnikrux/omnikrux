---
title: "The compliance process"
---
# The compliance process

The Compliance app runs one process, **Get ready for ISO 27001 and SOC 2**. It checks how OmniKrux itself is set up, lists what stands in the way, helps you fix each item, and keeps every scan as dated evidence.

OmniKrux helps you meet ISO 27001 and SOC 2 controls. It does not certify anything: only an accredited auditor certifies a company, and most of the work (policies, people, suppliers, the audit itself) stays your company's work.

## Before you start

- The Compliance app runs as its own container next to the hub. In Docker Compose, set `OMNIKRUX_JOIN_KEY_COMPLIANCE` in `.env` (`openssl rand -hex 32`, different from the other join keys), and start it with `docker compose --profile compliance up -d`.
- Running the scan, attesting and accepting a risk need the **Admin** role on Compliance. Making a task needs **Operator**. Anyone with **Viewer** can read the results, the risk register and the evidence. A scan's record of who holds what, the people and their accounts takes **Auditor** or **Admin**. Where a result would name people or their mail addresses, only an **Auditor** or **Admin** sees the names. Everyone else sees how many.
- Turning compliance mode on needs **Admin** on OmniKrux too.

## The Overview

The Overview shows one card per framework with the share of controls met, for example 65 of 105. A control counts as met when at least one scan check covers it and every check that covers it passed; a control no check covers is listed as not covered yet and is never counted as met. Something you attest counts as passed from the next scan, for a year. Before the first scan the cards say Not scanned yet. **Do next** lists up to three actions: blockers to fix, then tasks that are due, then policy reviews that are overdue. **Show all** scrolls to the full list of issues below and moves keyboard focus to it; that list says how many of them are already in Do next.

A button your role may not press stays on the page, dimmed, with the role it needs written beside it, for example "Needs Admin on Compliance.". Keyboard focus still reaches it.

On the **Controls** page every row ends with a state word: **Met**, **Open** with the number of open issues, or **Not covered by a check**. The control page opens with a status card that says the same in three lines, using the same rule as the percentage on the Overview.

## Run the scan

Open **Compliance**, then **Overview**, and press **Run the scan**. A window says what the scan checks, what it changes and what stays your company’s work; **Start the scan** runs it. The scan reads what the hub says about its own settings and checks, then writes one result per check:

| Check | Passes when | Kind |
|---|---|---|
| H1 | People sign in through your identity provider (SSO) | Blocker |
| H2 | The local administrator account has a second factor | Set by compliance mode |
| H3 | At least two people from your identity provider hold Admin on OmniKrux, through a group | Warning |
| H4 | Roles go to groups, not to single people (the local administrator account aside) | Warning |
| H5 | Idle sessions end within 30 minutes, every session within 12 hours | Set by compliance mode |
| H6 | Service tokens last 90 days at most | Set by compliance mode |
| H7 | Nobody keeps a role after 90 days without signing in | Warning |
| H8 | Audit records are kept at least 400 days | Blocker |
| H9 | The audit chain is unbroken | Blocker |
| H10 | Audit events leave OmniKrux and are watched | Set by compliance mode |
| H11 | OmniKrux is reached over HTTPS | Blocker |
| H12 | The secret key comes from the environment, apart from the data | Blocker |
| H13 | A backup in the last 7 days and a restore test in the last 12 months | Blocker |
| H14 | Security events reach a notification channel beyond the bell | Warning |
| H15 | The container runs as a non-root user, without capabilities, read-only | Warning |
| H16 | Every connection to mail and clusters is encrypted | Blocker |
| H19 | Your identity provider asks for a second factor | Blocker, attested |

Every scan reads the whole install, every mail account included, whoever runs it. A check whose facts this hub does not share yet says so, as a warning that never passes.

Each connected cluster also gets its own checks: vulnerabilities, configuration checks, certificates and credential ages (see [Cluster and cloud security](https://omnikrux.com/docs/user/compliance/security)). The Access area adds a leaver check and a quarterly access review for each area (see [Who reaches what](https://omnikrux.com/docs/user/compliance/access)). When a fact cannot be read, the check says so and counts as not passed. It never guesses.

Each check links to the OmniKrux controls it covers. One control maps to both ISO 27001 Annex A ids and SOC 2 criteria, so one result is evidence for each id it maps to.

## Fix what it found

Open an issue to see what was found, the steps, and what you can do:

- **Apply**: OmniKrux changes the setting for you through the same audited setting you would use by hand (for example, keeping audit records 400 days), then scans again. It shows what is set now and what will change before you confirm.
- **Task**: work only a person can do, such as connecting single sign-on or moving the secret key. A task has an owner and a due date. The scan makes a task by itself for a new blocker while compliance mode is on, and closes a task when its check passes, or when the cluster it is about was removed from OmniKrux.
- **Task page**: a task opens on its own page, at `#/compliance/task/<id>`, from **Work** or from the Calendar. It shows the check and the framework controls, what was found and where, why it matters, how to fix it, the owner, the due date, who made it and when, and the reminders sent. Its owner can read it even without access to the other checks. An Operator can change the owner or the due date, send a reminder or open the check. **Work** has two lists: **Mine**, and for an Operator **Everyone's**, with the owner shown.
- **Owner**: always a person picked from a list, never typed text. With more than ten people you can search the list by typing. Owners typed in an earlier version are matched once to the one person whose name or email is exactly the same; the others stay as they were, with a note to pick a person. If the people cannot be read, the form says so and keeps the current owner.
- **Give to…**: an Operator gives an issue, or a whole control (from the control's page), to a person with a due date. That is its Compliance task: made if there is none, changed if there is one. The issue and control rows show the owner. A task for a whole control is not closed by a scan: an Admin attests it.
- **Attest**: for what OmniKrux cannot see, such as the second factor at your identity provider. Give it to someone, then attest the task with what you checked and where the proof is. An attestation counts for a year.
- **Set by compliance mode**: turning compliance mode on applies these settings for every person.
- **Accept as a risk**: when the company decides to live with an issue for a time. Give the reason, an owner and an end date within a year. When a risk ends or lapses while compliance mode is on, the next scan raises its issue as a new blocker.

## Turn compliance mode on

Once nothing blocks compliance mode, every blocker either passed or accepted as a risk, the Overview offers **Turn compliance mode on**. It says what compliance mode sets, then **Turn it on** scans once more and asks the hub to turn it on for you. The hub refuses while a blocker is open, or when the public address in Settings does not start with `https://`, and the Overview shows why.

The hub writes the change to the audit log and keeps the scan it was turned on with. The scan after it is kept too, as evidence that the settings changed. What compliance mode sets, and how to turn it off again, is in [Sign-in and access](https://omnikrux.com/docs/user/sign-in#compliance-mode).

## The risk register

**Risks** lists every accepted risk with its reason, owner, who accepted it and when it ends. An accepted risk no longer blocks compliance mode. When it ends, or an Admin presses **End**, the issue blocks again. Ended and expired risks stay in the register as a record.

## The daily scan

After the first scan, the Compliance app scans again once a day. After OmniKrux starts it waits about five minutes before it looks, so the other apps are up and are not read as down. While compliance mode is on, a new blocker raises a notice and a task.

## Checks from your other apps

The same scan reads the Monitoring and Calendar apps through the hub. It only reads: Compliance changes nothing there, and each issue links to the app where you fix it.

| Check | Passes when | Read from |
|---|---|---|
| M1 | Each connected cluster has an active alert rule, and Monitoring reaches its alert tool | Monitoring |
| M2 | Every active alert rule sends to a contact point that worked in the last 90 days | Monitoring |
| M3 | No notification has been owed for over an hour, and every alert that fired sent one | Monitoring |
| M4 | No silence has been active for more than 30 days | Monitoring |
| M5 | At least two people are on the on-call rota, and somebody is on call at every hour of the next 14 days, days off included | Calendar |
| M6 | Each Prometheus source in Monitoring has an active alert rule that watches capacity and reaches its alert tool | Monitoring |

All six are warnings. Each issue lists what failed by name.

- A read that fails, is over two days old or returns only part of the data never passes. The check says why.
- When there is nothing to check (no cluster, no active alert rule, no rota, or the app is not installed), the check says **Not set up** and does not pass.
- M3 answers for the open audit period, from its first day. Monitoring keeps alert history and deliveries for 7 days, so each scan records the time it could speak for and the notifications that were not sent, and the check says which days are covered and which are not. It does not pass while a day of the period is not covered. Without an open audit period it looks at the last 7 days.
- An alert that fired before its rule was last changed or removed can't be proven either way, so M3 doesn't pass while it is in Monitoring's 7 days.
- A rule that runs inside Prometheus or Loki sends through the Alertmanager its project links. M2 and M3 read that Alertmanager's own notification counters through the project's Prometheus source, so Prometheus has to scrape it. Notifications that were given up on fail the check. When nothing was sent yet, or the counters can't be told apart, the check says so and does not pass. When two receivers send by the same integration, turn on Alertmanager's `receiver-name-in-metrics` feature flag.
- M6 recognises a capacity rule by the metrics in its query (disk, memory, CPU or volume fill, such as `node_filesystem_` or `container_memory_`). A rule that reads something else, such as a recording rule, counts when its name contains `[capacity]`. A capacity rule that has no contact point, or whose notifications fail, does not count. It helps you meet ISO 27001 control A.8.6.

Each scan keeps the counts and ids behind these checks. The auditor export holds one CSV and one JSON file for each check, in the folders of the controls it covers.

## Evidence

Every scan is kept as it ran: what the hub said about itself and every result. The Overview lists the scans, and each control page shows the latest results for that control. Running the scan, giving something to a person, attesting, accepting a risk, ending one and turning compliance mode on are each written to the [audit log](https://omnikrux.com/docs/user/compliance/audit-log).

## Change records

The scan also reads the changes made through OmniKrux: every change to a cluster, every cloud apply and every change to a cloud environment's protection, from the audit log, from the first day of the earliest open audit period to today. Shells into pods and nodes and debug containers are listed too. They never wait for a second approver, so C1 to C4 do not count them. It asks Kubernetes and Cloud, through the hub, which clusters and environments are production and whether a change there waits for a second person. It only reads.

| Check | Passes when | Read from |
|---|---|---|
| C1 | Every cluster's environment is marked, every production cluster and protected cloud environment waits for a second approver, and no environment's protection was turned off during the audit period | Kubernetes, Cloud, Audit log |
| C2 | Every change was made by a person or a service token, and every change to production was approved by someone else | Audit log |
| C3 | Every cloud apply ran from its saved plan, approved when the environment is protected | Audit log, Cloud |
| C4 | No change used break-glass | Audit log |

All four are warnings. Each issue lists the changes by date, target and person.

- Production is what Kubernetes and Cloud call production at the time of the scan. Kubernetes takes a cluster's environment from its kubeconfig context name: a name with `prod` is production, one with `dev`, `test`, `sandbox` or `local` is not, and a kind cluster is always development. Any other name says **production not marked** and does not pass. C1 lists the clusters and environments it counts as not production.
- A second approver applies to changes made in Kubernetes and Cloud.
- Without an open audit period, C2 to C4 are not checked. The scan reads every change in the period, page by page. A read that fails, or that stops partway through, is said as cut and never passes.
- A change made with break-glass is not counted against C2: C4 lists it, with who and when, until you record why it was needed or accept it as a risk.
- A change by `local` (an install without sign-in) or by OmniKrux itself names no person, so it fails C2.
