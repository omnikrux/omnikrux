---
title: "Explore"
---
# Explore

**Explore** (in the sidebar) asks a one-off question of a project's sources without building a dashboard, and redraws as you type.

## Where to look

- **Project** and **Source** pick what to read. Explore opens on the project you came from, else the one you opened last. The source is the project's first Prometheus-compatible one, else its first Loki one. Every query goes through the project's label filter, as everywhere else in Monitoring.
- The time button sets the range (the default is the last hour) and offers the same presets and **Custom range…** as a dashboard. `t` opens it.
- **Copy link** (next to **Add to dashboard**) copies a link to the view: the query, project, source and time range. Whoever opens it, signed in and allowed to see that project, lands on the same view and the query runs. A project or source that no longer exists is said so, and nothing is written for it.
- The page's state (project, source, query, logs query and range) belongs to the workspace tab. After a reload, or Back, it is as you left it.
- Switching the source or the project never runs a query on the wrong tool. If the text is PromQL and the new source reads LogQL (or the other way round), the text is held, not run, and the page says "This query is {from}, and {source} reads {to}, so it wasn't run. Write a {to} query, or pick a {fromType} source." with **Clear the query**. Nothing is recorded and **Add to dashboard** stays off until you write a query for the source.

## The query bar

Type a PromQL query (LogQL for a Loki source) in the **Query** field. It runs 300 ms after you stop typing, and **Enter** runs it now, in PromQL and in LogQL. **Shift Enter** starts a new line, **Ctrl Enter** still runs it, and Enter does nothing while an input method is composing text. A line under it says how the last run ended, for example `✓ 4 series · 38 ms · Last 1 hour · updated 10:21:07`, and **Running…** shows beside it while a run is on.

- Explore runs one query at a time. Two queries in the field are refused on the spot ("Explore runs one query at a time. Keep one query in the field, or run them one after another."); a line that continues the one above (an operator such as `or` or `/`, or a `by (…)` clause) is still one query.
- A query the tool refuses as unreadable (a syntax error, say) keeps the last result on screen, dimmed and labelled **Last good result** with the query that made it, so a typo while typing never blanks the chart. The line says what is wrong in plain words (where it can, the position, with no jargon) and "showing the last result". In a logs query, an invalid text clears the lines: the line above them says "✗ {message}" and the **Log lines** box says only "Fix the query to run it again." With nothing typed on a Loki source, the line says "Pick a log stream on the left, or type a LogQL query." In a narrow window, where the list is behind a button, the hints read "Pick a metric under Metrics, or type a query." and "Pick a log stream under Log streams, or type a LogQL query."
- Text with an unclosed bracket or quote is refused on the spot with a message and is not sent.
- A PromQL query with a selector that names no metric (such as `{job="api"}` or `{__name__=~"a|b.*"}`) can match a very large number of series, so it never runs as you type: a note says so, and it runs only on **Enter** or **Run it**. An answer is cut at 2000 series, and the page says it was cut.
- A tool that didn't answer (**Source unreachable**) or failed in any other way (**Query error**) draws no chart, never the old one as if it were current, and offers **Try again**. A tool that broke off while answering (it most often ran out of memory on the query) shows **Query too big**: the query was likely too big for it, and it may be restarting.
- A slow answer to an older text never replaces a newer one.
- A metric query that answers with no series says `0 series` and, when the source's list of metrics was read and the project is looking at it, whether the metric exists ("No metric named {name} in {source} for this project."), and otherwise why the answer is empty (see [Why a panel is empty](https://omnikrux.com/docs/user/monitoring/dashboards#why-a-panel-is-empty)). A step longer than a query's window gets the same advice as on a dashboard.
- A recommendation never appears for a query that doesn't read or didn't run.

## The trail

**Recent queries** keeps the project's last queries that answered (twenty kept, the newest eight shown). Pick one with the mouse or Enter, or move with `←` and `→`, to bring back its query and its source, and the chips and linked logs that wrote it; a chip that belongs to another source says so, and picking it says **Switched to {source}.** **Clear** empties the trail. A query joins the trail only when it answered, with something to show, and its text stayed for two seconds; a half-typed or failed query is never kept. Ctrl Enter and **Add to dashboard** record a query that answered, even when it was empty. The trail is kept in this browser, per project.

## Browsing

The list on the left shows **Metrics in {source}** for a Prometheus-compatible source, or **Log streams in {source}** for Loki, each with its count, as they are under the project's filter. Loki's streams are read over the last 7 days; an empty list says "No log streams in the last 7 days." A list that couldn't be read says nothing about what it holds, so a source that did not answer is never described as having "no metrics" or "no log streams". Notes about what couldn't be read sit behind **About this list**. Type in **Filter** to narrow it, and `b` goes to the list. Letters typed on the list go into **Filter**. Pick a metric and Explore writes its query: a counter as a rate per second, a histogram as a percentile, a gauge as it is. Pick a log stream (`label = value`) and it writes the selector. The footer says how old the list is and has **Refresh list**. On a narrow window the list folds behind a **Metrics** or **Log streams** button.

Chips under the query shape it:

- **Split by** groups the result by one label.
- **Only** keeps one value of a label: each label has its own line, with a chip for each value. It offers up to six labels: the ones Loki also has, then common labels such as `namespace`, `pod` and `container`, shown with the most values first. A label you chose a value of always stays, so you can turn it off, and choosing never moves a row. Each label shows eight values, then **{n} more** opens the rest in place. Labels such as `id` or with more than fifty values get no chips (a stream label still has its place in the list). For logs the values come from the log streams.

Clicking a chip rewrites the query and runs it. If you edit the query by hand, the chips let go and Explore says "You edited the query by hand. A chip now starts a new query from that chip." Your text stays until you click a chip; typing the chips' own query again attaches them again. You can always write the query yourself; the list and chips are only a way to start.

## Logs on the same timeline

Under the chart, **Log lines** shows the lines of the same time range, newest first, up to 1000.

- With a metrics query, the lines come from the **Only** chips whose labels Loki also has, or from a LogQL selector you type in the **Logs query** field ("Write a LogQL selector to see matching log lines here."). The Pod, namespace and container labels are matched on whichever label names the Loki uses: OpenTelemetry's (`k8s_pod_name`) or the classic ones. Ticks along the chart mark the times of the lines, toned by level. A project with no Loki source has no lines.
- **Drag a window** across the chart, or press `Shift ←` or `Shift →` on the focused chart, and the lines narrow to exactly that window. With the keys the chart keeps the keyboard, so more `Shift ←` or `Shift →` presses widen or narrow the window. **Show all** (or Esc on the chart) goes back to the whole range.
- With a Loki source the query bar takes LogQL, and Explore shows only the lines (no chart), under a line such as `✓ 14 lines · Last 1 hour · updated 10:21:07`. A LogQL query that counts something, such as `rate({app="api"}[5m])`, is a metric query: it draws a chart and lists no lines. Lines open, wrap and copy as described under [Log lines](https://omnikrux.com/docs/user/monitoring/dashboards#log-lines). An open line lists its labels, each with **Only** and **Not** buttons that add that label and value to the query (or leave it unchanged and say why, for example when the query already has it). The header above the lines names the whole query that runs (`Logs from {query} · {source}`, on one line with an ellipsis and the full text as its tooltip). After you switch to a Prometheus source, the **Log lines** box keeps running the LogQL text it shows. The box is as tall as its lines need, up to 320 px.

## Opened from a pod

**Open in Monitoring** on a Pod in Kubernetes opens Explore with the Pod's processor use in the query bar, a **Memory of this pod** chart under the result and, when the project has a Loki source, the **Logs query** filled with its namespace and Pod. **Back to the pod** returns to it. An open log line that names a namespace and a Pod has **Open pod**, which shows that Pod in Kubernetes.

## Add to dashboard

**Add to dashboard** (or `a`) turns the query into a panel. Pick a dashboard of the project, or of a group that holds it, or **New dashboard in …** with a **Title**. Then set the **Panel title** and the **Chart** (**Time series**, **Stat**, **Bar** or **Table**; a log query becomes a **Logs** panel) and press **Add panel**. The query text is added exactly as written. The page then says `Added to "…".` with **Open dashboard**.

If the dashboard has unsaved changes in this browser, the panel is saved to it now, and saving your draft later asks you to review the differences. The Audit log records a panel added to an existing dashboard as **Saved a dashboard**, and its details say it came from Explore and name the panel it added. A new dashboard is recorded as **Added a dashboard**, like any other new dashboard, without that note.

## Reduced motion and keys

If your system asks for reduced motion, Explore's charts jump instead of morphing, and a panel added from Add panel or the suggestions appears at once instead of flying in.

Keys in Explore, as in the `?` sheet (letters work only when you aren't typing in a field):

| Key | What it does |
| --- | --- |
| `q` | Go to the query |
| `b` | Go to the metric or log stream list |
| `l` | Go to the log lines |
| `t` | Pick the time range |
| `Enter` | In the query: run it now (`Shift Enter` starts a new line) |
| `Ctrl Enter` (`⌘ Enter`) | In the query: run it now |
| `a` | Add the query to a dashboard |
| `Shift ← →` | On the chart: select a time window for the log lines |
| `Esc` | On the chart: show all log lines again |
