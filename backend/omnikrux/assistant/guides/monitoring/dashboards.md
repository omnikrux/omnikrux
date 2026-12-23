---
title: "Dashboards"
---
# Dashboards

A dashboard is a grid of panels. Each panel runs one or more queries and draws the answer as a chart, a number, a table or log lines. A dashboard belongs to one **project** or one **group**; the owner's page lists its dashboards under **Dashboards**, and the sidebar lists them under their owner. Every query a dashboard makes goes through its project's label filter, so a project's dashboards only ever show that project's data.

## Open one and read it

Open a dashboard from its owner's page, from the sidebar, or by finding it with **/** (Find). Hold Ctrl or Cmd while you open it to use a new tab.

The header shows the owner, the title, the views (**Dashboard**, **JSON** and **Versions**), the time range, the refresh controls and **Edit**. A title that uses a variable shows its chosen value.

- **Time range.** The time button shows the range in use, in words (for example `25 Nov 10:00 – 12:00`, or **Last 365 days**; the full text is its tooltip). It offers the presets from **Last 5 minutes** to **Last 7 days**, and **Custom range…**, where **From** and **To** take `now`, `now-6h`-style offsets (units `s`, `m`, `h`, `d`, `w`, `M` for months and `y` for years) or a local time such as `2026-11-25 10:00` ("Use now, now-6h, now-7d, or a local time like 2026-11-25 10:00."). **To** has to be after **From**. A second click on the button closes the menu.
- **Refresh.** The refresh button (or `r`) reads everything again. **Auto-refresh** re-reads every 10 s, 30 s, 1 min, 5 min, 15 min or 1 h, or is **Off**. It only runs while the page is visible, and each refresh moves the window to the new "now". While no source of the dashboard answers, auto-refresh pauses: the select keeps your choice, is struck through, says "Paused" beside it and "Paused while no source answers." in its tooltip, and nothing is requested until you press **Try again**, change the range or a variable, or a source answers again. A range that doesn't end at now never refreshes by itself: the select is off and says "A fixed time range doesn't change. Pick a range that ends now to refresh it."
- **Updated.** Under the header, **Updated** and a clock time says when the data was last read. It shows the oldest read among the panels, and **Updating…** while any panel is loading.

**Zoom by dragging.** Drag across a time graph to set the time range of the whole dashboard to that stretch: every panel follows, and the time shows while you drag. A short drag (under 5 pixels) stays a click. **Back** returns to the range before. The smallest range is a minute; a smaller drag is widened to it and the page says so. A dragged range is fixed, so auto-refresh stops. **Zoom out** (the button beside the time) shows twice the range around its middle, and so does a double click on a graph. With the keyboard, focus a graph and hold Shift with the arrow keys to choose a stretch. None of this works while you edit, because dragging moves tiles there. In Explore, a window chosen on the chart for the log lines has **Zoom to this**, which makes it the time range.

The time range, auto-refresh, the variables and the open view belong to the workspace tab you are in. Changing them does not change the saved dashboard; its own starting range and refresh are part of its JSON.

**Share a dashboard by link.** The address of an open dashboard is `#/monitoring/dashboard/<id>` and, when they differ from the saved dashboard, carries the time range (`from`, `to`), the refresh (`refresh`, such as `30s`, or `off`) and the variables (`var-<name>`, repeated for several values). **Copy link** in the header copies that address and says "Link copied". Opening it shows the same dashboard and state in a workspace tab (the one already showing it, if there is one), still without saving anything. A value in a link that can't be read is ignored and the saved one is used. If the dashboard has been deleted, the page says "This dashboard no longer exists."

## Variables and the Projects dropdown

A dashboard can have variables, shown as buttons under the header such as **Namespace: All**. A variable's values are read from its source (through the project's filter) for the time range in use. Open one to choose a value, or several when it allows it (**All** is there when the variable includes it). In a one-value list the arrow keys move between the values; Enter or Space picks one and closes the list, and Esc closes it without a change. With more than ten values a **Filter values** box appears. A variable can depend on the ones before it, for example a Pod list that follows the chosen namespaces. A value you chose that no longer exists shows as "(not found)" until you change it, and a panel that uses it says so. A default saved with the dashboard that no longer exists is replaced when the dashboard opens: by **All** when the variable offers it, otherwise by the first value, with a note under the bar such as "kube-system isn't a current value of $pod; showing azure-cns-4jw7h."

Two more kinds of variable need no source. A **Text box** is a free text, empty at first, that you type into; the panels update after a short pause, and an empty text box stays empty in the query, so a log filter like `|~ "(?i)$search"` then matches every line. A **Custom list** is a fixed list of values written as `a,b,c` (or `Name : value`, with `\,` for a comma in a value); it can allow several values and **All**. A variable can set its own **All value** (the text placed in the query for All) and can be hidden from the bar.

Open **Variables** while editing to add, change, reorder or remove them without the JSON (see [Edit a dashboard](#edit-a-dashboard)). If a variable's values can't be read, the list says why. **Try again** appears when the read failed, and **Link one on …'s page** when the project has no source of that type.

On a group dashboard the first button is **Projects**. It chooses which of the group's projects the dashboard shows. Every panel runs each of its queries once per chosen project, and its series are named with the project in front (for example `Shop · web`). A project that lacks the source a query needs fails on its own: the panel is marked **Partial** and says which project it is.

Variables are placed in a query with care. OmniKrux escapes a value for the quotes it lands in, so a value can't break out of the query. Where a value can't be placed safely (a variable written outside any quotes, holding anything other than a plain word), the panel shows **Query error** and asks you to put the variable in double quotes in the query. Inside double quotes any value is fine.

## What a panel says

- **Loading…** until its queries first answer. Later runs (a refresh) keep the chart until the new answer arrives, and the **Updating…** line above says data is being read. When the range or the query changed, the chart you see belongs to the old question: it is dimmed with a thin moving line until the new answer lands, and never passes as current.
- **This panel has no query yet.** when no query has text.
- **No data in this time range.** when the queries answered with nothing, unless a check proves why (see [Why a panel is empty](#why-a-panel-is-empty)). The panel stays blank for up to a second while that check runs, so the generic words don't flash and then change to a reason; a refresh of a panel that already shows its words keeps them.
- **Partial** (a mark in the panel's header; hover or focus it for the reasons) when some queries failed, were skipped, or an answer was cut short. The rest is drawn and the reasons say what is missing. A failure is never shown as "no data".
- **Source unreachable** when every query failed because the tool did not answer (it is down, refused the sign-in, timed out or answered with an error of its own). **Try again** runs the panel's queries once more. A panel held back because a variable's values came from a source that did not answer counts as unreachable too.
- **When no source answers.** If every panel that ran failed because its tool did not answer, the dashboard says it once, in a banner under the header: "No source of this dashboard answers, so its panels can't be read.", then the first panel's reason, and one **Try again** that runs every panel again. Each panel then shows only **Source unreachable** (its own reason is in its tooltip), and auto-refresh pauses until a source answers. When only one of several sources is down, the banner does not appear and each affected panel keeps its own box and **Try again**.
- **Query error** when every query was refused, for example a query the tool can't parse, a variable that can't be placed, or a source that is no longer linked. The reason is in plain words: a query the tool can't parse says what is wrong and where, and a range the tool won't read says how many days it allows. When the project's filter was added, the position is left out, because it would point into text you didn't write. A panel using a variable whose values couldn't be read, with nothing chosen, doesn't run at all: it says "$name couldn't load its values. Its menu above says why."

A panel's **ⓘ** shows its description when it has one. A failed panel draws no chart; it never shows the answer from an earlier run as if it were current.

If the dashboard itself can't be read again (for example when you come back to the window and the server doesn't answer), the page stays as it was, edits included, and says "Couldn't read this dashboard again, so it shows as last read." with the reason and **Try again**.

The panel types are **Time series** (**Lines**, **Area**, **Stacked** or **Bars**), **Stat**, **Gauge**, **Bar**, **Table** (click a column header to sort it; headers read in sentence case and each cell's tooltip holds its full text; a table can leave out its value column, see [Edit a dashboard](#edit-a-dashboard)) and **Logs** (one Loki query; see [Log lines](#log-lines)).

Charts name a series by what tells it apart (`namespace=demo, pod=api-1`) when the query gives no legend: `namespace`, `pod`, `container`, `instance`, `job`, `node` and `k8s_*` labels lead, and cgroup paths, image names and ids (`id`, `name`, `image`, `container_id`, `uid`) are said only when nothing else tells the series apart. Axes round to steady steps (bytes in powers of two, a CPU under one core in millicores such as `347 m`, counts such as restarts in whole numbers only) and show seconds on a very short range. The tooltip lists at most ten series and says "and {n} more"; a legend longer than twelve folds into "{n} series" with the list behind it. Click a name to show only that series, Ctrl+click to hide or show it. A panel never draws outside its tile: a very short tile drops its axis labels, and the smallest height a panel can have depends on its type.

### Log lines

A **Logs** panel, and Explore's log lines, show one line each. Click a line, or press Enter, to open it: the whole line, wrapped and selectable, with **Copy line** (it says **Copied**), then its labels. Esc closes it. **Wrap lines** wraps every line. Lines tagged with the Pod or container they came from show a short tag when there are two or more. A full list says "Showing the newest 1000 lines. There may be more: narrow the range or the query."

Every log line starts with its time and a small dot toned by its level; a line from another day shows the date too, for example `24 Nov 12:04:48.882`. A window narrower than about 480 px puts the time, dot and tag on the first line and the text under it, so nothing is cut. A line's level is read from the field its stream carries: `detected_level` when the Loki fills it in (streams from the OpenTelemetry Collector do), else a `level`, `severity` or `lvl` label that every sampled line has. OmniKrux never writes the level inside a stream selector, because a Loki can't match a label that is kept on each line.

## Why a panel is empty

An empty panel says why only when OmniKrux proved it, always for **this project** (the project's label filter is part of the check). Each reason is plain words:

- A metric the query names that the panel's Prometheus doesn't collect: "{source} doesn't collect {thing} for this project: {metric} has no series." where {source} is the source's name and {thing} is container usage from the kubelet (cAdvisor), Kubernetes object states (kube-state-metrics), node metrics (node-exporter) or CPU throttling. When another Prometheus of the same project does have the metric, the words add "{other} also belongs to this project and has it: pick it as the source." (the panel's **Source** is in its settings, under **Query**). That sentence appears only when the other source answered and holds the metric; one that is slow or can't be read adds nothing.
- Every metric exists, but nothing matched in this range: "The query's metrics are collected for this project, but nothing matched in this time range." It adds "Try a longer range." only when that can help: the range is shorter than 7 days, the query has no comparison (a `>` or `<` against a number can be empty on purpose), and every selector in the query has data from before the range.
- A Loki that has none of the labels the selector uses, or no stream matching it, in the last 30 days.
- A stream whose newest line is older than the range: "No lines in this time range. The newest matching line is {age} old: try a longer range."
- A stream with lines in the range that the rest of the query drops.
- A range whose step is longer than the query's window: "This range's step is {step}, longer than the query's window [{window}], so most points are skipped. Use [$__rate_interval] instead."

A check that fails, takes more than ten seconds or can't read the source's secrets says nothing new: the panel keeps **No data in this time range.** The same words appear under a query in the panel's settings (by the same rule as the panel: a window shorter than the step is said before any other reason, so the settings never say "Try a longer range." where the panel names the window), in Explore, and for the log lines. A log query in a chart panel shows a note with **Switch to a logs panel** instead (a draft edit; **Discard** undoes it). A logs panel reads one query, so when the panel has others the note names the ones the switch removes ("A logs panel reads one query: switching removes query A (Undo brings it back).").

## Edit a dashboard

Press **Edit** (or `e`). The header then says **Editing** and shows **Undo**, **Variables**, **Suggestions**, **Discard** and **Save dashboard** on the title's row, with the time range and refresh; the views (**Dashboard**, **JSON**, **Versions**) take the row under it, and Tab reaches them after **Save dashboard**. When the row is short of room the owner's name is cut first (pointing at it shows all of it); in a narrow window the controls wrap onto more rows. The title becomes a field (**Dashboard title**; **Rename…** in the **More actions** menu opens it with the text selected); an empty title is refused ("Give the dashboard a title."). The time range you pick while editing is for viewing: it isn't saved with the dashboard. Nothing else is saved until you press **Save dashboard** (or Ctrl S, which works inside fields too), which says `Saved "{title}".` A save with no changes writes nothing: it just ends editing. Editing is refused while a draft waits ("Restore the draft or discard it before editing."). In a narrow window the settings open as a sheet that never covers **Save dashboard**.

- **Add:** the dashed **Add panel** tile (or `a`) opens a search where you type what you want to see; see [Adding panels](#adding-panels).
- **Move and resize with the mouse:** drag a panel by its **⋮⋮** handle, and resize it from its corner. Other panels move out of the way, and Esc cancels a drag in progress.
- **Move and resize with the keys:** click a panel, or Tab to one. The arrow keys move between panels. Shift with an arrow moves the panel one step, and Ctrl Shift with an arrow makes it narrower, wider, shorter or taller. A message announces each change, or why nothing changed: panels sit as high as they can, so one can't move down into empty space.
- **Remove and duplicate:** a panel's **⋯** menu has **Settings**, **Duplicate** and **Remove** (Ctrl Del, Cmd Backspace on a Mac, removes it; `d` duplicates it as "{title} (copy)" under the original, without its alert). A removal says `Removed "{title}". Ctrl+Z brings it back.` with **Undo** for ten seconds.
- **Undo:** **Undo** or Ctrl Z takes back the last change, one step at a time (up to fifty). Each add, remove, pick and choice is its own step: adding or removing a query, choosing a source, a chart type or option, a threshold or a colour, adding or removing an alert, a pick in the Alert tab, and the **Hide** checkbox. Typing in one field is one step per field (a query, a legend, a title, a description, **Min**, **Max**, a threshold value, **Lines**, **Columns**, an alert's name, threshold or message), and a pick in between starts a new step. What OmniKrux clears by itself (the contact points of an alert you hide) is never a step of its own. It is a draft edit like any other: **Discard** still throws all of it away. There is no redo.
- **Variables:** **Variables** opens a dialog with a row for each variable (**Name**, **Label**, **Type**, **Source**, **Label name**, **Match**, **List**, **All value**, **Several values**, **Offer All**, **Hide from the bar**, move up and down, **Remove**), **Add variable**, **Apply** (Ctrl Enter) and **Cancel**. A variable a panel still uses can't be removed; the dialog names the panels. **Apply** is one undo step.
- **Settings:** click a panel or press Enter to open **Panel settings** beside the grid. Esc closes them; the next Esc goes to **Save dashboard**.

At the top of the settings a one-line recommendation can appear (see [Recommendations](#recommendations)). Below it are four tabs.

- **Query.** **Source** says where the queries run: on a project dashboard the project's first Prometheus-compatible or Loki source, or one specific linked source; on a group dashboard each project's own. Each query is code with a **Legend** (for example `{{pod}}`) and a **Hide** checkbox; **+ Add query** adds up to ten, and a logs panel has exactly one. A run follows 300 ms after you stop typing, or at once with Ctrl Enter. The line under the queries says what the last run returned: series, points and how long it took, or `{n} lines` (`1 line`) for a query that answered with log lines. A legend such as `{{k8s_pod_name}}` that holds the only label that varies shows the value alone. Under each Prometheus query, **Split by** lists the labels of its metric as chips, the same ones Explore shows. Click one to break the panel down by it: OmniKrux writes the `by (...)` clause into the query and sets the legend to that label's value (a click on the pressed chip takes the split off again). It works on a query made of a selector, a `rate`, or `sum`, `avg`, `min`, `max` or `count` of one, and keeps `le` for percentiles; for a query it can't rewrite safely (`without`, one aggregation inside another, matching with `on`) it says so, and you edit the PromQL as before. A series with no labels is named after its panel, or "Query A" when there are several queries, never by the query text.
- **Chart.** The **Chart type** tiles, and what the type offers: **Style** for a time series, **Show** (last, mean, max, min or sum) and **Sparkline** for a stat, **Show** for a gauge, **Direction** for a bar, **Columns** and **Show the value column** for a table (untick it for a table that is only labels, such as Node conditions), and **Lines**, **Wrap long lines** and **Order** for logs. Changing the type keeps the queries, the title and the size.
- **Options.** **Title**, **Description**, **Unit**, **Decimals**, **Min** and **Max**, **Thresholds** (each a value and **Good**, **Warning** or **Bad**) and **Legend**, as each type offers them.
- **Alert.** The panel's alert, if it has one; see [An alert on a panel](https://omnikrux.com/docs/user/monitoring/alerts#an-alert-on-a-panel).

Charts redraw as you edit. A panel whose query you change morphs to the new data, a stat counts to its new number, and an edited panel's frame is highlighted briefly. If your system asks for reduced motion, none of that animates: charts jump, numbers change at once and nothing is highlighted.

## Adding panels

**Add panel** (the dashed tile, or `a`) opens a search over what the owner's sources hold. Type plain words, such as `errors by route`, `p99 latency`, `crashes` or `api logs`, and the matching panels are listed as cards, best first, up to six. Every word you type must match; when nothing does, the search says so and Enter adds nothing (`Ctrl End` still reaches **Empty panel**). A word such as `cpu` lists the curated panels first; titles keep CPU, HTTP and the like in capitals, and a legend names its grouping labels instead of the query.

- **What it matches.** The words are matched against metric names, their help text and their labels, and against log label values. Filler words ("show me the") are ignored. Related words count as the same thing, so `errors`, `failures` and `5xx` find alike, as do `latency` and `duration`, `restarts` and `crashes`, or `logs` and `lines`. `by route` splits a panel by that label, and `p50`, `p90`, `p95` or `p99` picks a latency percentile. It is fixed rules over names, help text and labels: no AI and no paid service is involved, and your words are never sent anywhere.
- **What it writes.** A counter is shown as a rate per second, a histogram as a percentile and a gauge as it is. An error card for a request counter keeps the 5xx status codes, using the label that holds the status. Each card names its metric and kind, so you can see what it will run.
- **Previews.** The first few cards draw a small live preview of their query, run through the owner's label filter. Looking at a preview saves nothing.
- **Keys.** The keyboard stays in the field. `↑` and `↓` move the highlight by row, `←` and `→` by card (in text they move the caret until it reaches that end), **Enter** adds the highlighted card (the first one until you move), and `Ctrl End` jumps to **Empty panel**. A card already added reads **Added**. **Esc** clears the text, and a second **Esc** closes the search. With no text, it lists the suggestions for this owner.
- **Empty panel.** Always the last entry: a blank time series that you fill in yourself ("Write the query yourself.").
- **Refresh list.** The list of known metrics and log labels is read from the sources and kept for a few minutes, so a metric that appeared a minute ago may not be there yet. The picker and the suggestions rail read one list, so they never disagree. The footer says how old it is ("Known metrics from 2 min ago"). **Refresh list** reads the sources again. If reading fails, **Try again** does the same.

A card adds a panel to your draft like any other edit, so **Discard** takes it back.

## Suggestions on a new dashboard

When you start editing a dashboard that has no panels (a new one, or one you emptied), a rail beside the grid offers up to eight ready-made panels, headed "Suggested for _name_ · from what Prometheus and Loki have" (or "… from what Prometheus has" or "… from what Loki has"). A card whose data is empty now says **No data now** and **Nothing to show in this time range.**; it stays in its place. It offers only what the sources hold: a request rate, an error rate, a p95 latency, pod restarts, CPU and memory by pod, node CPU busy, targets that are down, log volume (by level when there is a level label) and error log lines. Each card shows a live preview.

- Pick a card with the mouse or Enter. It flies to its place in the grid and the card reads **Added**. The keyboard stays in the rail on the next suggestion, so a dashboard can be built with Enter alone.
- `s` (or the **Suggestions** button) shows the rail and moves to the first suggestion not yet added.
- **Hide suggestions** closes the rail for this edit. Esc on a suggestion goes back to **Add panel**.
- A panel's settings take the rail's place while they are open, so the panel you edit stays in view; closing them brings the rail back.
- When nothing in the sources fits, the rail says so and points to **Add panel**.

## Recommendations

In a panel's settings, and in Explore under the query, one recommendation at a time can appear, with a light bulb, an **Apply** button and a dismiss button (**✕**). There are three kinds:

- **A raw counter.** "… is a counter, so its raw value only goes up. Show it per second?" **Apply** wraps the query in a rate.
- **A noisy line.** When a line is jagged at its window, it suggests a wider window (at least five minutes, or four steps). **Apply** widens it.
- **Several rates.** Two to ten rates read better stacked. **Apply** changes the style to stacked area.

**Apply** is a normal edit of the draft, and **Discard** undoes it. If you changed the query since the suggestion was made, it says "That query changed. Review it and try again." and changes nothing. A dismissed recommendation does not come back for that dashboard (or, in Explore, for that project). Dismissals are kept in this browser only. On the Alert tab, a recommendation suggests a calmer threshold when the alert would have fired often.

## Drafts

While you edit, OmniKrux keeps your unsaved changes as a draft in this browser: half a second after each change, and straight away when the page is hidden or goes away. The draft is removed when you save or discard.

- Open the dashboard again (after a reload, after browser Back, or after **Keep draft and leave**) and a banner says "You have unsaved changes from …". **Restore draft** goes on editing from it, and **Discard draft** drops it after you confirm. If the dashboard was saved again meanwhile, the banner says so, and saving your draft is then reviewed first (see below).
- Closing a tab, or going elsewhere in it, with unsaved changes (JSON text that doesn't apply yet counts too) asks **Leave "…" with unsaved changes?** with **Stay**, **Discard changes** and **Keep draft and leave**. The browser's own Back button is never held back, and neither is a reload while this browser keeps drafts: both rely on the draft. When the browser can't keep drafts, a reload or closing the window with unsaved changes makes the browser ask first (see below).
- Only one edit session per dashboard runs in a browser window. Pressing **Edit** while another tab is editing it says "This dashboard is being edited in another tab." with **Go to that tab**.
- If the same dashboard is edited in two browser windows, only one draft is stored: the one changed last wins.
- If this browser blocks storage, the edit bar says "This browser isn't keeping drafts, so a reload loses unsaved changes." and the browser asks before a reload or close that would lose them. Leaving through OmniKrux then says "This browser can't keep drafts, so leaving loses these changes."

## The JSON tab and Review changes

The **JSON** tab shows the dashboard as its document, and you can type in it. Typing applies after a short pause. While the JSON is valid the bar says "✓ Valid · applied live". When it has a problem the bar says what and where, "the dashboard keeps the last valid version", and **N more problems** lists the rest.

While the JSON text doesn't apply, **Save dashboard** is refused ("The JSON has a problem. Fix it or discard it before saving."), and so are edits in the grid and in **Panel settings** ("Fix the JSON first, or discard it."), because applying them would silently throw the text away. Fix the JSON, or press **Discard**.

**Review changes** (Ctrl Enter in the editor) shows the saved version beside your changes and saves from there. If someone saved the dashboard in the meantime, the save is refused with "This dashboard was saved somewhere else since you started (version N). Review the differences before saving." **Review differences** shows both, **Save over it** saves your draft on top, and **Keep editing** goes back.

A ready-made view's JSON is **Read-only**, with **Copy to edit** beside it.

## Versions

Every save makes a new version, and nothing is overwritten. OmniKrux keeps the first version and the newest 100; older ones in between are dropped. The **Versions** tab lists them, newest first, marking the **Current** one and saying how each came about: **Created**, **Copied from …**, a save, or **Restored from version N**.

Tick two versions and press **Compare** to see what changed, or use **Compare with current** on one. **Restore…** asks first, then saves a new version with what the old one had; no version is deleted. Restoring is refused ("Save or discard your draft before restoring a version.") while the dashboard has a draft or is being edited.

## Ready-made views

A project with a Prometheus-compatible source gets ready-made views, listed under **Ready-made views** on its page and under **Ready-made** in the sidebar. A Kubernetes project gets **Cluster health**, **Node health**, **Namespace health**, **Workload health** and **Pod health**; other kinds of project get **Node health**. A project with a Loki source also gets **Logs overview** (Loki-only projects too), and Pod health's **Logs** panel reads the same labels. They are generated from what the project holds, tagged **Ready-made**, and can't be changed or deleted. Linking a source says which views it adds ("Linked {name}. It adds …").

When a project links several Prometheus sources, each view reads the one that has its metrics (the project page says "Reads {source}."), not simply the first. A source that couldn't be read is never guessed about: the view says it didn't check. The numbers are counted with care: requested CPU and memory are shares of what is scheduled, workloads are named without their ReplicaSet hash (a Pod with no owner reads `(no owner)`), nodes by name, restarts as whole numbers, and Restarts as bars. A percent bar fills against a full track of 100 %, so 9 % looks like 9 %. **Pods failing** in Namespace health counts Pods in the Failed or Unknown phase and Pods with a container stuck waiting (a crash loop or an image it can't pull). Node conditions and Pods not ready are tables without a value column.

**Logs overview** has a **Namespace** variable (offered when the Loki has a Pod label set) and five panels: **Log lines per second**, **Recent lines** (the newest 200), **Errors and warnings**, **Noisiest streams** and **Recent error lines**. **Recent lines** and Pod health's **Logs** panel leave out Loki's own query logs, which are lines that contain `query_hash=`, `query_type=`, `caller=roundtrip.go` or `get or create table`; the panel's description says so, and a line of your own that contains one of those words is left out too. **Errors and warnings** and **Recent error lines** use the level the lines carry (see [Log lines](#log-lines)): lines whose level is error, err, fatal, critical or crit, plus warn or warning for the count. A Loki whose lines carry no level falls back to lines whose text says `level=error` or `level=warn` and the like, so the panels still work. It reads the labels the Loki has: the OpenTelemetry Collector's (`k8s_namespace_name`, `k8s_pod_name`) when both exist, else the classic ones (`namespace`, `pod`), else the first label the streams carry. When the labels can't be read, the view's notes say so and its panels may stay empty; with no streams at all it says "This Loki holds no log streams for this project from the last 7 days, so this view stays empty until logs arrive."

Each says what its Prometheus lacks and what that leaves empty: kube-state-metrics, container usage from the kubelet (cAdvisor) or node-exporter. If OmniKrux can't read the metric names to tell, it says why and doesn't guess. Node health needs node-exporter; where it isn't running the view still opens, with a note.

**Copy to edit** (on the project's page, in the view's header, or on its **JSON** tab) copies the view into the project, with the variable values you had chosen, and opens the copy in edit mode at the top of the page (`Copied "…". Changes go to your copy.`). The copy is a normal dashboard with the view's title, without "(copy)". If the project already has a dashboard with that title, a number is added, for example "Pod health (2)". A long title is cut so that " (copy)" still fits.

**Which Prometheus a copy reads.** When the project links more than one Prometheus, a copy of a view, a dashboard copied into the project and an imported dashboard read the one that holds what their queries need, proved by a read of its metrics: kube-state-metrics (`kube_`), cAdvisor (`container_`) or node-exporter (`node_`). Nothing is guessed: with no source proved to hold everything, a panel keeps the project's first source of that type. A copy made in a project with one Prometheus follows that source.

**Update to the newer version.** A saved copy of a ready-made view remembers which view it came from. When that view later gets newer queries, the copy shows a note under its header: "This is a copy of the ready-made view {title}, which has changed since. Nothing here changes until you update." with **Update to the newer version** and **Not now** (this browser remembers it for that version of the view). The update is a normal edit of your draft: it opens edit mode, replaces the view's panels with the current ones, adds new panels and the variables they need, and says "Updated to the newer version of {title}. Check the panels, then save, or undo." Undo takes it back, **Discard** drops it, and nothing is saved until you save. The copy keeps its title, its own variables and its owner; a variable it still has from the view, unchanged, is replaced by the view's current one (an old Node health copy's **Node** variable `instance` becomes `node`, so there is one **Node** picker), unless a panel you added still reads it. Panels you added stay as they are, a panel you removed stays removed, and a source you picked on a panel is kept. With unsaved changes the note says "Save or discard your changes first: the update starts from the saved dashboard." The note does not show while no source of the dashboard answers or when OmniKrux couldn't check the view.

Two limits. An older copy (made before this feature) gets the note only when OmniKrux can match it to its view by its panels, so a copy whose every query you rewrote or that you moved to another owner kind gets no note. And an older copy made before a panel that depends on the cluster's kind or on Loki applied to it (Node conditions, Pod health's **Logs**) is not offered that panel by the update: copy the view again to get it.

## Create, copy and delete

- **New dashboard** is in the sidebar (also `N`, from anywhere in Monitoring) and on every project and group page. The **+** beside a project or group in the sidebar starts one for that owner. The dialog asks for a **Title** and **Goes to**, a project or a group, and **Create dashboard** opens the new, empty dashboard in edit mode with the keyboard on **Add panel**. A group dashboard runs each panel once per project in the group. The sidebar footer says where a new dashboard goes, and the button stays off until a project exists.
- **Copy dashboard…** is in the **More actions** menu (**⋯**). It makes a new dashboard with the same panels for any project or group. The dialog suggests "… (copy)" as the title; whatever title you give must be unused by that owner. Sources the new owner doesn't have are set to its own first source of that type.
- **Delete dashboard…** is in the same menu, and shows a review first: how many saved versions go with it, and your unsaved draft in this browser if there is one. If the dashboard was saved since you opened the review, it asks you to review again. If it was already deleted elsewhere, the delete simply goes through.
- When the tab you create or copy from holds unsaved edits, the new dashboard opens in a new tab, so those edits aren't left with a question.
- Deleting a project or a group deletes its dashboards and their versions with it; the review lists them first.

## Keyboard

These are the keys listed under **Monitoring** and **Dashboards** in the **?** sheet. Letters work only when you aren't typing in a field.

| Key | What it does |
| --- | --- |
| `/`, `Ctrl K` (`⌘ K`) | Find a project, group, source or page |
| `↑ ↓`, `← →`, `Enter` | In the sidebar: move, close or open a group, open the item |
| `N` | New dashboard |
| `e` | Edit the dashboard |
| `1`, `2`, `3` | Dashboard, JSON or Versions |
| `t` | Pick the time range |
| `r` | Refresh now |
| `Ctrl S` (`⌘ S`) | While editing, in fields too: save the dashboard |
| `Ctrl Z` (`⌘ Z`) | While editing: undo the last change |
| `← → ↑ ↓` | While editing: move between panels |
| `Shift` + arrows | While editing: move the panel one step |
| `Ctrl Shift` + arrows (`⌘ Shift`) | While editing: make the panel narrower, wider, shorter or taller |
| `Enter` | While editing: open the panel's settings |
| `a` | While editing: add a panel (type what you want to see) |
| `d` | While editing: duplicate the panel |
| `Ctrl Del` (`⌘ ⌫`) | While editing: remove the panel from the draft |
| `Esc` | Close the panel's settings, then go to **Save dashboard** |
| `↑ ↓ ← →`, `Enter` | In Add panel: move between results by row or card and add one (`Ctrl End`: Empty panel; Esc clears, then closes) |
| `s` | While editing: show the suggestions and go to them |
| `Ctrl Enter` (`⌘ Enter`) | In a query: run it now. In the JSON: review the changes |
| `← →` | On a chart: move the crosshair; Esc hides it |
| `Enter` | On a table column: sort by it. On a log line: open it |
