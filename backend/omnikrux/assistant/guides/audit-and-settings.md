---
title: "Audit and Settings"
---
# Audit and Settings

Two pages sit at the bottom of the left rail: Audit (`Alt 8`) and Settings (`Alt 9`). Both are shared by every app. Switching to them and back returns you to the same Kubernetes tab.

## Audit

The audit log records what was done, on which cluster, when and how it ended. The Who column names the signed-in person or the service token; the fields are listed in the [Audit log reference](https://omnikrux.com/docs/user/compliance/audit-log). The log is kept in the data volume next to your clusters. Finished records older than 400 days are deleted once a day and at start; Settings, **Audit log** shows how many records there are, about how much text they hold, and lets you keep them for ever or for any number of days from 90; lowering it asks you to confirm first, because older records are then deleted. To fix it from the environment instead, add `OMNIKRUX_AUDIT_KEEP_DAYS: "365"` (or `"0"` for ever) under the `hub` service's `environment` in `docker-compose.yml` (Helm: `hub.extraEnv`): it then wins over Settings, which says so. A value under 90 is raised to 90, with a notice in the bell. Records still open are never deleted.

### What is recorded

- Changes: edit, scale, restart, roll back, delete, evict, cordon, uncordon and drain.
- Shells, debug containers, node shells and port-forwards.
- Secret key reveals (by key name only, never the value).
- Clusters added or removed, and cloud accounts connected or removed.
- Audit exports and retention changes.
- Sign-ins, people, grants, service tokens and settings changes, and the changes made in every other app. See the [Audit log reference](https://omnikrux.com/docs/user/compliance/audit-log).

The diff stored with an edit hides the value of any env var whose name contains PASS, TOKEN, SECRET, KEY, CRED, PWD or AUTH, so the log never keeps it. Other values, including ConfigMap data, are kept as they were.

A change is written before it is applied. If the log cannot be written, nothing is applied (see [Changing things](https://omnikrux.com/docs/user/kubernetes#changing-things)). If OmniKrux stops while a record is still open, the record is marked "Unknown" on the next start.

### Reading the log

Filter by **Who** (a person or app that appears in the log), **From** and **To** (your own days), cluster, action, outcome and text. The filters are in the page address, so a reload keeps them, and **Clear filters** removes them all.

Records are listed newest first, with a heading for each day, in these columns: When, Who (the person's name), What happened (one sentence that holds the name of the object), Where (the cluster and namespace, or the app) and Outcome. "Done" is quiet; "Failed" is red with its message under it, and its sentence says so ("Could not remove the group ..."), as does one whose end is not known ("Tried to ..."). A sign-in by the person named in Who reads just "Signed in". Other outcomes are Ended (a shell or port-forward that was closed), Started (still in progress) and Unknown (it is not known how it ended). Below about 640 pixels each record takes two lines. When there are more records than loaded, the count reads "100 of 2,375 records".

Open a record (click it, or select it with `↑` `↓` and press `Enter` or `Space`) to see its start and finish time, the full message, what it was before and what it is now when something changed, and its details. The raw record sits behind "Show the raw record". Drag the dividers between column headings to resize a column.

### Filters

- **All activity** and **Failed only** switch the view. **Failed only** finds failed records across the whole stored history, including older pages. Switching starts at the newest matching records. The chosen view survives a reload.
- **Cluster** and **Action** pick lists.
- **Search** matches names, namespaces and messages.

The filters combine. **Load older** continues in the chosen view; when it is gone, "That is everything recorded." is shown. The list holds at most the newest 2000 records; past that it says "Showing the newest N. Narrow the filters to see older ones."

### Proof that nothing was changed

Every record carries a hash chained to the record before it, covering what the record finally says, so changing a finished record or removing one shows. The line next to the title reads "Chain intact, checked 2m ago", or "Chain broken at record N" with the date of the first record that no longer checks. The check runs at most every five minutes. Records written before this version first ran are marked "before the chain" when opened: the chain starts with a "Started the audit chain" record and does not cover them. Deleting old records by age leaves a "Deleted old audit records" checkpoint, so the chain still checks afterwards.

**Export** downloads every record started between two dates (UTC days, both included) as CSV or JSON, with no limit on the count. Each file says whether the chain is intact for that range and holds every hash and the rule to recompute them, so an auditor can check it offline. A CSV cell that starts with `=`, `+`, `-` or `@` gets a leading `'` so a spreadsheet shows it rather than runs it; the JSON holds the exact values. Each export is itself a record in the log.

## Settings

Settings has groups along the top (You, People, Connections, System, App settings) and the pages of the open group as chips below them, plus a box to find a setting. Each page has its own address, so a reload or the Back button keeps you on it. Leaving a page while a form has unsaved changes asks first. You only see the pages your roles allow.

| Group | Pages |
| --- | --- |
| You | My account (your role, password and authenticator, your sessions), Look (the theme and what this browser keeps) |
| People | People and roles, Service tokens, Sign-in and sessions (single sign-on, the directory, and how long a session lasts) |
| Connections | Clusters, Cloud accounts, Mail and calendars, Channels (where notices go) |
| System | Address and secret key (the public address and the key that protects stored credentials), Audit log, Compliance mode, Apps and versions (install, start and stop) |
| App settings | One page for each installed app you have a role on |

An address that names no page says so ("There is no settings page called ...") and stays as you typed it. A page your roles do not open says "Your roles do not open ... Ask an administrator." and shows nothing else under it. An app's own screen has a **Settings** link that opens its page. A stopped app keeps its page and says so, with no old values; start it (see Apps and versions) and its settings come back.

The **Kubernetes** page holds Pinned kinds. The **Monitoring** page holds its install settings. The **Email** page holds reply templates and signatures.

### Channels

Each channel shows when it was last tested, with the date, and the reason when it failed ("Not tested yet" before the first test). **Send test** works on every row; **Make default** and the menu sit beside it.

### Cloud accounts

Connected accounts come first, then the command line logins OmniKrux found (one line while it found none). You can connect accounts, check an account now and remove accounts. Each account shows its principal, how it signs in, when it was last checked and how many clusters were found and added. See [Connect cloud accounts](https://omnikrux.com/docs/user/cloud).

### Clusters

Lists every cluster in OmniKrux with where it came from (a kubeconfig file, an uploaded kubeconfig or a cloud account), its server and Kubernetes version. **Remove** takes a cluster out of OmniKrux (nothing changes in the cluster itself). A cluster that came from the mounted kubeconfig file comes back on the next start unless its context is gone from the file.

**Add from a kubeconfig** imports contexts from a file you choose or from pasted text. The text is kept only while that section is open, and a kubeconfig can contain tokens and keys, so import only ones you trust. Only the known cloud login tools run from it, and only for their own cloud's clusters (see [Cloud accounts](https://omnikrux.com/docs/user/cloud)); file paths in it are refused, so paste the `-data` fields instead. A kubeconfig over 4 MB is refused. Clusters imported this way are marked as uploaded.

### Look

Under **Look**, pick a theme from the tiles: **Dark**, **Light**, **Dim** (a softer dark), **High contrast** or **System**, which follows your device between Dark and Light. Below the tiles, pick an accent color (green, blue, violet or amber) for buttons and selected rows; it works with every theme. The choices are kept in this browser only and apply to every app at once. On a narrow screen the left rail moves to the bottom of the window.

### Secret key (Address and secret key)

Says where the key that encrypts stored credentials comes from: the `OMNIKRUX_SECRET_KEY` environment variable, or a key file created in the data directory on first start. Keep the key with the data volume: without it, stored credentials cannot be read. An empty or damaged `secret.key` stops the start with a plain message instead of making a new key.

### Links without sign-in (Address and secret key)

Off by default. When an Admin turns it on, people can make a private calendar address for their phone and Calendar Admins can share the task board read only (see [Calendar](https://omnikrux.com/docs/user/calendar)). Turning it off stops every such link at once without deleting it; turning it on again brings back the ones that have not ended. The change is in the audit log.

### Pinned kinds

The kind tabs above every Kubernetes table, in this order. The defaults are Pods, Deployments, StatefulSets, DaemonSets, Jobs, Services, Ingresses, Secrets, Nodes, Events and Helm releases.

- Reorder by dragging a row by its grip, or focus it and press `Alt ↑` / `Alt ↓`. The row's **⋯** menu has Move up, Move down and Remove.
- **Add a kind** searches the kinds your clusters serve; `↓` `↑` `Enter` pick one.
- **Reset to default** restores the list above.
- At 40 pinned kinds the add field is turned off and a note says why; remove one to add another.

### This browser

Tabs and pinned kinds are saved in this browser only, not shared with anyone. Other tabs of this browser pick up a change to the pinned kinds at once. If the saved pinned kinds cannot be read, OmniKrux restores the defaults and tells you; if saving fails (storage blocked or full) it says so and keeps working in memory. Clear this site's data in your browser to start fresh; that resets tabs and preferences, not clusters in the data volume.
