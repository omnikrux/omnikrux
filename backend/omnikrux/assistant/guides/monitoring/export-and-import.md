---
title: "Export and import"
---
# Export and import

Dashboards, projects and groups can leave OmniKrux as a JSON file and come back, and dashboards can be copied from a Grafana. Importing only adds dashboards: nothing existing is changed, and nothing is saved before you have seen what converts.

## Export

- **Export as JSON** in a dashboard's **More actions** menu (**⋯**) saves that dashboard.
- **Export project** on a project's page saves its dashboards together with the project's sources and each source's label filter. An Alertmanager the project links is in the file too; no panel reads it, so an import only lists it under **What the exported project used**.
- **Export group** on a group's page saves the group's dashboards and the names of its projects.

The browser saves the file, named after what you exported (for example `node-overview.omnikrux.json`), and a line says what went in. A file holds the dashboards, their panel alerts (contact points by name only) and, for a project, the sources by type, name, address and kind of sign-in. **Passwords, tokens, API keys, certificates and header values are never in a file**, and neither are a source's user name or a source or cluster id. A source that needs a secret asks for it when you add it after an import.

## Import

Open **Import dashboards** with the **Import** button in the sidebar (or press `I`), with **Import dashboards…** on a project's or group's page, or with **Import a dashboard into …** in a dashboard's **More actions** menu. Ctrl+click opens it in a new tab. The page asks what to **Import from**:

- **A file**: an OmniKrux export or a Grafana dashboard as `.json`. (A Grafana connection whose address moves to another host asks for its token or password again.) Use **Choose a file** or drop the file on the page. Files over 10 MB are refused. Once a file is chosen, Ctrl+Enter checks it.
- **Pasted JSON**: a Grafana dashboard's JSON model or an OmniKrux export. Ctrl+Enter checks it.
- **A Grafana**: pick a saved connection (or **Connect a Grafana…**) and tick up to 100 dashboards.

**Check what converts** reads the input and opens the **Review**. Nothing has been saved yet. The review shows:

- **Goes to**: the project or group the dashboards are added to. An export is suggested the project or group with the name it was exported from, when there is one; a group export also offers **A new group…** with the projects it named. Without a project, the page says to set one up first.
- **Data sources**: a table with **In the file** and **Uses here**. Each data source the dashboards read is matched to one of the target project's own sources of the same type, and you can change the match. The page says "Each Grafana data source goes to the project source with the same address or service; otherwise to the first source of its type. The table says which." A data source whose address is a cluster service (`{namespace}/{service}`) is matched to the project's in-cluster source of that service, and the table says "Same service in the same cluster." **Leave its panels out** drops the panels that read it. Changing a match checks the review again, so the panel counts, the summary and **Skipped** list what the import will now do (a panel left out is listed there). OmniKrux never creates a source from a file, so no address or sign-in is ever invented. In a group dashboard each project uses its own source.
- Each dashboard, with a tick (**Import** and its title), an editable **Title** (unused by that owner), and **Skipped (n)**, which lists what won't be copied and why. A dashboard that can't be imported says why and can't be ticked; one where no panel can be imported says so and starts unticked. A data source whose uid is not on the connection is matched by its name, as Grafana does. A panel repeated by a variable becomes one panel that shows every value, told apart in the legend. After an import, the dashboard lists what was dropped (**n items were dropped on import**), with the reasons, under its **Imported from** line.

A summary line counts the dashboards chosen and the things not copied. **Import 1 dashboard** (or **Import n dashboards**; also Ctrl+Enter) saves all of them, or none if something fails. If something changed since the check, the review is checked again and says so, and you press Import once more. A single dashboard opens right away; several are listed under **Imported** with **Open** buttons and **Import more**. Imported alerts open their usual review (see [An alert on a panel](https://omnikrux.com/docs/user/monitoring/alerts#an-alert-on-a-panel)); an imported alert notifies no one until you pick contact points.

## Grafana connections

Connect a Grafana from the import page (**Connect a Grafana…**) or on the **Sources** page, under **Grafana connections**, where each connection can be tested (**Test** says the Grafana's version and how many dashboards it lists), edited or removed. A connection is one of:

- **By its address**, such as `http://grafana.example:3000`, with a **Sign-in** of **None**, **Service account token** or **User name and password**. Secrets are write-only: once saved, the form says "Saved. Leave empty to keep it."
- **Inside a cluster**: a Grafana found in a connected cluster (cluster, namespace, service and port; the form starts at `monitoring`, `grafana` and `80`), reached through the cluster's own API. **Test** with an empty field says "Enter the {field}." and moves to it. This way is read **without a sign-in**, so that Grafana must allow anonymous viewing; use its address if it needs a token.

OmniKrux only reads from a Grafana. After a good test, a note says when another connection already reaches the same Grafana. The import picker names a connection as `{name} · {namespace}/{service}:{port}`. Removing a connection leaves the dashboards imported through it. When another connection reaches the same Grafana, the dashboards are handed to it, so **Update from source** keeps working (the removal says so, and the audit names that connection only when dashboards were imported through the removed one); otherwise you pick their file to update them later. If that other connection changes or goes while the removal runs, nothing is removed and the dialog asks you to try again.

## What converts from Grafana

A Grafana dashboard becomes an OmniKrux dashboard on a 24-column grid. Whatever doesn't convert is listed under **Skipped** in the review rather than dropped silently.

| Grafana panel | In OmniKrux |
| --- | --- |
| Time series, Graph | Time series |
| Stat, Singlestat | Stat |
| Gauge | Gauge |
| Bar gauge, Bar chart | Bar |
| Table | Table |
| Logs | Logs |
| Text and any other type | Skipped; row headers only organise panels |

- **Layout**: panel positions are kept. Overlapping panels are moved down and then up into free space, an old dashboard made of rows gets a grid from them, and the gaps left by skipped panels are closed. A dashboard holds at most 100 panels: the panels after the 100th are listed as skipped.
- **Units**: none, short, percent, percentunit, seconds, milliseconds, bytes, bytes per second and requests per second are kept; the duration and decimal or binary byte units map to the nearest one; bits and packets per second, operations per second, I/O operations per second, operations per minute and reads per second have their own units; the other rate-like units (rps, wps, cps) show as plain numbers; any other unit is dropped and listed.
- **Thresholds and colours** become OmniKrux's good, warning and bad tones.
- **Variables**: query variables built on `label_values(...)` become label-values variables; a variable whose current value is **All** starts at All when it offers it. Custom and text box variables are kept, with their All value and whether they were hidden. Other kinds (interval, ad hoc and the like) are skipped, and a variable's regex is dropped; each is listed.
- **Queries** keep their text and legend; what OmniKrux can't run is listed.
- **Alerts**: an old per-panel alert, or a Grafana-managed alert rule linked to a panel, becomes one OmniKrux alert on that panel when it checks a value **above** or **below** a threshold with last, mean, max, min or sum, with its wait time. Notification channels, the no-data and error states (said as "When there's no data: it keeps its last state" and the like), and rules that combine queries or check anything else are listed as skipped. Grafana's rules are read only when the connection's sign-in can read them; otherwise the review says that no alert was copied.

## Update from source

A dashboard that was imported says where it came from under its title ("Imported from … on 3 Mar 2026"). **Update from source…** in its **More actions** menu re-reads that source:

- For a dashboard imported through a saved Grafana connection, OmniKrux reads the Grafana again. For one imported from a file or pasted JSON, it asks you to **Pick the file again** or paste its JSON, then press **Check**.
- When the source hasn't changed since the import, the dialog's title line reads `From {connection} · version {v}`, says "The source hasn't changed since this dashboard was imported (version {v}). Your changes here stay." and offers only **Close**.
- Pasted JSON that isn't valid says where: "This isn't valid JSON: line {l}, column {c}: {plain}." The dialog shows the dashboard **Now (version n)** beside **From the source**, with any **New data sources** and **Skipped (n)**. When nothing differs it says **Nothing changed: the source matches this dashboard.**
- When the dashboard was changed in OmniKrux after it was imported, the dialog warns that updating replaces those changes. It names the panels you edited. An alert you added to a panel stays, even when the source has none for that panel. They stay in **Versions**, where the update appears as a new version.
- **Replace with the source** saves the source as the next version. The dashboard keeps its title, and each alert keeps its contact points, where it runs and how often it is checked; the rest of an alert comes from the source. When Grafana's alert rules weren't read this time (an update from the file of a dashboard that came from a Grafana, or a Grafana that didn't send its rules), each panel keeps its alert as it is, and **Skipped** says so.
- An update is refused while a draft of the dashboard is open: save or discard the draft first.

## Audit

Audit shows **Imported a dashboard**, **Updated a dashboard from its source**, **Exported from Monitoring**, **Connected a Grafana**, **Changed a Grafana connection** and **Removed a Grafana connection**. Entries say what and where (a title, counts, the kind of sign-in), never a document, a query, a file's content or a secret.
