---
title: "Kubernetes"
---
# Kubernetes

The Kubernetes app shows every cluster in OmniKrux side by side, live. Open it with `Alt 1`.

## Home

Home is where a new tab starts.

- **Search.** Press `/` to focus the search box. It searches clusters, kinds and Pods in every cluster at once. Results are grouped (Clusters, Kinds, Pods, and a "Find ... in ..." entry that opens a kind with your text as its filter). `↑` `↓` move, `Enter` opens, `Esc` clears.
- **Clusters.** One tile per cluster: clusters that can't be reached come first, then clusters with failing Pods, then healthy ones, by name. The line on top adds up the failing Pods and says how many clusters could not be counted.
  - A tile shows how many Pods are failing, up to three of the worst ones (most restarts first), **View all N failing Pods**, how many Pods restarted today, and **Open**, **Nodes** and **Events** with their counts. A count that can't be read is left out, never shown as 0.
  - A cluster that can't be reached says why in one sentence, with **Open**, **Retry** and **Details** for the full message.
  - Opening a Pod from a tile selects that exact Pod and shows its details. If the Pod has been replaced, OmniKrux does not open a same-name replacement. **Back** returns to Home.
  - **Connect an account** appears while no cloud account is connected. See [Cloud accounts](https://omnikrux.com/docs/user/cloud).
- **Discovered clusters.** See [Cloud accounts](https://omnikrux.com/docs/user/cloud).
- **Recently closed.** Reopen a tab you closed.

## Kinds and tables

Every kind a cluster serves is listed, custom resources included, under its fully qualified name such as `pods`, `deployments.apps` or `widgets.example.omnikrux.dev`. A kind a cluster does not serve says "This cluster doesn't serve {kind}." instead of showing an empty table.

- The row of kind tabs shows your pinned kinds. Change them in [Settings](https://omnikrux.com/docs/user/audit-and-settings#pinned-kinds) or from a kind tab's menu (right-click it, or press the menu key or `Shift F10`). Each other tab shows how many objects of its kind the scoped clusters hold; a tab shows no number while it is loading, when a cluster cannot be reached, or for Helm releases.
- `:` jumps to any kind. `Ctrl K` opens the command palette: kinds, views, apps, clusters and the actions of the selected row. `:` does not work while you type in a field; `Ctrl K` does, except in the YAML editor or a terminal. In the other apps `Ctrl K` goes to apps, clusters and settings, and searches the other apps (see [Getting started](https://omnikrux.com/docs/user/getting-started)).
- `←` `→` move between kind tabs.

### Filters

Above the table:

- Status chips (for kinds that have a status) and a **Namespace** chip.
- A **Clusters** chip to limit the tab to some clusters.
- A text filter ("Filter by name, label or image"), focused with `/`.
- **Add filter** for a column filter: text, pick-list, number or age, depending on the column. For example Events' Last seen can be filtered to "within 1 h". Active column filters appear as chips; remove a chip to remove its filter, or use **Clear all**.

Filters combine. Filters and sort belong to the workspace tab and return after a reload.

### Sorting, columns and bullets

- Click a sortable column heading to cycle ascending, descending and unsorted. Sorting stays within each cluster. CPU and Memory sort by the live usage, with rows that have no reading last.
- Drag the divider between two headers to resize a column. Double-click it to fit the column to its content. On a focused divider, `←` `→` resize and `Enter` resets.
- Pods show one bullet per container beside their status, init containers included. Green dot: running and ready. Amber dot: running but not ready, or waiting. Rose diamond: failing. Hollow ring: finished. Hover for the container name, reason and restart count. At most six bullets show; `+n` holds the rest.

### Moving around

`↑` `↓` select rows. Row keys work as soon as a kind opens, without clicking the table.

## Details

`Enter` or `d` opens the selected row's details inline, under the row; press again to close. The details have four tabs:

| Tab | Key | Shows |
| --- | --- | --- |
| Describe | `1` | The object described, with live status |
| YAML | `2` (or `y` from the table) | The manifest |
| Events | `3` | Events, including why a container was killed or can't start |
| Metrics | `4` | Live CPU and memory (see below) |

In the details, `←` `→` and `Home` `End` move between the tabs. `Esc` closes the details.

### Why a Pod fails

The details of a Pod that is not healthy start with one sentence saying why: an image that cannot be pulled, a missing Secret or ConfigMap, no node with room, out of memory, a failing check or a crash with its exit code. **Logs** and **Events** beside it open what backs it up, and after a crash the last five log lines of that run are shown. The reason comes from what the cluster reports, by fixed rules. When no rule fits, OmniKrux repeats what Kubernetes says, or says nothing.

In the Pods list the status carries the short cause. Above the table, a line counts the Pods for each cause; choose one to see only those Pods, and choose it again to see all.

### Compare with another object

**Compare with…** in the details puts this object's YAML beside another object of the same kind. Pick a cluster, a namespace and a name; an object with the same name is suggested. Status and the fields the cluster fills in are left out, and a switch shows them. Secret values stay hidden, so OmniKrux cannot say whether two of them match. Comparing changes nothing.

### Across OmniKrux

A Pod, workload, namespace or Node can show an **Across OmniKrux** section at the foot of **Describe**. It lists what the other apps hold about the same object: its Monitoring dashboards and firing alerts, the Calendar windows that name it, the Cloud resource behind it, and open Compliance issues and Security findings. Each line opens the object in the app that owns it. Only apps you can reach are asked, and what you may not see is left out. If no app has anything, or an app is not installed, the section is not shown; an app that does not answer says so instead of staying silent.

### Metrics

CPU and memory for Pods and nodes need metrics-server on the cluster. Without it the cluster's band says why and the columns stay empty. Numbers are shown only while live: after a failed poll, or 45 seconds without a good one, they disappear rather than freeze. A Pod's bar compares usage with its limit, else its request, else its node's allocatable capacity; hover the bar to see the basis.

### Requested against used

Open it from Home, or type its name in the command palette. It lists each workload with the CPU and memory its Pods ask for, what they use right now, their limit, and the difference (requested minus used), with totals on top. Filter by cluster and namespace, and click a column heading to sort. You see only the namespaces you may read.

It is one moment from the metrics server, not a history, and it gives no advice on numbers. **none** means no request or limit is set. Without metrics-server the page says so and still shows what is requested, and when only some Pods of a workload have numbers it says how many. With Monitoring connected, the **CPU** and **Memory** links open the workload's history there.

## Logs and shells

Logs and shells open in the dock at the bottom of the page. The dock is one row of tabs, each labelled with its cluster, namespace and Pod, so you can see where your keystrokes go. When the tabs don't fit, "{n} open" lists every session with a search box.

### Logs

- `l` on a Pod opens the **follow log**. It follows whichever Pod you select, waiting a quarter second after you stop moving. If the selected row is not a Pod it keeps the last Pod and says why.
- `Shift L` pins a log as its own tab. A pinned log never follows the row. `Shift L` inside the follow log pins its Pod.
- `p` opens the previous logs (the run before the last restart). They can take about a minute to appear after a restart.
- On a Deployment, StatefulSet or DaemonSet, `l` opens the logs of all its Pods in one view; each line says which Pod it came from.
- Controls: a container picker (the Pod's default container is used first), **Timestamps** and **Wrap** toggles, **Download**, and search with `Ctrl F` (`Enter` for the next match, `Shift Enter` for the previous). At most 50,000 lines are kept in the browser, and OmniKrux says when older ones were dropped. When the stream reconnects and lines of a Pod may be missing, a marker names the Pod and the times. A request for more than 100,000 tail lines is refused, and a workload's logs read at most 10,000 lines from each Pod.
- When most lines on screen are JSON objects, a **Table** toggle appears. It shows time (UTC), level and message in columns, and **Fields** adds other fields as columns. A line that is not JSON stays whole on its own row. Choose a row to read the whole object. Search, follow and **Download** work as in the plain view.

### Shells

- `s` on a Pod opens a shell in one of its containers. If a container cannot run a shell, start a debug container next to it. Debug containers and node shells use `busybox:1.36.1`, pinned by its digest, unless you add `OMNIKRUX_DEBUG_IMAGE: your/image:tag` under the `kubernetes` service's `environment` in `docker-compose.yml` (Helm: `kubernetes.extraEnv`); the image needs a shell. An ephemeral debug container stays in the Pod until the Pod is deleted.
- `s` on a node opens a node shell. It creates a privileged Pod in the `default` namespace on that node, with full access to the node. OmniKrux deletes the Pod when you close the session. A node shell lasts at most 15 minutes. A Pod left behind stops by itself then and OmniKrux deletes it within a few minutes.
- A shell that gets no input for 30 minutes is closed, and says so. A node shell's Pod is deleted when that happens.
- Every open of a shell, debug container or node shell is written to the [audit log](https://omnikrux.com/docs/user/audit-and-settings#audit).

### Keyboard zones

Which keys work depends on where the keyboard is.

| Zone | Keys |
| --- | --- |
| Table | `↑` `↓` move, `l` follow log, `Shift L` pin a log, `p` previous logs, `s` shell, `Alt ↓` into the logs, `Ctrl Del` delete (reviewed first), `1`–`4` detail tabs while details are open |
| Logs | `↑` `↓` `PgUp` `PgDn` scroll, `Home` / `End` (or `G`) top and live end, `←` `→` switch dock tab, `Ctrl F` search, `Shift L` pin this log, `Ctrl Del` close the tab, `Esc` or `Alt ↑` back to the table |
| Shell | Every key is the shell's, `Esc` included. `Alt ↑` goes back to the table. When the shell has ended (`exit`, `Ctrl D`), `Enter` closes its tab |

`Esc` never closes a log; it returns to the same table row. `Ctrl \` switches the dock between one pane and two panes side by side. Open a second session first: with only one, the button explains why it is disabled. The dock belongs to the Kubernetes app: it shows only there, and your sessions are still open when you come back from another app.

## Changing things

Edit, scale, restart, roll back (Deployments), suspend, resume and run now (CronJobs), delete, cordon, uncordon, drain and evict (Pods) all follow the same steps:

1. **Review.** OmniKrux shows the cluster, the object and a diff.
2. **Confirm.** You confirm in the dialog.
3. **Audit.** The change is written to the audit log. If the log cannot be written, nothing is applied.
4. **Apply.** OmniKrux applies exactly what you reviewed.

What you review is kept on the server for 300 seconds and used once. If the object changed in the meantime you read "{Kind} {name} changed since you reviewed this change. Review it again." A review opens with **Cancel** focused (or the name field when the name must be typed), so an `Enter` pressed as it opens changes nothing; `Ctrl Enter` confirms any review.

A production cluster carries the word **Production** in red on every page, panel, dialog and terminal. Deleting or draining on a production cluster asks you to type the object's name.

OmniKrux guesses a cluster's environment when it first adds it, from its name (cloud tags can raise a cluster to production). An administrator sets it in Settings, per cluster: **Not set**, **Development** or **Production**.

With [compliance mode](https://omnikrux.com/docs/user/sign-in#compliance-mode) on, a change to a production cluster waits for a second person. The review's button says **Ask for approval**; confirming writes the request to the audit log and changes nothing yet. The Kubernetes home lists it under **Waiting for approval**, and a bell notice goes to the people who can see that cluster or namespace. Another person with Operator there (never the one who asked, never a service token) chooses **Approve**, with an optional reason, and the change runs exactly as reviewed, recorded as the requester's change with who approved it. Approving checks the requester's access again, with their roles as they are now: if they lost it meanwhile, the request ends as **The requester no longer has access**, the audit log records it and nothing runs. After approving a drain, the approver follows its progress in the list, without **Cancel**. An approval from a break-glass sign-in is allowed, and the request and its audit record say so. If the object changed meanwhile, it fails as any stale review does. **Reject** needs a reason; the requester can **Withdraw**. A request expires after 24 hours, and a decided one stays listed for an hour so the requester sees the outcome. A break-glass sign-in applies at once: its audit record says so and a warning notice goes out. Waiting requests are kept in memory: a restart of the Kubernetes app drops them, and the requester asks again. So does deleting a namespace, PersistentVolume, PersistentVolumeClaim or custom resource definition, or deleting or draining a node, on any cluster.

### Read only until someone unlocks it

An administrator can turn on **Read only until someone unlocks it** for a cluster, in Settings beside its environment. It is off for every cluster until then, and it works on any cluster, not only production.

While it is on, OmniKrux refuses every change to that cluster: reviews, a review made before the switch, a change waiting for approval, terminals, debug containers and node shells. Reading, logs and port-forwards keep working.

- **Unlock** asks for a short reason and opens the cluster for you alone, in that browser, for 30 minutes. It gives no new right: you need Operator there, and typed names, reasons and second approvals stay. An approver unlocks for themselves too.
- It ends after 30 minutes, with **Lock again**, when you sign out, or when OmniKrux restarts. An open terminal then closes and says why.
- The assistant, connected agents and API tokens can never unlock it, and your unlock does not open it for them.
- Unlocks, how they ended and refused changes are in the audit log.

The lock covers changes to the cluster made through OmniKrux. It does not cover:

- a drain or an install that is already running: it goes on to its end;
- a tool that already deploys to the cluster, such as Argo CD or Flux, also when it runs on another cluster;
- what Monitoring sends to a tool in the cluster: silences to Alertmanager and alert rules to Loki;
- changes the Cloud app makes to the cluster's own cloud resources.

### By kind

| Kind | Keys on a selected row |
| --- | --- |
| Pods | `l` follow log, `Shift L` pin, `p` previous logs, `s` shell, `f` port-forward |
| Deployments | `s` scale, `r` restart, `l` logs of all Pods (roll back is in the details) |
| StatefulSets | `s` scale, `r` restart, `l` logs of all Pods |
| ReplicaSets | `s` scale |
| DaemonSets | `r` restart, `l` logs of all Pods |
| Services | `f` port-forward |
| Nodes | `c` cordon, `u` uncordon, `r` drain, `s` shell on the node |
| Secrets | `x` open the secret's keys, then reveal the focused one |

Right-click a row (or press the menu key) for the same actions in three groups: **Look**, **Change** and, last, the red ones (**Evict**, **Delete**), each with its key. Without Operator the Change items stay in the menu, off, with the reason said once. In the details the buttons run Logs, Shell, Port-forward, Edit, then the red ones, then Close; an off button keeps its label and a line under the toolbar says why.

On every kind `Enter` or `d` opens the details and `y` the YAML. `e` edits and `Ctrl D` (or `Ctrl Del`) deletes, only on kinds that allow it. Helm releases are read-only; use `helm` to change them.

- **Edit.** The YAML editor reviews with `Ctrl Enter`. `Esc` leaves the editor onto **Review changes**, and `←` `→` move between **Review changes** and **Discard**.
- **Scale.** Enter the number of replicas. Scaling a ReplicaSet that a Deployment owns warns that the Deployment puts the count back.
- **Restart.** Restarts every Pod of the workload.
- **Roll back.** Pick a revision; the previous one is chosen to start with.
- **Suspend and Resume (CronJobs).** Only the one that applies shows, in the row menu and the details. Suspend sets `spec.suspend` and nothing else: no new Jobs start until you resume, and running Jobs go on. A suspended CronJob shows **Suspended** in the list and the details.
- **Run now (CronJobs).** Creates one Job from the job template, the same as `kubectl create job --from=cronjob/<name>`, with the CronJob as its owner. It works while the CronJob is suspended and the review says so; the schedule does not change. With the concurrency policy `Forbid` and a Job of that CronJob running, the review warns that both run together. When it is done, **Open Job** takes you to the new Job. These items have no keys.
- **Cordon and uncordon.** Mark a node unschedulable or schedulable.
- **Drain.** Options: "Evict pods without a controller" and "Delete emptyDir data". Drain runs as a job you can watch and cancel; the node stays cordoned if it stops.
- **Refresh and Sync (Argo CD Applications).** The details show the sync state, health, revision and the last result. **Refresh** asks Argo CD to read the source again. The **Sync** review names the app, the cluster and namespace it deploys to, the revision and what is out of sync. Sync applies that revision with the app's own sync options, never deletes extra objects and never forces. If a sync is already running, the review says so and starts no other.
- **Reconcile now (Flux).** For Kustomizations, HelmReleases and their sources. The details show whether the object is ready, its revision and whether it is suspended. A suspended object is not reconciled.
- These buttons work through the Kubernetes API with your own rights, so there is no Argo CD address or password to set. They show only when you may patch the object. An agent can prepare one of these changes; a person always applies it.
- **Delete an Argo CD Application.** The review says whether what it deployed is deleted with it (its resources finalizer is set, and you type the name) or stays in the cluster, no longer managed by Argo CD.
- **Delete.** Select several rows with their checkboxes (up to 50) and use **Delete selected** to review them together. The review shows, for each item, what will happen and a "Show what changes" diff, the same as deleting one.

### New from YAML

**New**, beside the filter on a resource list, opens an editor with a small template for that kind. `n` on the list, or **New from YAML** in the command palette, opens an empty one. Paste up to 20 documents separated by `---` (a `List` counts as its items) and choose the namespace for those that name none.

**Review** asks the cluster to check every object without saving it. Each one gets a row: **will be created**, **refused** (it already exists; the row links to its Edit YAML) or **problem**, with the reason. **Create** makes only the objects marked **will be created**, namespaces and custom resource definitions first. Each is audited on its own. If one fails, creating stops: nothing is rolled back, and the result says what was created.

New from YAML only creates. It never changes an object that exists. An object in a namespace that the same paste creates is checked by the cluster only when it is created. A custom resource whose definition is in the same paste needs a second review, after the definition is created.

Text you have not created yet stays in the editor when you press `Esc`; **Cancel** discards it. It is kept in the page's memory only, never in browser storage.

## Secrets

Secret values stay on the server until you reveal them. Rows, details, YAML and diffs show each key masked as `•••••• ({n} bytes)`. Reveal keys one at a time; several can stay revealed. **Hide** drops one; **Hide all** masks everything. Values are also dropped when the browser tab is hidden, the details close, you select another row or tab, or the resource version changes. Each reveal is audited by key name only. Values live only in the open details' memory, never in browser storage, the URL or history. Secrets cannot be edited in OmniKrux; use `kubectl`.

## Port-forwards

Press `f` on a Pod or Service (or use **Port-forward** in its details), then pick one of the offered TCP ports or type another. A forward listens on `127.0.0.2:{port}` on this machine with Compose (`127.0.0.1:{port}` when run from source), using a port from `30000-30019` by default (change it with `OMNIKRUX_PORT_FORWARD_PORTS=31000-31009` in your `.env`: Compose passes it to the Kubernetes app and publishes the same range). The message after starting one says to open `http://127.0.0.2:{port}` where Compose publishes the port; elsewhere, such as a Helm install, it names the address on the machine running OmniKrux. A Service forward needs a ready Pod behind it. When all ports are in use, stop one first. The line under the details toolbar has **Copy address** and **Stop**; once stopped it fades by itself after 8 seconds, unless the pointer or focus is on it.

A **Port-forwards** menu appears in the top bar while any exist. It lists each forward with its address, a copy button and **Stop**. Forwards stop when OmniKrux stops. Each start is audited. A forward carries at most 32 connections at a time.

While a forward runs, any program or web page on this computer can send requests to its port, the same as with `kubectl port-forward`. Do not forward a service that has no login.

With Compose, the Kubernetes app already publishes the range on `127.0.0.2` and makes the forwards listen on every interface inside its container (`OMNIKRUX_PORT_FORWARD_BIND=0.0.0.0`), so nothing more is needed. It uses `127.0.0.2` because Docker Desktop lets every container reach the host's `127.0.0.1`, so other containers could use an open forward there. Do not drop the address from the `ports` line in `docker-compose.yml`: that would expose the forwarded service to your network.

On macOS, `127.0.0.2` does not exist until you add it once with `sudo ifconfig lo0 alias 127.0.0.2` (it is gone after a restart), or Compose fails to start the Kubernetes app. Setting `OMNIKRUX_PORT_FORWARD_HOST=127.0.0.1` in your `.env` avoids that, and lets other containers on the machine reach open forwards. `OMNIKRUX_PORT_FORWARD_BIND` must be an IP address or OmniKrux refuses to start. In a cluster (Helm) a forward is not reachable from your machine, see [Getting started](https://omnikrux.com/docs/user/getting-started#install-with-helm).

## Workspace tabs and split view

The tabs above the Kubernetes app each keep their own kind, cluster scope, filters, sort, selected row, scroll position and back/forward history.

Each browser tab keeps its own set of tabs, in Kubernetes and in Monitoring, and gets them back after a reload. A new browser tab or window starts with a copy of the tabs of the browser tab you used last.

| Key | Action |
| --- | --- |
| `Alt T` / `Alt W` | New / close tab |
| `Alt PgUp` / `Alt PgDn` | Previous / next tab |
| `Alt ←` / `Alt →` | Back / forward in this tab |

`+` opens a new Home tab and `×` closes one. The browser's Back and Forward buttons work too. Switching to Audit or Settings and back returns to the same tab. Only the active tab (or the two tabs of a split) is live; background tabs keep no watches or open details.

To see two tabs together, open a tab's menu (right-click it, or the menu key) and choose **Split side by side**, or **Open in new split tab** to open its view in a second pane. **Close split** ends it. A split shows exactly two tabs.

Tabs and pinned kinds are saved in this browser only. If browser storage is blocked, full or unreadable, OmniKrux says so and keeps working in memory.

## Keyboard shortcuts

Press `?` for the sheet of every shortcut; it narrows to the kind you are on. In each app it lists that app's own keys: Monitoring shows its dashboard keys, Email shows `/` (search), `z` (undo an archive or move) and `Ctrl Enter` (send or confirm), and Kubernetes keys appear only in Kubernetes. Audit and Settings list only the app switches and `?`. The most useful:

| Shortcut | Action |
| --- | --- |
| `Alt 1` / `Alt 8` / `Alt 9` | Kubernetes / Audit / Settings |
| `Alt T` `Alt W` `Alt PgUp` `Alt PgDn` `Alt ←` `Alt →` | Tabs and history |
| `↑` `↓` | Select the previous / next row |
| `Enter` / `d` | Open or close the details |
| `1`–`4`, `y` | Details tabs, YAML |
| `/` | Focus the filter |
| `:` / `Ctrl K` | Jump to a kind / commands |
| `n` | New from YAML, on a resource list |
| `Ctrl Enter` | Confirm the open review |
| `Ctrl Del` | Delete what has focus: a row (reviewed first) or a dock tab |
| `?` | Show all shortcuts |

Keys typed in a field, the YAML editor or a terminal belong there. Page shortcuts pause under a modal dialog. AltGr never switches apps or tabs.
