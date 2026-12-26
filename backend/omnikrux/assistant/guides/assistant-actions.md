---
title: "What the assistant can do"
---
# What the assistant can do

This page covers the [assistant window](https://omnikrux.com/docs/user/assistant) and [your own agent](https://omnikrux.com/docs/user/assistant#connect-your-own-agent-mcp) connected through MCP. Both use the same tools. Both read and change only what your role allows.

A change is first **prepared**: it waits as a card in the window until you review it and apply it. The window never applies a change itself. A connected agent can, but only if you [turn asking off](#ask-me-before-applying-changes).

An agent reads an app only when its **Read** box for that app is ticked, and prepares changes there only when **Prepare changes** is ticked too.

Changes marked "counts as deleting" below are the ones **Ask me before deleting** holds back.

## Kubernetes

| It can read | It can prepare | It stays with you |
| --- | --- | --- |
| Clusters, lists of objects, object and pod details with their events, pod logs, object YAML (Secret values masked), Deployment revisions | Create or edit one object from YAML, resume a CronJob, run a CronJob now, uncordon a node. Counts as deleting: scale, restart, roll back, suspend a CronJob, cordon, drain, evict a pod, delete an object | Creating or editing a Secret |

## Monitoring

| It can read | It can prepare | It stays with you |
| --- | --- | --- |
| Clusters and the monitoring tools found in them, projects, groups, contact points (names and types, never addresses), dashboards, alert rules, firing alerts, incidents, silences, metric and log queries through a project | Set up or rename a project, link a source, add a tool found in the project's cluster to the project, create or change a group, create, save, copy or restore a dashboard, create, change, pause or resume an alert rule, create a silence. Counts as deleting: delete a dashboard or alert rule, unlink a source, end a silence | Anything not in the list |

**Add a tool to a project** saves a tool found in the project's cluster as a source and links it to the project. A dashboard that needs a tool the project does not have is refused until the tool is added, and the plan says which panels would return nothing now.

## Cloud

| It can read | It can prepare | It stays with you |
| --- | --- | --- |
| Accounts and totals, resources, coverage, environments, plans, drift, grade findings, spend. The data is a copy read every few hours | Read the accounts again, check for drift, reopen a finding, start a plan of an environment. Counts as deleting: accept or expect a drift item, dismiss a finding | Applying, approving, rejecting or cancelling a plan, putting a drifted resource back, logins, secrets, state buckets and access |

## Security

| It can read | It can prepare | It stays with you |
| --- | --- | --- |
| Findings, checks, detections and their rules, exposure, clusters, repos, people's names, what was not checked. Not the evidence or the code of a fix | Start a scan, set a finding's owner or due date, reopen an accepted finding. Counts as deleting: accept a finding, turn a check off or on again, change a detection's state, turn a detection rule on or off, mark an entry point public on purpose or undo that | Fixing a finding (the **Fix** button), connections, registries, signing keys and the SIEM link |

## Email

| It can read | It can prepare | It stays with you |
| --- | --- | --- |
| Your mail accounts and folders, conversation headers, search, and the text of one conversation when your question asks what it says | Save a new mail, reply or forward as a draft, mark, flag, archive or move mail, snooze it, create a folder, add a reply template (Email Admins). Counts as deleting: move mail to Trash, end a snooze, replace an existing draft | Sending mail, deleting mail for good, changing a draft that has files |

## Calendar

| It can read | It can prepare | It stays with you |
| --- | --- | --- |
| Your meetings, on call, maintenance and code freeze windows, tasks, board columns, checklists, your days off, people on call, reminder problems | Add or change tasks, windows, on-call shifts, your days off, checklists and your own events without guests. Counts as deleting: delete a task, window, shift or event | Events with guests, because they send invitations |

## Compliance

| It can read | It can prepare | It stays with you |
| --- | --- | --- |
| The latest scan with its issues, tasks and accepted risks, policies, names of evidence files (never the files), coverage, controls, records, people's names | Run a scan, add or change a task, add or change a record, add or change a policy draft. Counts as deleting: accept a risk, end an accepted risk. Some of these need the Admin role | Attesting, reminders, publishing a policy, reviews, evidence, deleting and audit periods |

The assistant and agents can also search and read these guides.

In the window, a provider that is not on your network gets Mail and Calendar contents only after an administrator records consent. For an agent, **Read Email** and **Read Calendar** start off, and what it reads goes to the agent's own AI provider.

## Ask me before applying changes

This switch is for a connected agent. Find it under **Settings**, then **OmniKrux assistant**, then **Connect your own agent**, in the agent's group. It shows when **Prepare changes** is ticked. It is on for every new connection, so everything the agent prepares waits for you.

Only you can turn it off, in your browser, and OmniKrux asks you to confirm. From then on the agent applies what it prepares, as you. The audit log names the agent and you. Changes prepared while the switch was on still wait for your click.

## Ask me before deleting

This second switch appears when the first one is off, and starts on. While it is on, a change that counts as deleting waits for your click. That includes changes that only hide a warning, such as accepting a finding or a risk.

If you turn it off too, the agent also deletes without asking, and you do not type a name to confirm. Turning **Ask me before applying changes** on again turns this one on again.

## What still waits for you

Even with both switches off, a change waits in the window when:

- it is a Kubernetes change on a production cluster, or on a cluster whose environment is unknown;
- it is a refresh or sync of an Argo CD Application, or a reconcile of a Flux object;
- it needs a reason from you or a second person's approval;
- it is a Kubernetes create, edit or rollback of the kind listed below;
- the app says it cannot be done as prepared;
- the agent has applied 60 changes in the last hour.

On a cluster marked [read only until someone unlocks it](https://omnikrux.com/docs/user/kubernetes#read-only-until-someone-unlocks-it) the agent cannot prepare or apply a change at all, also while you have it unlocked.

The production rule is for Kubernetes changes only. Changes in other apps, such as Monitoring, apply even when they concern a production system.

A Kubernetes create or edit always waits when:

- the object is of any kind other than Namespace, ConfigMap, Service, PersistentVolumeClaim, HorizontalPodAutoscaler, PodDisruptionBudget, Deployment, StatefulSet, Job or CronJob;
- it touches `kube-system`, `kube-public` or `kube-node-lease`;
- it edits a Namespace, or creates one with pod security labels;
- a PersistentVolumeClaim names an existing volume;
- a Service is a LoadBalancer, NodePort or ExternalName, or has external IPs;
- a workload uses the host's network, processes or ports, a host path, a privileged container or added capabilities;
- a workload gains a Secret, a service account other than `default`, or another special volume type.

The same rules cover a rollback: one that brings back a version with such rights, or in one of those namespaces, waits for you.

The agent is told what happened: applied, or waiting and why. If an app does not answer, the agent is told it is not known whether the change was applied. Check the app before you apply it again.
