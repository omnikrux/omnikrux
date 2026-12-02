# Monitoring: developer guide

Monitoring reads metrics and logs from tools you already run (a Prometheus-compatible service, Loki) and shows them per project. It has sources, projects, groups, label filters, discovery in known clusters, the query proxy, dashboards, the catalog that the building tools and Explore read, the faster ways to build a panel, Explore, alerts (rules, the alert engine, contact points, silences and rules that run in Prometheus or Loki), installing the tools (Helm into a cluster, or generated files for Docker hosts and servers), and import and export of dashboards (the export file, and importing from files and from Grafana). For what the app does for its users, see the [user guide](../user/monitoring.md).

## Code layout

Backend, under `backend/omnikrux/monitoring/`:

| Path | What it holds |
| --- | --- |
| `router.py` | `/api/monitoring`: the one router, behind a same-origin check. Each feature router's routes are adopted into it. |
| `services.py` | `build_services`: the stores, transports, connectors, health cache and discovery, built once in the app's lifespan as `app.state.monitoring`. |
| `models.py` | The SQLAlchemy tables (below). |
| `sources/` | Sources: `types.py` (the config shapes), `store.py` (storage, with secrets encrypted by the app's secret box), `rules.py` (input checks shared by the routes), `api.py` (`/sources`, `/discovery/{cluster}`, `/suggest-filter`), `transport.py` (how a source is reached), `connector.py` (the connector shape), `prometheus.py` and `loki.py` (the connectors), `discovery.py`, `health.py`. |
| `projects/` | Projects, links and groups: `store.py`, `types.py`, `api.py` (`/projects`, `/groups`, `/tree`, `/setup`). |
| `query/` | `api.py` (`POST /query`, `POST /query/batch`, `GET /label-values`, `POST /query/why-empty`), `run.py` (the pipeline behind them), `why_empty.py` (the empty-answer checks), `promql_text.py` (reads a PromQL text outside its strings, selectors and comments), `words.py` (a tool's parse errors in plain words), `filters.py` (label filters and their injection), `series.py` (the one result format), `suggest.py` (filter suggestions for Kubernetes projects). |
| `dashboards/` | `schema.py` (the dashboard document and its checks), `store.py` (dashboards and their versions), `api.py` (the routes), `ready_made.py` (the generated views), `loki_labels.py` (which labels and which level field a Loki's streams carry), `prometheus_pick.py` (which Prometheus a view reads), `source_fill.py` (which Prometheus a copy or import reads), `ready_update.py` and `ready_history.py` (a copy's offer of the newer view). See [Dashboards](#dashboards). |
| `explore/` | `catalog.py` (the catalog cache and `project_catalog`) and `api.py` (`GET /projects/{id}/catalog`). See [The catalog](#the-catalog). |
| `alerts/` | Rules, the alert engine, contact points, silences and the tool handlers. See [Alerts](#alerts). |
| `install/` | Installing the tools: the pins, the Helm runner, the install, uninstall and contact-point reviews and jobs, the status, and the generators. See [Installing the tools](#installing-the-tools). |
| `transfer/` | Export and import: the export file, the Grafana converter and client, Grafana connections, origins and Update from source. See [Import and export](#import-and-export). |
| `audit.py` | Writes Monitoring's entries to the shared audit log. |

Frontend, under `frontend/src/monitoring/`: `MonitoringApp.tsx` (the app and its pages), `shell/` (tab state), `sidebar/`, `home/`, `sources/`, `setup/`, `projects/`, `groups/`, `search/`, `api/` (client, hooks, types, query helper), `dashboards/` and `charts/` (see [Dashboards](#dashboards)), `catalog/` (the catalog's client and merge, see [The catalog](#the-catalog)), `build/` (the finder, suggestions, recommendations and Add panel's search and rail, see [Building faster](#building-faster-the-finder-and-the-suggestions)), `explore/` (see [Explore](#explore)), `alerts/` (see [Alerts](#alerts)), `install/` (see [Installing the tools](#installing-the-tools)) and `test/` (a fake API for tests).

### Tables and migrations

Migration `0006` adds an `app` column to the audit log, so each entry records which app made it. Migration `0007` creates the Monitoring tables, `0008` the dashboard tables (see [Dashboards](#dashboards)), `0009` the alert tables (see [Alerts](#alerts)), `0010` the install records (see [Installing the tools](#installing-the-tools)) `0011` the Grafana connections and the origins of imported dashboards (see [Import and export](#import-and-export)) and `0012` the ready-made origins of copies (see [Ready-made views](#ready-made-views)). `0007` holds:

- `monitoring_sources`: one row per source. Secrets are stored encrypted; the API never returns them, only whether one is set.
- `monitoring_projects`: one row per project (kind, optional cluster).
- `monitoring_project_sources`: the links, each with its label filter, the filter's origin (`user`, `auto` or `none`) and whether the project created the source.
- `monitoring_groups` and `monitoring_group_members`.

A change to these tables is a new migration under `backend/omnikrux/migrations/versions/`, never an edit of an old one.

## Connectors

A connector knows one tool's API and nothing about reaching it. `sources/connector.py` defines the `Connector` protocol:

- `type`, `label` and `language` (`promql` or `logql`);
- `test` (never raises for an unreachable tool; it reports it), `query`, `describe_fields`, `catalog`, `label_values` and `alerting`.

Every call besides `test` raises `SourceUnreachable` when the tool can't be reached and `QueryRejected` when the tool refuses a request. Both carry plain-words messages. The `SourceTransport` a connector is handed does the reaching: the address, authentication, headers, CA and the path through a cluster's API when a source is reached inside a cluster.

To add a connector:

1. Implement `Connector` in `backend/omnikrux/monitoring/sources/<name>.py`, and add its type to `SourceType` in `sources/types.py`.
2. Register it in `default_connectors()` in `sources/connector.py`.
3. Add its fake to `backend/tests/monitoring/fakes.py` (see `FakePrometheus` and `FakeLoki`), and its tests next to `test_prometheus.py` and `test_loki.py`.
4. Add its frontend label: the type in `frontend/src/monitoring/api/types.ts` and its name in `sources/sourceLabels.ts`, then the places that list types (`sources/SourceForm.tsx`, `setup/`).
5. If the new tool has a query language, teach `query/filters.py` to inject a filter into it and map the language to that injector in `_INJECTORS` in `query/api.py`. Until then, a query from a project in that language is refused with `bad_request`, never sent as written.

### The shell around Monitoring

Three small additions outside `monitoring/` serve Monitoring only, and each leaves the Kubernetes app unchanged: `features/dock/Dock.tsx` takes an optional `emptyHint` (default: the Kubernetes words), `Shell.tsx` passes **Press ? to see all keys.** as a literal when Monitoring is shown, and `features/chrome/shortcuts.ts` lists Monitoring's keys (`dashboardUndo`, `panelDuplicate`, Ctrl K on `monitoringFind`) and leaves out the table-only rows from Monitoring's `?` sheet. Ctrl K in Monitoring is sent to `MonitoringApp` as the `omnikrux:monitoring-find` event. `features/settings/RemoveClusterDialog.tsx` shows one line from `monitoring/settings/ClusterUses.tsx` (`GET /api/monitoring/clusters/{id}/uses`, adopted into the Monitoring router): the projects and sources that use the cluster, nothing while it loads, fails or finds none. `features/audit/labels.ts` reads Monitoring's kinds and a `details.change` sentence. `MonitoringApp` folds its sidebar behind **Projects and pages** below 760 px, and its tabs keep a scrolling `tablist` with **+** outside it. Form marks (`alerts/rules/formSessions.ts`) with `closeOnly` hold only closing a tab.

## The query proxy and filter injection

Every Monitoring query goes through `POST /api/monitoring/query`; the browser never talks to a tool. The body names a `source_id`, optionally a `project_id`, and the query (instant or range, times in seconds).

- With a `project_id`, the source must be linked to that project (otherwise `404 not_linked`). The link's label filter is added to every selector of the query: `inject_promql` for PromQL, `inject_logql` for LogQL. A query the scanner can't read, or a selector it can't filter, is refused with `bad_query`. The raw query is never sent unfiltered as a fallback. Where the scanner is unsure whether a word is a metric name, it filters it, so a wrong guess makes the tool refuse the query and never answers it with another project's data.
- `POST /sources/{id}/filter-check` (`sources/api.py`) answers whether anything in the source matches a filter (`matches` true, false, or null with the words when the source couldn't say), using one small label read. Nothing is stored.
- Without a `project_id` the query runs as written. Only the Sources page does this, and no project's data is involved.
- Every error answers `detail = {"code", "message"}` with a code from `QueryErrorCode` (`not_found`, `not_linked`, `bad_request`, `bad_query`, `unreachable`, `timeout`, `unauthorized`, `too_large`, `tool_error`) and plain words, never a stack trace or a response body.
- The answer is one format for every tool (`query/series.py`): `series` with `points` for metrics, `streams` with `entries` for logs. It also returns the filter that was applied and the query that was sent.

Frontend code must send `project_id` on every query made from a project or group view. That is the isolation rule.

## Dashboards

A dashboard belongs to one project or one group and is stored as one JSON document, plus every version it has had. The browser runs the panels' queries through the query proxy; the server never runs a panel by itself.

### The dashboard document, schemaVersion 1

This is the format OmniKrux stores and shows on the JSON tab. It is checked in two places that follow each other field for field: `backend/omnikrux/monitoring/dashboards/schema.py` (`validate_dashboard`, the authority, run on every create, save, copy and restore) and `frontend/src/monitoring/dashboards/schema.ts` (`validateDashboard`, used by the JSON tab and drafts). Both are hand-written walkers over plain JSON values, so the problem text and its order are exact.

A document is normalised as well as checked: omitted fields get the defaults below, text is trimmed where noted, and thresholds are sorted by value. What is stored and returned is the normalised document. Unknown fields are refused (`Unknown field "x".`), reported after the object's known fields, in code-point order. A problem is a `path` (`panels[2].layout.x`; empty for the document) and a `message`. At most 50 problems are reported, and a document over 1 MB is refused whole with "The dashboard is larger than 1 MB."

Document:

| Field | Type | Default | Rule |
| --- | --- | --- | --- |
| `schemaVersion` | number | required | Must be `1`: "This OmniKrux reads dashboards with schemaVersion 1." |
| `title` | text | required | 1 to 120 characters, no line breaks, trimmed: "Use 1 to 120 characters, without line breaks." Unique among the owner's dashboards. |
| `description` | text | `""` | At most 2000 characters. |
| `time` | `{from, to}` | `{"from": "now-6h", "to": "now"}` | Each is `now`, `now-<number><s\|m\|h\|d\|w>` or a UTC time like `2026-11-19T10:00:00Z`; the start has to be before the end. |
| `refresh` | text or null | `null` | `null`, `10s`, `30s`, `1m`, `5m`, `15m` or `1h`. |
| `variables` | list | `[]` | At most 20. |
| `panels` | list | `[]` | At most 100. |

Variable (only `type` `labelValues` exists):

| Field | Type | Default | Rule |
| --- | --- | --- | --- |
| `name` | text | required | Letters, digits and `_`, starting with a letter or `_`, at most 40 characters, not starting with `__` (those are the built-ins `__interval`, `__rate_interval` and `__range`). Unique in the document. |
| `label` | text | the name | 1 to 120 characters, no line breaks. |
| `type` | text | required | `labelValues`. |
| `source` | source | required | See below. |
| `labelName` | text | required | A label name: letters, digits and `_`, not starting with a digit. |
| `match` | text | `""` | A selector that narrows the values; at most 1000 characters. It may use variables defined before this one ("Uses $x, which comes after this variable. Move x before it."). |
| `multi` | boolean | `false` | May several values be chosen. |
| `includeAll` | boolean | `false` | Offer **All**. |
| `default` | list of text, or `"all"` | `[]` | At most 100 values; more than one needs `multi`; `"all"` needs `includeAll`. |

Source, used by variables and queries: `{"type": "prometheus" | "loki", "id": text | null}`. `id` null means the project's first source of that type, which is what makes a document portable between projects. In a group dashboard `id` must be null ("In a group dashboard each project uses its own source, so "id" must be null."); each member project uses its own.

Panel:

| Field | Type | Default | Rule |
| --- | --- | --- | --- |
| `id` | text | required | 1 to 40 lower-case letters, digits or dashes, starting with a letter or digit; unique in the document. |
| `type` | text | required | `timeseries`, `stat`, `gauge`, `bar`, `table` or `logs`. |
| `title` | text | required | At most 120 characters, no line breaks (may be empty). |
| `description` | text | `""` | At most 2000 characters. |
| `layout` | `{x, y, w, h}` | required | Whole numbers in grid cells: `x` 0 to 22, `y` 0 to 999, `w` 2 to 24, `h` 2 to 40; `x + w` at most 24 (the grid is 24 columns); panels may not overlap ("Panel "a" overlaps panel "b". Move one of them."). |
| `queries` | list | required | 1 to 10; a logs panel has exactly one, and it is a Loki query. |
| `options` | object | the type's defaults | See below. |
| `alert` | object or null | `null` | A panel's alert, only on a `timeseries`, `stat`, `gauge` or `bar` panel. See [The alert object of the dashboard document](#the-alert-object-of-the-dashboard-document). |

Query: `ref` (a capital letter A to Z, different in each query; required), `source` (required), `expr` (1 to 10000 characters; required; its `$name` and `${name}` must be variables of the document or built-ins), `legend` (`""`, at most 200 characters; `{{label}}` is replaced by the series' label), `hidden` (`false`).

Options by type (a `thresholds` entry is `{value: number, color: "ok" | "warn" | "bad"}`, at most 10; `unit` is one of `none`, `short`, `percent`, `percentunit`, `s`, `ms`, `bytes`, `Bps`, `reqps`, `cores`; `decimals` is null or 0 to 6):

| Type | Options and defaults | Default size (w by h) |
| --- | --- | --- |
| `timeseries` | `unit` none, `decimals` null, `thresholds` [], `min` null, `max` null, `legend` `bottom` (or `hidden`), `style` `lines` (`area`, `stacked`) | 12 by 8 |
| `stat` | `unit`, `decimals`, `thresholds`, `calc` `last` (`mean`, `max`, `min`, `sum`), `sparkline` true | 6 by 4 |
| `gauge` | `unit`, `decimals`, `thresholds`, `min` 0, `max` null, `calc` `last` | 6 by 6 |
| `bar` | `unit`, `decimals`, `thresholds`, `min` null, `legend` `bottom`, `orientation` `horizontal` (or `vertical`) | 12 by 8 |
| `table` | `unit`, `decimals`, `thresholds`, `columns` [] (empty: every label), `sort` null or `{column, descending}`, `valueColumn` true (false: labels only; a boolean, validated like the others, and `schemaVersion` stays 1) | 12 by 8 |
| `logs` | `limit` 100 (1 to 1000), `wrap` true, `order` `newest` (or `oldest`) | 24 by 10 |

The same rules are written as cases in `backend/tests/monitoring/dashboard_schema_cases.json`: each has a name, the owner kind, the `input`, the `normalized` document it must produce, and the exact `problems` (path and message, in order). `test_dashboard_schema.py` runs every case against the Python walker and `schema.test.ts` runs the same file against the TypeScript one, so the two can't drift. A change to a rule starts with a case.

**Compatibility.** Stored documents are read back by later versions, and later features (importing dashboards) read them too. A panel's `alert` was reserved in version 1 as `null`, so adding it didn't change the version. A change that isn't backward compatible needs `schemaVersion` 2 and a migration; never redefine version 1 in place.

### Routes and tables

Routes are under `/api/monitoring`, in `dashboards/api.py` and adopted into the router like the others:

| Route | What it does |
| --- | --- |
| `GET /dashboards` | The saved dashboards (`owner_kind` and `owner_id` narrow it): id, owner, title, version, panel count, update time. |
| `POST /dashboards` | Creates one for an owner from a document. |
| `POST /dashboards/copy` | Copies a dashboard, or a ready-made view, for any owner, with the sources the owner can't use set to null. A `title` given is used as it is. Without one, a saved dashboard's copy is titled "… (copy)" and a ready-made view's keeps the view's title, either made unique for the owner if taken ("Pod health (2)"). |
| `GET /dashboards/{id}` | One dashboard with its document and `ready_copy_of` (the title of the view a copy offers an update for, else null; the same field on create, copy, save and restore).  A ready-made id (`ready:<project id>:<key>`) is generated here and never stored. |
| `PUT /dashboards/{id}` | Saves a document as the next version, given `base_version`. `ready_digest` and `ready_panels` (both optional) record that the save took the offered update: a pair that is the view's digest now and a valid map is written in the save's transaction; anything else is ignored and never fails the save. |
| `DELETE /dashboards/{id}?version=n` | Deletes it and every version of it. |
| `GET /dashboards/{id}/versions`, `GET .../versions/{v}` | The version list (newest first) and one version's document. |
| `POST /dashboards/{id}/versions/{v}/restore` | Saves version `v`'s document as the next version, given `base_version`. |
| `GET /dashboards/{id}/ready-update` | The newer version of the ready-made view a saved copy came from, as `{key, title, digest, document, panels}`, or `null`. Read only, no audit; 404 `not_found` like the other routes (a `ready:` id too). |
| `GET /projects/{id}/ready-made` | The project's ready-made views, with what its Prometheus lacks. |
| `POST /query/batch`, `GET /label-values` | The query routes dashboards use (below). |

A save, restore or delete names the version it started from. If another save landed since, nothing changes and the answer is 409 `version_conflict` with `current_version`. Every refusal answers `detail = {"code", "message"}` (`invalid_dashboard` also carries `problems`; the codes are in `DashboardErrorCode`). Bodies are read by the route itself, so a body of the wrong shape is refused in the same words and never with FastAPI's list of errors. Ready-made views answer `read_only` to a save, restore or delete.

Every change is audited before it is made and finished after (`begin_change`, `finish_change`): no audit, no change. The details hold the owner, versions and panel counts, never the document. The actions are `dashboard_add`, `dashboard_save`, `dashboard_restore` and `dashboard_remove`.

Migration `0008` creates two tables:

- `monitoring_dashboards`: one row per dashboard: owner kind and id, title (unique per owner), the normalised document as JSON, the current version and the times.
- `monitoring_dashboard_versions`: one row per version, the current one included: document, title, panel count, origin (`created`, `copied`, `saved` or `restored`), `restored_from` and `copied_from`.

Deleting a project or a group deletes its dashboards and their versions in the same transaction. The delete review lists them (`dashboards` in the review), and a delete whose review went stale is refused, like a project's delete review.

### How a panel run is built

`frontend/src/monitoring/dashboards/runPanel.ts` turns a panel into requests; the server runs them.

1. **Variables and built-ins.** `interpolate.ts` substitutes `$name` and `${name}` in each shown, non-empty query in one left-to-right pass over the original text, tracking the quote it is in. A value is escaped for that quote (double, single or backtick), and a multi-value variable or **All** becomes a regex (`.+` for all). A value that can't be placed safely, which is anything outside quotes that isn't a plain word, raises `VariableError` ("Put $x inside double quotes in the query."), and that query is skipped with the reason, never sent unsubstituted. Comments (`#`) are copied untouched. A carriage return outside quotes that isn't part of a Windows line break places no variable either (PromQL ends a comment there, this scan only at a line feed, so the two could disagree on the quotes): it raises `VariableError` with its own words, and the query text is never changed. The built-ins are `$__interval` (the step), `$__rate_interval` (four steps, at least four minutes, so a rate holds four samples at a one-minute scrape interval) and `$__range` (the range), written as durations.
2. **Time and step.** `time.ts` resolves the range against "now" (the page owns "now"; each refresh is a new window, never the old one sent again). `stepFor` picks the smallest of a fixed list of steps that keeps about 60 points per grid column the panel is wide, and `alignRange` rounds the window to the step so repeated runs hit the same points. Bar and table panels run an instant query at the end of the range; every other type runs a range query (the Prometheus connector sends a step longer than 5 minutes as `lookback_delta` too, so each point reads the newest sample within its whole step: at a day's step, a gauge with the default 5 minutes would show only what was written in the last 5 minutes of each day); a logs panel also sends its `limit` and direction.
3. **Sources and fan-out.** A project dashboard sends each query to the source it names, or the project's first source of that type when `id` is null. A group dashboard sends each query once per selected member project, each to that project's own first source of the type, always with that project's `project_id`. A query whose project has no such source, or whose named source isn't linked, becomes a skipped part with its reason.
4. **The batch.** All requests of a panel go in one `POST /query/batch` (split at 64 by `runRequests`). The route runs at most 8 items at once, each through its own project's filter with the query proxy's limits, and answers 200 with every item's result in order. One item's failure, including an unexpected one, fails only that item, and an item without a `project_id` is refused ("Pick the project this query belongs to.") because a batch never reads a source unfiltered. An item whose source isn't linked answers `not_linked`.
5. **Merging and state.** `mergePanelResults` builds the series, log lines and problems, and decides the state: no parts and no skips is `noQuery`; every part failed or skipped is `unreachable` when each failure is the tool not answering (`unreachable`, `timeout`, `unauthorized`, `too_large`, `tool_error` or a network failure) and `error` otherwise; some failed or skipped, or an answer was cut short, is `partial` (even if the rest is empty, so a failure is never read as no data); no series and no lines is `empty`; else `ready`. Series keys are stable (query, project and sorted labels). A request that fails as a whole shows its reason with no series: never the previous data. While a new window loads, a panel keeps the chart it last drew; there is no mark on the panel itself, only the page's **Updating…** line.

`useDashboardContext.ts` holds what a page needs once: the owner (a project, or a group with its projects), the time, refresh, variables (each read through `GET /label-values` with the project's filter, keeping the choice within what the variable allows), the clock and the status line. Auto-refresh moves "now" and is skipped while the page is hidden. A variable whose values couldn't be read and that has nothing chosen stops the panels that use it (`blocked`): they show **Query error** with "$name couldn't load its values." instead of running with an empty value, and a later variable whose selector needs it isn't read.

**When no source answers.** `PanelStatus` carries `answer` (`unreachable`, `answered` or null), `problem`, `order` (reading order, `y * 24 + x`) and `pending` (still waiting for its first answer: on its variables, or its first run on the way); the status store computes `SourcesDown` (`{problem} | null`): at least one panel ran, every panel that ran answered unreachable and none is pending, so a fast refusal never shows the banner while a slower healthy source is still on its way (what "ran" and "unreachable" mean follows `sourceDidntAnswer` in `runPanel.ts`; a query error counts as answered; a panel held back by a variable whose source didn't answer counts as unreachable with that read's words, `blockedDown`). `useSourcesDown(store)` subscribes with the value's identity so a panel report re-renders nothing unless the outage begins, ends or changes its words. While it holds, the context exposes `paused`: the interval and the focus and visibility catch-ups are not installed; Try again (`refreshNow`), a new range or variable value, or a panel answering resumes it. `PanelFailure` takes `compact` (only the heading, the reason in `title` and `aria-description`), `DashboardPage` draws `SourcesDownBanner` (`role="alert"`, `SOURCES_DOWN`; when it goes with the keyboard in it, the keyboard lands on the title, and when it comes while the keyboard was on a panel's own Try again, on its Try again; never `<body>`) and `RefreshControl` shows `PAUSED_WORDS`. This is a decision (D-d) that amends the older rule that each panel states its own failure when none of them can run.

The dashboard document itself is read once to show the page. A later read that fails (on window focus, after a save, after a refused save) never replaces the page or its edit session: the page shows the dashboard as last read with "Couldn't read this dashboard again, so it shows as last read." and **Try again**.

### The chart chunk

`frontend/src/monitoring/charts/` draws the panels, one component per type behind `ChartView`: time series on a canvas, gauges, bars and the stat's sparkline in SVG, and stats, tables and logs as HTML (`index.ts` exports it as the default). It is loaded lazily from `grid/PanelBody.tsx` (`lazy(() => import("../../charts"))`), and the JSON editor's CodeMirror loads with the JSON tab, so the dashboard page itself stays small and the startup budget (above) holds. `charts/lazyCharts.test.ts` fails if any file outside `charts/` imports the chunk statically (type-only imports are fine); keep it that way when you add code.

- **Decimation.** `decimate.ts` keeps, per pixel column, the first, lowest, highest and last point in time order, so a spike never disappears and a long series costs at most four points per column.
- **Morph and count.** When a panel's query is edited (the grid tracks an edit count per panel; a refresh keeps it), a time series morphs from the last drawn frame to the new data over 380 ms (`mixColumns`, `tween`), a stat counts up to its number, and the panel's frame flashes for 450 ms. Gaps in a series jump to their target.
- **Reduced motion.** `dashboards/motion.ts` follows the system setting live (`usePrefersReducedMotion`), and the grid passes `animate` only for tiles in edit mode with motion allowed. With reduced motion every change jumps: no morph, no count, no highlight. View mode never animates.
- **Colours** come from the design tokens; the canvas reads them through `getComputedStyle` at draw time. `seriesColors` gives a panel's series the eight series tokens in turn (by query and project as they run, then by labels), so no two series share one until all eight are used. Colours stay the same across refreshes only while the panel's set of series is unchanged: a series that appears or disappears shifts the colours of the series ordered after it. Near hues are far apart in the list, the last two are `--series-7` (orchid) and `--series-8` (lime), and `--ok`, `--warn` and `--bad` (Good, Warning and a breached threshold) are never series colours.

### Why a panel is empty

`POST /query/why-empty` (`query/why_empty.py`) says why a query came back empty, but only when a check proves it. The browser never reads Prometheus or Loki: the route runs in the backend through the project's filter (`_link_matchers`, `inject_promql`, `inject_logql`), so every reason is about this project.

- **Body** (`WhyEmptyIn`): `source_id`, `project_id`, `query` (1 to 10000 characters), `start` and `end` (seconds, `end > start`), `metrics` (up to 5 names matching `^[A-Za-z_:][A-Za-z0-9_:]*$`), `selectors` (up to 5 PromQL selectors as written, each 1 to 2000 characters, refusal `SELECTORS_LIST`) and `selector` (a Loki stream selector, up to 2000 characters). Refusals are those of a query (`QueryError`: 404 for a source, project or link that is gone, 422 `bad_request` in plain words for a field).
- **Answer** (`WhyEmptyOut`): `reason` and `message` (`null` exactly for `unknown`). The reasons are `missing_metric` (the first named metric with no series over the whole retention; the prefix says what is missing: `container_cpu_cfs_` is CPU throttling, `container_` cAdvisor, `kube_` kube-state-metrics, `node_` node-exporter; the words name the source, `missing_metric_words(metric, source)`, and append `OTHER_HAS_IT` for the first other Prometheus link of the project that has the metric: each is read under its own filter, concurrently and bounded by `OTHER_SECONDS` = 5, and a failure, a timeout, unreadable secrets or a non-PromQL source add nothing), `nothing_matched` (every metric has series but none matched here; the words add "Try a longer range." only when the range is shorter than `LONG_RANGE`, 7 days, the query has no comparison (`has_comparison`, from `query/promql_text.py`: `> < == != >= <=` outside strings and `{…}`) and every selector, with the filter, has older samples; a selector that starts with a name must return that name, a nameless one any; with no `selectors` the metric names are used as before; that read failing leaves the advice out), `missing_labels` (a label the selector needs that no stream has in the last 30 days, `LOKI_LOOKBACK`), `no_streams`, `older_lines` (the newest line, read up to now, is older than the range, or the range is quiet), `filtered_out` (the selector's streams have lines in the range but the rest of the query drops them) and `unknown`.
- **Bounded and never wrong.** The whole explanation is bounded by `WHY_EMPTY_SECONDS` (10 s). A check that fails, times out, can't read the source's secrets or sees a malformed answer returns `unknown` with no words and never an error status; so is a Prometheus query that names no metric, a selector that can't be read, and any other source type. The words are OmniKrux's own: a tool's error text never reaches the answer. `LokiConnector.stream_count` and `newest_line` make the two Loki reads.
- **Frontend.** `dashboards/emptyReason.ts`: `emptyCheck(sourceType, request, range)` builds the body (null when the text, the project, the window or the limits don't allow one), `useEmptyReason` keys the query by source, project, text and the window rounded to the minute, and returns the server's `message` as given (null while loading, on failure and for `unknown`; a newer window of the same query keeps only window-independent reasons while its check loads), and `usePanelEmptyReason(panel, run, empty, settled)` asks about the first request of the run that is shown, sending `selectors` from `scanSelectors(query)` (unique, at most 5; when a sixth, or one over 2000 characters, would be left out, none is sent and the server judges by metric names). `useEmptyReasonState` / `usePanelEmptyState` return `{words, pending}`, and `PanelBody` shows `PanelWait` (empty, `aria-busy`) for up to `EMPTY_WORDS_DELAY_MS` (800 ms) while a check is pending; a failed check ends the wait at once, and words already shown stay while a refresh's check runs. `PanelBody` calls it above every early return and decides what wins: a failure, then the log-in-chart note (`logQueries.ts`), then `windowHint` (`WINDOW_SHORTER`, from `panelWindowHint`: the step is longer than the query's window), then the reason, then **No data in this time range.** The query tab, Explore (metrics kind) and `LinkedLogs` use the same hook. A group dashboard asks about the first project only and prefixes its name.

`query/words.py` (`plain_query_error(language, text, positioned)`) rewrites a tool's PromQL or LogQL parse error and Loki's range limit (as days, hours or minutes) in plain words; `run.py` applies it only to `bad_query`, and drops the line and column when the project's filter was injected, because they would point into text the user didn't write.

### Drafts and the leave check

`frontend/src/monitoring/dashboards/drafts/` and `editor/`:

- Edit sessions live in `editSessions` (`useDashboardEditor.ts`), one per workspace tab, and a dashboard has at most one session per window: a second tab asking to edit gets "This dashboard is being edited in another tab." The editor reducer (`editorState.ts`) holds the draft, the base version it started from, the JSON tab's text and problems, and a per-panel change count.
- `useDraft.ts` writes the draft to `localStorage` (`omnikrux.monitoring.draft.<dashboard id>`) 500 ms after each change, and at once when the page hides or goes away; Save and Discard remove it. Every access to storage is caught: blocked, full or tampered storage means no drafts, and an entry that can't be read is removed rather than offered.
- Each session writes under its own `writer` id and removes only what it wrote. When another window changes this dashboard's draft (a `storage` event), the session whose user changed it last writes, so the newest draft wins and nothing is dropped silently.
- With storage blocked the edit bar warns, and a `beforeunload` handler asks before a reload or close. Browser Back and reload are otherwise not held; the draft is offered back (`DraftBanner`) when the page opens without a live session.
- **Undo.** `EditingState.past` (newest last, at most `UNDO_LIMIT` = 50) keeps the draft before each edit that changes it; an edit with the same key as the last one (`updatePanel:<id>[:<step>]`, `json`, or the `key` a `setDashboard` sends, such as `title` or `variables:<i>`) continues that step. `updatePanel` takes a `PanelStep`: `options:<field>` (`title`, `description`, `min`, `max`, `threshold:<i>`), `query:<ref>:<field>` (`expr`, `legend`), `chart:<field>` (`limit`, `columns`) and `alert:<field>` are typing and join a run in the same field only; `type` and `once` (a click: add, remove, a choice, Apply) never join or are joined, so each is its own step; `auto` is a change OmniKrux makes itself (clearing the contact points of a hidden alert) and makes no step. A step left out keeps the key `updatePanel:<id>`. The Alert tab decides per edit from the keys that actually changed: typed fields give `alert:<field>`, any pick gives `once`. `undo` applies the step through `applyDocument`, never pushes, and is refused with `JSON_FIRST` like any draft edit; `start`, `resume` and `discard` clear it. `duplicatePanel` copies a panel deeply (title `{title} (copy)`, no alert) under the original. `VariablesDialog` applies the whole list as one `setDashboard`, so one undo step; `variableProblems` names the panels that still use a variable.
- **Panel sizes.** `layout.ts` `MIN_HEIGHTS` gives each type a minimum height inside `placePanel`, so a move, resize, add or duplicate never makes a panel too short to draw; `drawTimeSeries.ts` drops its axis labels when the plot would be under `SHORT_PLOT` px, and the panel body clips what is left.
- `leaveGuard.ts` (`heldLeave`) decides which tab actions leave unsaved changes behind: closing the tab, navigating it elsewhere, Back or Forward in its history. `MonitoringApp` asks it before every tab action, and `LeaveDialog` offers **Stay**, **Discard changes** and **Keep draft and leave** (the last only when drafts work).
- "Unsaved work" is one question, `hasUnsavedWork` in `editorState.ts`: a draft that differs from its base, or JSON text that doesn't apply yet (the draft keeps its last valid version, which may equal the base). The leave check, the stored draft, the reload prompt, opening something just made in a new tab, the draft offer and a save's answer all ask it, so a broken paste is never dropped silently.
- Save with no changes, or with no JSON text waiting, writes nothing and just ends the session. Every save (Save dashboard, Ctrl S, Review changes and Save over it) is refused while the JSON text doesn't apply, and edits outside the JSON tab are refused with `JSON_FIRST` until it is fixed or discarded, so typed text is never dropped. A save over a newer version is reviewed first (`SaveConflict`). Restoring a version is refused while a draft or an edit session exists for the dashboard.

### Ready-made views

`dashboards/ready_made.py` builds each view as a normalised, valid document from small helpers, on request; nothing is stored and the builder makes no call. Their sources are `{"type": …, "id": null}`; the route fills in the chosen Prometheus's id. A project gets all five Prometheus views for Kubernetes with a Prometheus source, `nodes` alone for other kinds, and, with a Loki source, the sixth key `logs` (also for a Loki-only project). `ReadyKey` and `READY_ORDER` end with `logs`; `PROMETHEUS_VIEWS` and `LOKI_VIEWS` (`pods`, `logs`) say which view reads what.

| Key | Title | Variables | Panels | Reads |
| --- | --- | --- | --- | --- |
| `cluster` | Cluster health | none | 10: node and Pod counts, CPU and memory requested, Pods by phase, CPU and memory by namespace, restarts | kube-state-metrics, cAdvisor |
| `nodes` | Node health | `instance` | 7 (6 off Kubernetes): CPU, memory, load, root disk, network, and node conditions on Kubernetes | node-exporter |
| `namespaces` | Namespace health | `namespace` | 6 | kube-state-metrics, cAdvisor |
| `workloads` | Workload health | `namespace` | 6 | kube-state-metrics, cAdvisor |
| `pods` | Pod health | `namespace`, `pod` | 6, plus a logs panel when the project has Loki | kube-state-metrics, cAdvisor |
| `logs` | Logs overview | `namespace` (Loki label values; only with a Pod label set) | 5: **Log lines per second** (`p-1`), **Recent lines** (`p-5`, limit 200), **Errors and warnings** (`p-2`, `bars`), **Noisiest streams** (`p-3`), **Recent error lines** (`p-4`, limit 100) | Loki |

`NEEDS` says which exporters a view reads, `NEED_METRIC` is one metric that proves each reports (`kube_pod_info`, `container_cpu_usage_seconds_total`, `node_cpu_seconds_total`), and `NEED_NOTE` is the sentence the project page shows when it doesn't. `GET /projects/{id}/ready-made` reads each Prometheus link once (`prometheus_pick.read_prometheus_links`: the three `NEED_METRIC` names over the whole retention through that link's filter, links in parallel). `pick_prometheus` chooses the first link that holds everything a view needs, else the readable link that holds the most, else the first; `ReadyMadeOut.source_name` names it and the document's queries carry its id. A need that no readable link holds is `missing`; when a link holds it but its filter hides it, `NEED_FILTERED` says which link and filter; and while a link that might hold it couldn't be read, the view is `checked: false` with that link's reason and says nothing missing. A panel id is never reused within a view (`_Panels.add(..., id=None)`, with a comment): the Logs overview's Recent lines is `p-5` although it is second, so a saved copy's panel map stays right. A view's counts follow the live-proven queries in the module (requested CPU and memory as shares of scheduled Pods, workloads by owner with `(no owner)` for bare Pods, node names from `node_uname_info`, Restarts as `counter − counter offset $__interval` drawn as `bars`).

**Log labels** (`dashboards/loki_labels.py`). A Loki's streams carry either the OpenTelemetry names (`OTEL`: `k8s_namespace_name`, `k8s_pod_name`, `k8s_container_name`, `service_name`) or the classic ones (`CLASSIC`: `namespace`, `pod`, `container`, `app`). `read_loki_facts` reads the label names once per request, from the project's first Loki link, through its filter, over `LOKI_LABEL_WINDOW` (7 days); `pick_label_set` returns `OTEL` when both its namespace and Pod labels exist, else `CLASSIC` only when both of its own exist, else `None`, and neither is ever guessed. `log_group` and `group_label` pick the grouping label (one rule, `sources.loki.stream_group`, shared with the catalog's level sample). **The level field.** `sources/loki.py` `level_field_of` decides it from a sample of `LEVEL_SAMPLE` = 50 newest lines (`LokiConnector.level_field`, one backward `query_range` of the filtered `{group=~".+"}` selector): `detected_level` when any sampled line has it non-empty (the OpenTelemetry Collector's streams do), else the first of `LEVEL_LABELS` (`level`, `severity`, `lvl`) every line has non-empty, else `None`. It is `SourceCatalog.level_field` (a failed read gives `None` and the catalog still answers), `SourceCatalogOut.level_field`, the frontend's `OwnerCatalog.levelField` (first Loki in link order with one; a group: its first project with a Loki) and `LokiFacts.level` (read only for the Logs overview: `read_loki_facts(..., with_level=True)`; the ready-made list never samples it; `level_read` says whether the sample answered). A level is only ever used after a `|`, as a label filter: `| F=~"ERROR_LEVELS"` and `sum by (F) (count_over_time({sel} | F=~"ISSUE_LEVELS" [$__interval]))`, never inside `{…}`, because `detected_level` is structured metadata a stream selector can't match. With no level field the panels use `SKIP … ERROR_TEXT` / `WARN_TEXT` line filters (`level=error` and the like in the line). The texts (`ERROR_LEVELS`, `ISSUE_LEVELS`, `ERROR_TEXT`, `WARN_TEXT`) are in `ready_made.py` and, word for word, in `build/writeQuery.ts`. `SKIP_LOKI_QUERY_LOGS` (lines with `query_hash=`, `query_type=`, `caller=roundtrip.go` (Loki's query frontend, which logs the label reads) or `get or create table`, Loki's own query logs) ends Recent lines and Pod health's Logs panel; `SKIPPED_DESCRIPTION` is the panel description and `suggest.ts` writes the same text for the Recent log lines suggestion. A line of the user's own with one of those words is dropped too, so the description says what is removed. Pod health's Logs panel falls back to `CLASSIC`. `loki_notes` puts what is lacking into the view's notes (`LOKI_UNREAD`, `LOKI_EMPTY`, `POD_LOGS_NO_LABELS`), and `checked` is false for the Logs overview when the labels couldn't be read (the reason appears once, in the note).

**Which Prometheus a copy reads** (`dashboards/source_fill.py`). `needs_of(expr)` reads the metric names of a PromQL text (`query/promql_text.py`: outside strings, selectors, comments and `by`/`on` label lists; a name containing `:` needs nothing) and maps them by prefix (`NEED_PREFIXES`: `kube_`, `container_`, `node_`). `pick_for(links, needs)` takes the first readable link whose `has` covers every need, else `None`: never "most of" and never "first". `fill_prometheus_ids(services, project, configs, doc, ready_key=None)` and `fill_all` fill a null Prometheus id only with two or more Prometheus links and only when a read proved the pick; Loki sources and ids already set are never touched, and links are read once per request (`links=` can pass ones already read). With `ready_key` (a copy of that ready view) an id is kept only when a read proved it, and with fewer than two links nothing is read and the ids go to `null` (the same single source, `null` meaning "the project's first"). It runs in `copy_dashboard` for a project owner, in the import commit (`transfer/importing.py`, one read for every planned document) and in the update below. Group owners are nulled by `adapt_sources` and nothing is read.

**A copy's offer of the newer view** (`dashboards/ready_update.py`, `ready_history.py`; migration `0012`, table `monitoring_dashboard_ready_origins`: `dashboard_id` primary key, `project_id`, `key`, `digest`, `panels` JSON text, `copied_at`, `updated_at`, deleted with the dashboard). Copying a `ready:` view writes the row in the copy's transaction: the view's `view_digest` (sha256 of the canonical variables and panels, with no source id and no document title, time or refresh) and a map from the view's panel ids to the copy's. `copy_of(services, record)` finds the view for a saved dashboard (database only): a row, or, for an old copy, an exact match (version 1 `copied` from exactly one view title, a project owner that has the key, and panels that keep a view panel's id, a title the view has or had, and a query text from `EARLIER`). `EARLIER[key][panel id]` (`EarlierPanel(titles, queries)`) is generated, not written by hand, by running each earlier ref's own `build_ready_made` (`monitoring-v0.1.0-alpha.1` and `969dcbc`) over the kinds and label sets; to add a ref regenerate it. An old copy's map marks every EARLIER panel it did not match `REMOVED` (`"-"`), so a panel the user deleted stays deleted and one they rewrote stays theirs. Known limit: an old copy made before a panel that exists only for some kinds or only with Loki (nodes `p-7`, pods `p-7`) is not offered that panel. `build_view` reads the Prometheus links and the Loki facts once and says `checked` false when any needed read failed (or the Logs overview's level sample did), and then there is no update. `merge_update(spec, view, panels, linked=)` replaces view panels by the map (a source the user picked on a query ref is kept; a removed panel stays removed, kept in the map as `REMOVED`; a panel the view dropped is removed; new panels go below the bottom row with a fresh `p-N` id if taken; the variables they use are added by name; `_view_variables` first replaces each variable of the copy that is, unchanged, one the view has or had (`EARLIER_VARIABLES`, generated like `EARLIER`) by the view's current one of the same name, else of the same label and source type, in its place, and drops one the view no longer has; one the user changed stays, and a renamed or dropped one stays while a panel or variable the update keeps still reads it, since rewriting `$old` there would read another label's values), then `ready_update_for` fills null Prometheus ids from the same proved links and validates; an invalid merge offers nothing and logs. The merged document is compared with the saved copy as today's rules read it (`validate_dashboard(record.spec)`, the stored spec when that refuses), so an option added since, such as a table's `valueColumn`, is no change and offers nothing. `GET /dashboards/{id}/ready-update` answers it. `ready_origin_to_save` accepts the save's `ready_digest` and `ready_panels` only when the digest is the view's now. `DashboardStore._advance` (every save path) retires map entries whose copy panel the saved spec no longer has to `REMOVED`; a restore keeps every `REMOVED`, drops entries for panels an update had added (so it is offered again) and sets the digest to `RESTORED`. A failing ready check never fails a committed write: `_saved_out` answers `ready_copy_of: null`.

To add a view:

1. Add its key to `ReadyKey` and `READY_ORDER` (and `PROMETHEUS_VIEWS` or `LOKI_VIEWS`), its title and description, its `NEEDS`, a builder function and its branch in `build_ready_made`.
2. Make `ready_keys` offer it for the right project kinds.
3. Add it to `tests/monitoring/test_ready_made.py` (every view must validate as a project dashboard) and, if it reads a new exporter, add the exporter to `Need`, `NEED_METRIC` and `NEED_NOTE`.
4. Add it to the table above and the list in the [user guide](../user/monitoring.md).

The time series style `bars` (the **Bars** choice) is a style of `timeseries`, drawn by `drawTimeSeries.ts` as one bar per step, as wide as the run's step; it is not a panel type. The Restarts and Errors and warnings panels use it.

To add a panel type:

1. Backend: add it to `PANEL_TYPES`, `DEFAULT_SIZES` and `_OPTION_KEYS` in `schema.py` and write its options in `_options` with defaults.
2. Frontend: the same in `schema.ts` (`PANEL_TYPES`, `DEFAULT_SIZES`, `defaultOptions`, the options walker), plus `queryKindFor` in `runPanel.ts` (instant or range) and how `mergePanelResults` treats its answer.
3. Add cases for it, valid and invalid, to `dashboard_schema_cases.json`; both walkers must pass them.
4. Add its chart component under `charts/` and a branch in `ChartView.tsx`. Keep it inside the chunk.
5. Settings: a tile and glyph in `editor/ChartTab.tsx` (with its options there), anything its options need in `editor/OptionsTab.tsx`, and what `changeType` should keep.
6. Document it in the user guide's panel types and in the options table above.

On the page, `page/ReadyUpdateNote.tsx` shows the note (`role="status"`; **Not now** is kept in `localStorage` under `omnikrux.monitoring.readyUpdate.<dashboard id>` as the digest, every access in try/catch) and `DashboardPage` applies **Update to the newer version** as one `setDashboard` edit (edit mode first if needed; refused with `JSON_FIRST`, and with "Save or discard your changes first" over a draft that differs from the saved dashboard). `useReadyUpdate(id, version, enabled)` asks again per saved version. The update stands while the draft it replaced is in undo's steps, and for good once later steps push it out of them (`kept`: Undo can no longer reach it); Undo past it or Discard brings the offer back, and the save sends `ready_digest` and `ready_panels` only then (`readyFor(state)` in `useDashboardEditor`). While the update is offered the editor reserves the panel ids of the saved version and of the route's map (`reserve`, `reservedIds`, `nextPanelId(spec, reserved)`) so a new panel never takes an id the map holds. The note is hidden while the sources-down banner shows.

### Where things are

Backend, under `backend/omnikrux/monitoring/`: `dashboards/` (`schema.py`, `store.py`, `api.py`, `ready_made.py`) and, in `query/`, `run.py` (the pipeline behind `POST /query`, the batch and label values), `api.py` (the routes).

Frontend, under `frontend/src/monitoring/`: `dashboards/` (`schema.ts`, `interpolate.ts`, `time.ts`, `runPanel.ts`, `layout.ts`, `api.ts`, and the folders `page/` (header, time, refresh, variables, the page), `grid/` (panels and their states), `editor/` (edit mode, settings, save), `drafts/`, `json/`, `versions/` and `create/` (new, copy, delete)), `OwnerDashboards.tsx` (the lists and ready-made views on project and group pages) and `charts/`.

## The catalog

The catalog is what a project's sources hold under that project's label filter: metric names with their type, help, unit, labels and series count, and Loki's stream labels with their values. Add panel, the suggestions, the recommendations and Explore's list all read it.

### Route and shape

`GET /api/monitoring/projects/{id}/catalog` (`explore/api.py`) answers one section per linked source, in link order: `source_id`, `source_name`, `source_type`, `state` (`ok`, `partial` when it carries notes, or `error` with a `message` and no catalog), `built_at`, `metrics`, `labels`, `streams` and `notes`. A source that fails is its own `error` section and never fails the project's other sources. It is read only, so nothing is audited. `?refresh=true` rebuilds (`true` or `1`; `false`, `0` or nothing reads the cache; anything else is a `400`). A project that doesn't exist is `404 not_found`. While OmniKrux stops, the closed cache starts no build and the route answers `503 unavailable` ("OmniKrux is stopping. Try again in a moment.").

### What each connector reads

`Connector.catalog(transport, matchers=, now=, limits=)` returns a `SourceCatalog` (`sources/connector.py`).

- **Prometheus-compatible** (`prometheus.py`): `/api/v1/label/__name__/values` and `/api/v1/labels`, both with `match[]` set to the link's filter; `/api/v1/metadata?limit_per_metric=1`; and `/api/v1/series` over the last 15 minutes with the filter injected into `{__name__=~".+"}`, for the labels and series count of each metric. A metric's type comes from its metadata or, without it, from the histogram family rule: `_bucket`, `_sum` and `_count` follow their base name (and a `_bucket` with an `le` label is a histogram). A tool that refuses to list series (4xx), answers too much or too slowly leaves labels empty and adds a note.
- **Loki** (`loki.py`): without a filter, `/loki/api/v1/labels` over the last hour and the values of each label (six calls at a time). With a filter, one `/loki/api/v1/series` call with the filter as the selector, so nothing outside the filter is ever asked for, and the labels and values are read from the streams it returns. Labels that start with `__` are dropped.

### Limits and notes

`CatalogLimits` holds the limits and the connector adds a plain-words note when one applies:

| Limit | Value | Note |
| --- | --- | --- |
| metrics | 5000 | "Showing the first 5000 metrics. Search and the list cover only those." |
| help text | 200 characters, cut with `…` | none |
| series read | 50000 | "Labels per metric come from the first 50000 series." |
| labels per metric | 50 | none |
| stream labels | 50 | "Showing the first 50 log labels." |
| values per stream label | 200 | "Some log labels have more than 200 values; only the first 200 are listed." |
| streams read | 5000 | none |
| no series listing | | "This source didn't list its series, so labels per metric are missing." |

### The filter rule and one caveat

Every Prometheus call that can take `match[]` carries the link's filter, so names and labels come only from what the project may see. The metadata endpoint takes no `match[]`, so it is read whole, but only the names the filtered list returned are looked up in it, and for a histogram's base name only the type is read, never its help or unit.

With `limit_per_metric=1` the answer holds a single entry per metric name, whichever the tool returns first. So a metric name that two projects both export (the same exporter on two clusters behind one shared Prometheus) can show the other project's help text. Only the help and unit are affected; the names, labels and series counts always come from the filtered calls.

### Cache

`explore/catalog.py` keeps entries in `CatalogCache`, keyed by project id, source id, the filter's text and the source's `updated_at`, so one project's entry is never served to another and a changed filter or source builds a new one.

- An entry is served for 300 s (an error for 30 s). `refresh=true` rebuilds, but not more than once per 10 s per cache entry (a project and source pair); a refresh inside that gap gets the entry as it is.
- One build per key at a time (single flight): every caller for that key awaits the same task. A caller that goes away never cancels it.
- A build is bounded by 20 s inside the shared task, so a timed-out build ends there and its error is cached like any other. `project_catalog` reads at most four of a call's sources at once, and the whole call answers within the timeout however many sources hang.
- At most 64 entries are kept, the least recently used dropped first.
- The secrets are checked before any request, as for a query. A source whose secrets can't be read is that source's `error` entry.

In the browser, `useProjectCatalog` keeps an answer for 300 s too (`CATALOG_STALE_MS`), and `useRefreshCatalog` asks for `refresh=true` and puts the answer in the cache. A group's catalog is its members' catalogs read one by one (never one request for several projects) and merged by name in `catalog/merge.ts`. Both shapes carry `builtAt`, the oldest build, for the "Known metrics from …" line.

## Building faster: the finder and the suggestions

Code is in `frontend/src/monitoring/build/`. Nothing here calls a model or a paid service.

### The finder

`finder.ts` turns plain words into candidate panels. `buildFinderIndex(catalog)` tokenizes the catalog once (metric names split at `_` and `:`, labels, help words, stream labels and values), and `findPanels(index, text)` scores entries, so a keystroke never re-splits thousands of names. The rules:

- The text is lowered and split on anything but letters, digits, `_` and `:`, and then each word is split again at `_`; words in `STOP_WORDS` are dropped. `by` or `per` followed by a word is the split label; `p50`, `p90`, `p95` and `p99` set the percentile.
- A word scores 4 for a whole-token match (after plural stripping and `SYNONYMS`), 2 for a token it starts (words of three letters or more), 2 for a label name and 1 for a help word. An entry carrying the split label gets 4 more, and one that lacks it loses 3. An entry with no content points never qualifies on intent alone.
- An intent bonus is added by kind: errors (the `error` synonym group, a status label on the counter) +3, latency (a percentile or the latency group, a histogram that looks like a timing) +3, logs +3 for lines and +1 for volume, and "volume" or "count" +3 for volume.
- Results sort by score, then kind (rate, errors, quantile, value, volume, lines), then series count, then title; at most six are kept (`FINDER_MAX_RESULTS`), and a candidate whose query can't be written (`UnwritableQuery`) or repeats an earlier query is skipped.
- Queries are written only through `writeQuery.ts` (`writeMetricQuery`, `writeLogQuery`, `writeVolumeQuery`), which writes a name or label only when it is a plain identifier.

A test (`finder.test.ts`) matches 5000 metrics and requires each search to take under 50 ms on average.

To add a synonym, add the word to the right group in `SYNONYMS` (or a new group, then use it where intent is read in `findPanels`) and add a case to `finder.test.ts`. To add a candidate kind, extend `Kind` and `KIND_RANK`, make `findPanels` call `put` for it, write its query in `write`, and add its tests to `finder.test.ts`.

### The suggestion table

`suggest.ts` holds `RULES`, one function per suggestion; each returns a `Candidate` or `null` when what it needs isn't in the catalog. `suggestPanels(catalog)` runs them in order and keeps up to `MAX_SUGGESTIONS` (8): `requestRate`, `errorRate`, `latencyP95`, `podRestarts`, `logVolume`, `cpuByPod`, `memoryByPod`, `nodeCpu`, `targetsDown`, `errorLogs`. Two rules pick a label in a fixed order: the split label from `SPLIT_LABELS` and the log label from `STREAM_LABELS` (`namespace`, `app`, `service_name`, `job`, `container`), so a cluster whose logs carry both `namespace` and `job` gets `{namespace=~".+"}`.

To add a suggestion:

1. Add a `Make` function to `RULES` in `suggest.ts`. Write its query through the writers, give it a stable `key`, a title and a subtitle.
2. Add its exact-query test to `suggest.test.ts`, against a catalog from `testCatalogs.ts`, and a case for when it must not appear.
3. Add its template to the kind test `test_suggestion_templates_run_on_the_cluster`, with the built-ins filled in (`$__rate_interval` as `4m`, `$__interval` as `30s`).

`candidatePanel` turns a candidate into a panel for the dashboard schema (a logs panel takes no `unit`). `usePreviews` runs the first few cards' queries through `POST /query/batch` (each item carries `project_id`) 250 ms after the list settles, with at most three previews at a time in Add panel.

### One suggestion source

`build/useSuggestions.ts` (`useSuggestions(ctx)`) is the one place that reads the owner's catalog, builds the candidates (`suggestPanels`, at most eight), runs their previews (`usePreviews`, bounded) and writes the heading. `DashboardPage` calls it once and hands the result to the suggestions rail and the Add panel picker, so the two never disagree; it reads nothing in view mode, for a ready-made view, or while edit mode shows neither. A card whose preview is empty is marked **No data now** and keeps its place. `heldKeys` (`candidates.ts`) marks cards already added in the picker and the rail. The picker's finder lists the curated panels first when every typed word is literally in their title or metric name (`curatedPanels` in `suggest.ts`); `humanTitle` keeps acronyms in capitals and `legendFor` names a legend from the first `by (…)` clause. The shortcut `suggestionsFocus` (`s`) shows the rail first when it is hidden.

## Recommendations

`recommend.ts` holds `RULES` (`perSecond`, `widerWindow`, `stackedArea`), each a `RecommendationRule` whose `evaluate(context)` returns a `Recommendation` (`id`, `key`, `text`, `apply(panel)`) or `null`. `recommendFor` returns the first whose key was not dismissed. The key names the rule, the panel and the query, so a dismissal holds for that one case. `RecommendationBar` shows it: **Apply** passes `onApply` a function that rewrites the panel as it is at that moment, and says "That query changed. Review it and try again." when the rewrite changes nothing. Dismissals live in `localStorage` under `omnikrux.monitoring.recommendations.dismissed` (at most 500, with an in-memory fallback), scoped by dashboard id or `explore:{project id}` (`dismissals.ts`).

To add a rule, write a `RecommendationRule` and add it to `RULES`, or call `registerRecommendationRule(rule)`, which returns an unregister function. `RecommendationContext` has an `alert` field, which the panel's Alert tab sets from the alert dry run; it also registers the rule that suggests a calmer threshold (see [The dry run](#the-dry-run)).

## Explore

Code is in `frontend/src/monitoring/explore/`; the page is lazy like the rest of Monitoring (`ExplorePage.tsx`), and it draws through the lazy `charts/` chunk.

- **Enter runs the query.** `QueryBar.tsx` runs on Enter (not with Shift; Ctrl or Meta goes through `exploreRun`; never while composing, `isComposing` or key code 229), Shift Enter keeps the new line, and `shortcuts.ts` has the one `exploreEnter` entry for the `?` sheet. Under a Prometheus source the Log lines box runs its own text; `LinkedLogs` takes a `query` prop (the whole text that runs) for its header. `BrowseList` takes `answered` (`catalog.sourceStates[source] === "ok"`) and says "no metrics" or "no streams" only for a list that was read.
- **Run model** (`useExploreRun.ts`). The text runs `EXPLORE_DEBOUNCE_MS` (300 ms) after the last change, or at once with `run`. Each run is one `POST /query/batch` item carrying `project_id`, so the label filter always applies, and it is built with the same `buildPanelRun` as a dashboard panel. A newer run aborts the older one (`AbortController`) and gets a higher run id; an answer for an older id is dropped. The outcomes are `idle`, `done`, `invalid` (the tool refused the query, or `quickCheck` found an unclosed bracket or quote; the last good result is kept and drawn dimmed as **Last good result**) and `failed` (nothing is drawn). A change of project or source starts over. In logs mode the chart is the log volume (`writeVolumeQuery`, split by the Split chip). `useLinesRun` runs the lines under the chart: one item of at most 1000 lines (`LINES_LIMIT`), newest first, over the whole range or the chosen window, with states of its own, so a failure stays in its section.
- **View state.** `ExploreView` in `shell/tabState.ts` holds `project`, `source`, `expr`, `logs` and `time`. The page writes it with `replace` after a pause; `samePageAndItem` treats an Explore replace as staying, so focus stays in the query field. Each field is validated on its own when a tab is restored. A view that changes under the page (Back, or the sidebar opening Explore on another project) restarts it from that view.
- **Builder** (`builderState.ts`). Picking a metric or stream, **Split by** and **Only** are a reducer over `ExploreBuilder`; `builderQuery` writes the query through the writers. A hand edit sets `detached`, and a chip click writes the query again. `rankOnlyLabels` in `LabelChips.tsx` picks the six **Only** labels: those the project's Loki streams have first, then `namespace`, `pod`, `container`, `job`, `instance`, `service`, `node`, then the split, status and level labels from `writeQuery.ts`, then the rest alphabetically with `app_kubernetes_io_*`, `helm_sh_*`, `label_*` and other `*_kubernetes_io_*` labels last. Choosing a value never reorders them, since a moved row would drop the keyboard: a label with a chosen value past the six is added after them, so it can be turned off.
- **One query, languages and logs mode.** `severalQueries` (`build/promql.ts`, over the shared tokenizer) refuses two queries (`ONE_QUERY`); a line that starts with an operator or ends with a joining word never counts as a second one. `useExploreRun` takes `enabled`; in logs mode (`kind === "logs"`) it is off, no chart is drawn and only `useLinesRun` reads the lines (its `bad_query` answers are `invalid`, its text clears the lines and says `FIX_QUERY`). `languageHold.ts` (`LANGUAGE_HELD`) holds the text when a source or project change swaps PromQL for LogQL (or back): nothing runs, nothing is recorded, **Add to dashboard** is off, until the text is cleared or fits the source. `linkedLogSelector` uses the OpenTelemetry label names when the Loki has both `k8s_namespace_name` and `k8s_pod_name`.
- **Chips.** `LabelChips.tsx` shows at most `SHOWN_VALUES` (8) values per label, then **{n} more** in place; labels named `id`, `uid`, `container_id` or `image_id`, or with more than 50 values, get none. A hand edit unpresses the chips (`detached`, `DETACHED_LINE`).
- **Trail** (`trailStore.ts`). Per project in `localStorage` under `omnikrux.monitoring.explore.trail.{project id}`, twenty entries (eight shown). Every access is guarded: blocked or damaged storage only loses the trail.
- **Add to dashboard** (`addToDashboard.ts`). Saves through `PUT /dashboards/{id}` with `origin: "explore"`; the backend then adds `from: "explore"` and `added_panels` (the titles of panels new in that version) to the `dashboard_save` audit details, and refuses the save with a conflict before auditing when the version moved. A new dashboard is created with the panel in it (`createDashboardWithPanel`).

### Log lines in the charts chunk

`charts/LogsChart.tsx` draws every logs panel and Explore's lines: `logTime(ts, now)` adds the date when the line isn't from today, each row has a level dot (`lineTone` from `explore/logLinks`), and a ResizeObserver puts rows under 480 px (`data-narrow`) on two lines, time, dot and tag first. `onContentHeight` (forwarded by `ChartView`) lets Explore size its box as `min(320, content + 8)`. Table panels read `valueColumn` in `charts/reduce.ts` (`valueColumns`: with it off no value cell is written; one query's column is named by its legend when the legend has no `{{`, else **Value**, and `TableChart`'s `initialSort` reads a sort saved on "Value" as that one value column); `BarChart` uses `max = Math.max(max, 1)` for `percentunit`. `editor/legend.ts` names a series by its only varying well-known or `k8s_` label alone.

### Chart selection and marks

`TimeSeriesChart` binds pointer and key handlers for a window only when `onSelect` is given, which only Explore does, so dashboards get the same chart as before. A drag across the plot, or `Shift ←` and `Shift →` from the crosshair (chosen once the keys rest), selects a window that snaps to the run's step (or the samples' spacing); the band stays drawn over the whole range. `marks` (`logMarks`) draws one tick per log line at its time, toned by level (`lineTone`), along the bottom. The chosen window goes to `useLinesRun`, and **Show all** (or Esc) clears it.

## Alerts

Alerts are rules over a project's sources, checked by OmniKrux or by the tool that holds the data, with contact points to tell and silences to mute. The routes are under `/api/monitoring/alerts`. For what they do for users, see [Alerts](../user/monitoring.md#alerts).

### Code layout

Backend, under `backend/omnikrux/monitoring/alerts/`:

| Path | What it holds |
| --- | --- |
| `router.py` | Collects the alerts routes and adopts them into the Monitoring router (`adopt()`, never `include_router`). |
| `api.py` | Rules (`/rules`, history, pause, resume, delete reviews, attach to a panel), tool sync (`/targets/{id}/sync`), `panel-states`, `overview`, `capabilities`, `channels`, `dry-run` and silences. |
| `types.py` | The shared words: `Condition`, `TargetState` and `STATE_ORDER`, `worst`, `ToolKind`, `Engine`, `ALERT_PANEL_TYPES`, `EVERY_CHOICES`. |
| `store.py` | `AlertStore`: rules, targets, instances, history and delivery rows, and what gets pruned. |
| `rule_expr.py` | The query text an alert runs, and the message templates. |
| `evaluate.py` | One check, pure: the state machine of a target's series. |
| `engine.py` | `AlertEngine`: the loop that checks the targets OmniKrux runs. |
| `notify.py` | `Notifier`: who is told what after a check. |
| `sync.py` | `AlertSync`: the targets of a rule, kept in line with projects, links and tools; the `ToolSync` protocol. |
| `dry_run.py` | The dry run: how often a condition would have fired, on real data. |
| `silences.py` | OmniKrux's own silences, the matchers' parser and the Alertmanager silence client. |
| `contact_points/` | `types.py` (types, settings, secrets, copy), `store.py`, `senders.py`, `api.py` (`/alerts/contact-points`) and `export.py`. |
| `tool/` | `prometheus_rule.py` (the `PrometheusRule` handler), `loki_ruler.py`, `channels.py` (Alertmanager routes as channels) and `state_reader.py` (the state of rules that run in a tool). |

`sources/alertmanager.py` is the Alertmanager connector (`alertmanager` is a source type; it can't run queries). `dashboards/schema.py` validates a panel's `alert`.

Frontend, under `frontend/src/monitoring/alerts/`: `api.ts` (client, hooks and types), `format.ts` (state words, durations, the one-line sentence, the dry run's sentence), `limits.ts`, `ruleExpr.ts` (the TypeScript twin of `rule_expr.py`), `leave.tsx` (the unsaved-work question), `page/` (the Alerts page: list, details, chart, history, engine note), `rules/` (the rule form, its sentence, **Where it runs**, the dry run line, attach), `contacts/`, `silences/` and `reviews/` (the cluster review a rule's removal opens, and the rule lines of delete reviews). The panel's **Alert** tab is `dashboards/editor/AlertTab.tsx`, and Home's firing section is `home/FiringSection.tsx`.

Tables (migration `0009`): `monitoring_alert_rules`, `monitoring_alert_targets`, `monitoring_alert_instances`, `monitoring_alert_history`, `monitoring_contact_points`, `monitoring_silences` and `monitoring_alert_deliveries`.

### The rule, its targets and the reconciler

A **rule** is what the user wrote: scope (a project or a group), source type and optional source, query, condition, severity, message, contact points, engine (`omnikrux` or `tool`), an optional channel, and its origin (`page`, or `panel` with a dashboard and panel id). It has a `version`; a save names the version it started from and a later one is refused with "This rule was changed somewhere else since you opened it".

A **target** is one rule in one project: the project's source, the engine it really runs in, `eval_expr` (what OmniKrux queries; the project's filter is added by `run_query`), `rule_text` (what a tool runs, with the project's filter injected into every selector) and, for a tool, its `tool_object` and `applied_version`. A group rule has one target per member project and never reads another project's source. `desired(rule)` in `sync.py` says what the targets should be; `reconcile_rule` writes that (`AlertStore.put_targets`) and then:

- gives a target with no source of the type `error` with the engine's copy, never OK;
- removes a leaving target that holds nothing in a tool at once, and hands a leaving or changed tool target to `ToolSync`;
- purges a deleted rule when its last target is gone.

Reconciles of one rule never overlap (a lock per rule). `reconcile_dashboard` keeps the rules of a dashboard's panels in step with its document, and runs again at every start (`reconcile_all`), so a crash between the dashboard write and the rule writes converges. Contact points, links and projects changing also reconcile what they affect.

### The alert object of the dashboard document

A panel's `alert` (`null` by default) is part of the document, so the document stays at `schemaVersion: 1`: it was reserved and refused before, and every older document has `null`. Only `timeseries`, `stat`, `gauge` and `bar` panels may have one.

| Field | Type | Default | Rule |
| --- | --- | --- | --- |
| `name` | text | required | 1 to 120 characters, no line breaks. |
| `query` | text | required | The `ref` of one of the panel's queries. A Loki query must be a metric query. Its variables must have defaults (see below). |
| `of` | `each` or `total` | `each` | `total` adds the series up before comparing. |
| `op` | `above` or `below` | required | |
| `threshold` | number | required | Finite. |
| `for` | duration | `5m` | `0s` to `24h`, like `5m`. |
| `every` | `30s`, `1m` or `5m` | `1m` | |
| `severity` | `critical`, `warning` or `info` | `warning` | |
| `message` | text | `""` | At most 500 characters; `{{label}}` and `{{value}}`. |
| `notify` | list of contact point ids | `[]` | At most 10, each once. |
| `engine` | `omnikrux` or `tool` | `omnikrux` | |
| `channel` | `{receiver, labels}` or `null` | `null` | Only with `engine: "tool"`; at most 10 labels. |

Unknown keys are refused. The problems' copy is in `dashboards/schema.py` and the same words in `schema.ts`; both walkers are checked by shared case files in `backend/tests/monitoring/`: `dashboard_schema_cases.json` (the alert cases join the existing ones), `alert_expr_cases.json` (the query text) and `alert_message_cases.json` (message templates). A change to a rule starts with a case. A dashboard save, create or restore reconciles the panel rules and answers with `alert_changes` (what that did in the tools); a delete leaves the rules as page rules (`origin: page`); a copy never copies an alert. Deleting a contact point saves each dashboard that names it again without it.

### The rule expression rules

`rule_expr.py` is a port of the browser's `interpolate` (`frontend/src/monitoring/dashboards/interpolate.ts`), with the same quote-context scan (comments, `"`, `'` and backtick contexts, a lone `\r`), the same refusals and the same words, so the browser and the server refuse the same documents. An alert has nobody to choose values, so:

- each variable takes its **default** (a variable with none is refused, naming it); a multi-value default is placed as `a|b` inside double quotes only, and an unquoted multi-value is refused with "Put $x inside double quotes in the query.";
- `$__interval` is the alert's `every`;
- `$__rate_interval` is `max(4 × every, 240 s)`, the same rule as a chart's (`RATE_INTERVAL_FLOOR = 240` in `rule_expr.py` and in `interpolate.ts`; the TypeScript side imports it), so a panel's chart and its alert read the same query, and a rate keeps enough samples at a one-minute scrape;
- `$__range` is refused for an alert;
- a page rule and a dry run take raw text through the same step without a document: any other `$name` is refused ("Uses $name, which isn't a variable here. Write the value into the query."), and the stored `expr` is the substituted text.

A rule's check is `eval_expr(expr, of)` (the query, or `sum(query)` for `total`). A tool's rule text is `condition_expr`: the same wrapped in the comparison as written (`(vector(1)) > 0`); only when the query ends inside a `#` comment does a line feed close it, so the comment can't swallow the bracket. Texts stored with the older line feed compare equal (`same_query_text`), so they are not rewritten. A Loki query that returns log lines (it starts with `{`) is refused with an example of a metric query.

### The engine

`AlertEngine.start()` runs a loop that ticks once a second (`TICK_SECONDS`). A tick starts a check of every due target, at most eight at once (never the same target twice at once), and returns without waiting, so a slow source never holds up the others. A target's first check is spread by a hash of its id over its interval (`first_offset`), so targets made together don't all run in the same second. A check is bounded at 45 s (`CHECK_SECONDS`).

One check is an instant query of `eval_expr` through `run_query` with the target's project, so the project's filter is on every selector. The samples, labelled with the series' labels plus `alertname`, `severity`, `project` and `omnikrux_rule`, go to `evaluate.step`, which holds the state machine per series:

- a breaching new series is **pending** from now, or **firing** at once when `for` is 0; a pending one fires when it has been pending for `for`; one that stops breaching, or is gone, drops, and a firing one is **resolved**;
- the target is firing when any series fires, else pending when any is pending, else **no data** when no sample carries a value, else OK;
- `above` and `below` never breach on a missing or NaN value; infinities breach but are stored as no value.

Then the instances, the history, the target's state and its next check are written in one transaction, and the notifier is asked to tell. **A failed query is never OK:** the target becomes `unreachable` (the source can't be read) or `error` (the rule can't run as written) with the failure's words, and its instances stay as they were: nothing resolves. After three failures in a row (`CANT_CHECK_AFTER`) one "can't check" notice goes out, repeated every four hours while it lasts, and the first check that works sends "checking again". An answer cut at `MAX_SERIES` series is an `error` too.

**Restarts.** The instances are stored, so a restart picks up where it left off. A pending timer never counts time nobody checked: after a failure, or when the first check after a restart or a change of the rule (a pause and resume) comes more than two intervals after the last one, pending instances start over; a check that is merely late keeps them.

**Retention.** Once an hour (first one a minute after the start) the loop prunes history and delivery rows: history older than seven days, more than 500 rows per target or 20,000 in all; deliveries older than seven days and more than 5,000 in all; and silences that ended (or were expired) more than seven days ago.

**The state of rules that run in a tool** is read by `ToolStateReader.refresh` every 30 s in the same loop: Prometheus at `/api/v1/rules?type=alert`, Loki at `/prometheus/api/v1/rules`, each source once per refresh, all at once and bounded. Each target's own group (`omnikrux-<target id>`) carries its state; only the rule and alerts labelled with the target's rule and project are taken. A group the tool doesn't hold is `waiting` for ten minutes after the rule was applied, then `error`; a source that can't be read is `unreachable` and leaves the instances as they were; a linked Alertmanager marks the instances it silences. History records `firing` and `resolved` for what it sees; **nothing is notified from here: the tool's Alertmanager does that.**

**`OMNIKRUX_ALERT_ENGINE`** (`Settings.alert_engine`, default true): when false, the engine is built but never starts, and neither does anything else that would run in its loop, the tool state reader included. Rules that run in a tool keep running in the tool, and the Alerts page says so in its engine note. Tests drive `tick(now)` and `ToolStateReader.refresh(now)` directly and run no loop; `monitoring_app` turns the engine off.

### The notifier

`Notifier.notify` builds at most one `Notice` per check of a target and sends it to each contact point of the rule (grouped per rule and check). A notice holds the instances that are newly firing (or firing and never told: a delivery that failed everywhere, or a silence that ended), those still firing whose last notice is older than `REPEAT_SECONDS` (4 h), and the resolved ones somebody was told about. Instances an active silence matches are left out and marked `silenced` (which forgets when they were told, so they are told again when the silence ends while they still fire); nothing is sent when nothing is left. An instance's `last_notified_at` moves only once its notice reached at least one contact point.

Deliveries run in the background, at most four at once, through `senders.deliver`: three attempts after 0, 5 and 30 seconds (`RETRY_DELAYS`), each bounded at 10 seconds. A delivery that failed is recorded with copy that carries no secret. Each sender builds its own payload from the `Notice`:

| Type | Payload |
| --- | --- |
| Webhook | JSON `{version: "1", status, rule, project, severity, summary, alerts: [{labels, value, starts_at, ends_at, message}], sent_at}`; `status` is `firing`, `resolved`, `cant_check`, `checking_again` or `test`. An optional `Authorization: Bearer` header. |
| Slack | `{text, blocks}`: a title section (`*[Firing] Rule*` and the summary), a section of up to ten instance lines, and a context line. Text is escaped for `&`, `<` and `>`. |
| Teams | An Adaptive Card message (`attachments` with `application/vnd.microsoft.card.adaptive`, version 1.4): a bold title and a text block per line. |
| PagerDuty | Events API v2: `routing_key`, `event_action` (`trigger`; `resolve` for resolved and checking-again; a test sends a trigger then a resolve), `dedup_key` (per target and kind) and a `payload` with `summary`, `source`, `severity` and `custom_details`. |
| Email | A plain-text message through `smtplib` in a thread. Subject `[Firing] Rule` (and so on), a body with the summary, up to ten instance lines and "Sent by OmniKrux." |

Every HTTP contact point uses one `aiohttp` session without cookies or environment proxies, never follows redirects and verifies TLS with the default trust store.

### Secrets, and `export_receivers`

A contact point's settings are plain JSON; its secrets (a webhook address, bearer token, password, routing key) are one `SecretBox`-encrypted object, decrypted only inside the backend. The API never returns a secret: it returns `secrets_set`, the names of the ones that are set. A webhook address keeps its host in `settings.url_host`, for display. Every failure is mapped by its type to copy that names the contact point and never carries an address, a path, a token or a password; a receiver's own words reach that copy only after `scrub`, which replaces every secret value (and long path and query pieces of an address, as they look encoded or decoded) with `•••`. Nothing logs a secret: logs carry the contact point's id, its type and the copy. A saved secret is dropped when what it belongs to changes (a PagerDuty routing key when its events address changes, a webhook token when its address does).

`contact_points/export.py` is the **one** place a secret leaves OmniKrux: `export_receivers(services, alertmanager_source_id=..., contact_point_ids=...)` returns the contact points with their secrets for an Alertmanager that OmniKrux installed itself (`installed_by_omnikrux`), so the installer can write them into its receivers. Any other source raises `SecretRuleRefused`, checked before a contact point is read. No route calls it yet.

### Rules that run in a tool

**`PrometheusRule`** (`tool/prometheus_rule.py`). The server builds every object itself (`desired_object`); nothing the browser sends reaches the cluster. A review is a server-built plan made by `make_plan` in `omnikrux/actions/pipeline.py`, the function `plan_action` was split into. It takes the app state, the actor, the action, a handler, the target and the parameters, and still calls `_authorize`, so the pipeline's rules hold: a delete on a production cluster asks for the name, and the production warning shows. The action is `create` (no object yet), `edit` or `delete`; the handler, `PrometheusRuleAction`, is **not in `ACTIONS`**, so the browser can never ask for it (`ActionName`, what `POST /api/actions/plan` takes, is unchanged). The plan applies through the same `POST /api/actions/{plan_id}/apply`, audit first.

- **Placement and name.** The object is named once, when the target has none (`omnikrux-<slug>-<hash of the target id>`); afterwards `tool_object` names it, so renaming a rule never makes a second object. It goes into the namespace of the Prometheus custom resource that runs the source, and is labelled to meet that resource's `ruleSelector` (`kube-prometheus-stack` uses `release: <name>`), plus `app.kubernetes.io/managed-by: omnikrux` and `omnikrux.io/target: <target id>`. Its one group is `omnikrux-<target id>`, at the rule's interval, with one alert whose labels are the channel's labels, then `severity`, `omnikrux_rule` and `omnikrux_project` (OmniKrux's own labels win).
- **Which Prometheus runs a source.** One helper, `serving_prometheus` in `sources/prometheus_operator.py`, answers it for both the capability check (`PrometheusConnector.alerting`, what the rule form offers) and the review's `plan()`, so they never disagree: the Service's selector names the resource through the Operator's pod labels (`operator.prometheus.io/name` or `prometheus`), or the whole selector fits the Operator pod labels (plus `spec.podMetadata.labels`) of exactly one resource in the Service's namespace. Nothing else counts, not even "the only resource in the namespace": a plain chart's `prometheus-server` next to an Operator one is "isn't run by the Prometheus Operator", and its rules run in OmniKrux (a target already in Prometheus moves back, and its `tool_copy` offers removing the object left behind). The capability check also reads the resource's `ruleSelector` and `ruleNamespaceSelector` (`rule_labels`), so an unmeetable selector is said before saving; a cluster that refuses the login (403) says permissions are missing rather than "Try again".
- **Blocked copy.** When the selector can't be met (an empty `ruleSelector`, an expression OmniKrux can't satisfy, a namespace the Prometheus doesn't read) or the source isn't reached through a cluster, the plan says why in `blocked` and the rule runs in OmniKrux instead ("Run this rule in OmniKrux instead."). An object that exists but wasn't made by OmniKrux for this rule is never changed or deleted.
- **Stale review.** An apply reads the rule again first: when what OmniKrux would write now differs from what was reviewed, it is refused with "This rule changed since you reviewed it. Review it again." A write whose outcome isn't known (the cluster didn't answer) still records the object on the target, so it is never forgotten.

**Loki ruler** (`tool/loki_ruler.py`). OmniKrux writes and removes rules itself, at once, with no review step (a Loki ruler is an outside tool, not a cluster), and writes an audit record before each change ("no audit, no change": if the record can't be written, nothing is sent and the target reads failed). Each target is one group in the ruler's namespace `omnikrux`, named `omnikrux-<target id>`. The ruler's API is Loki's `/loki/api/v1/rules`. A write is "in sync" only while the rule and target are still what was written; a write whose outcome isn't known is recorded as possibly written, so a later removal never forgets it; a removal answered with 404 counts as done. **The ruler needs a writable rule store.** Loki's `local` store is read-only through the API (a write answers 500, a delete "unsupported in rule local store"), so on a Loki without a writable store the write is refused, and the target reads "Not applied" with why.

### The dry run

`POST /alerts/dry-run` takes the scope, the source, the query, the condition (`of`, `op`, `threshold`, `for`, `every`), a `window_seconds` and optionally `candidates` and `suggest`. It reads one range query per project of the scope through `run_query` with the project's id (so the filter is on every selector), replays the condition on what came back and answers how many times it would have fired, when, whether it is firing now, and per project. It stores nothing, tells nobody and writes no audit record. A project whose query fails says so in its own `error` and counts nothing. It is also the API for the recommendation: the frontend's `calmerThreshold` rule (registered in `AlertTab.tsx` with `registerRecommendationRule`) asks for `suggest` and shows "That's often. At X it would have fired ..." when the replay fired three times or more over complete data; `RecommendationContext.alert` is set from it.

### Tests and fakes

The fakes are in `backend/tests/monitoring/fakes.py` (`FakePrometheus` with a rules API, `FakeLoki` with a ruler store, `FakeAlertmanager` with silences and alerts), `fake_receivers.py` (`FakeWebhookReceiver`, `FakeSmtp`), `tests/fakekube.py` (a generic POST, and a `PrometheusRule` kind with the Operator's `Prometheus` custom resource) and `alert_env.py` (a project on the fake Prometheus, a contact point on the fake receiver and an engine driven by `tick(now)`; times are fixed and the notifier waits nothing between retries). Frontend tests use `frontend/src/monitoring/test/`.

**To add a contact point type:** add it to `ContactPointType`, `SETTING_KEYS`, `SECRET_KEYS`, `REQUIRED_SECRET`, `TYPE_LABELS` and its checks in `contact_points/types.py`; build its payload and add a sender in `senders.py` (map every failure to copy that names the contact point and carries no secret); add it to the frontend's type in `alerts/api.ts` and its fields in `contacts/ContactPointForm.tsx`; and add a case to `test_senders.py` and `test_contact_points.py`.

**To add a tool engine** (another place a rule can run): add its kind to `ToolKind`, implement `ToolSync.after_change` in `tool/<name>.py` (writing or reviewing at once, auditing before each change), teach `ToolEngines` and `CapabilityCache` when a source can run rules (and the reason when it can't), add its state to `ToolStateReader`, give its target a place in the delete review (`cluster_removals` or `loki_removals`) and the frontend's `whereLabel`.

### Alerts on a kind cluster

`backend/tests/e2e/test_monitoring_kind.py` also checks alerts against the tools below, and `backend/tests/monitoring/test_mailpit.py` checks real mail. They use the marker `kind` and `mailpit` (see [Testing](testing.md#markers)).

- `test_tool_rule_round_trip_on_kind` makes a project over the operator's Prometheus and Alertmanager, a rule `vector(1)` above 0 that runs in the tool (channel `live-check`, labels `team="omnikrux-live"`), syncs and applies its review, finds the `PrometheusRule` with the label `release=kps`, waits for the target to read `firing` (from Prometheus's rules API) and for Alertmanager's webhook to reach the test's receiver, then deletes the rule through its reviews and finds the object gone.
- `test_omnikrux_engine_on_kind` runs `count(up)` above 0 every 30 s in OmniKrux with a webhook contact point to the test's receiver, waits for one `firing`, silences it (nothing more is sent), expires the silence (it is told again), changes the threshold to resolve and waits for one `resolved`.
- `test_alertmanager_silence_on_kind` creates a silence in the cluster's Alertmanager through the API, finds it in `/api/v2/silences` and expires it.
- `test_loki_ruler_on_kind` makes a rule on `sum(count_over_time({job="omnikrux-live-check"}[5m]))` that runs in the tool, finds its group in the ruler, waits for the target to read `ok` or `firing` (never `error`) and removes it. It skips when the ruler isn't on.
- `test_email_reaches_mailpit` adds an email contact point for `127.0.0.1:1025` (security `none`), presses **Send a test** and finds one message with the subject "OmniKrux test message" in Mailpit's API (it empties that inbox first).

The tests that need OmniKrux's engine build their own app with `alert_engine=True`. The kind tests skip with "The Prometheus Operator and Alertmanager aren't installed in the monitoring namespace (see docs/guide/developer/monitoring.md)." when the Services below are missing, and the Mailpit test with "Mailpit isn't running on 127.0.0.1:1025 (see docs/guide/developer/monitoring.md)." Each test removes what it made through the API, reviews included.

**The receiver.** Alertmanager runs inside the kind cluster, which on Docker Desktop is inside a VM: it reaches this machine as `host.docker.internal`, and a socket bound to `127.0.0.1` on the host is not reachable from there. The tests start their own webhook receiver on **`0.0.0.0:9911`** for the length of a test and stop it afterwards (anything on your network can post to it meanwhile; it keeps only what it was sent). Port 9911 must be free, or the tests skip. To watch deliveries by hand, `python -m tests.monitoring.webhook_receiver --port 9911` prints one line per request (it listens on 127.0.0.1 unless you pass `--host`, and prints a note when you do).

**The tools.** Install them any way you like (Helm or Argo CD) in the namespace `monitoring`, next to the Prometheus and Loki described under [The kind tests](#the-kind-tests):

| Tool | Chart | Pinned version | Service |
| --- | --- | --- | --- |
| Prometheus Operator, Prometheus and Alertmanager | `prometheus-community/kube-prometheus-stack` | 93.1.1 (operator v0.95.1), release name `kps` | `kps-kube-prometheus-stack-prometheus` (9090) and `kps-kube-prometheus-stack-alertmanager` (9093) |
| Mailpit | the `axllent/mailpit` image | v1.33.1 | `127.0.0.1:1025` (SMTP) and `127.0.0.1:8025` (API), on the host |

The release must be named `kps`: the Prometheus Operator's rule selector is `release=kps`, and the test looks for that label. Values (small; no Grafana, kube-state-metrics or node-exporter, which the Prometheus of [The kind tests](#the-kind-tests) already runs, so there is no clash on the node-exporter's host port; no default rules; Alertmanager routes `team="omnikrux-live"` to the test's receiver):

```yaml
grafana: {enabled: false}
kubeStateMetrics: {enabled: false}
nodeExporter: {enabled: false}
defaultRules: {create: false}
kubeControllerManager: {enabled: false}
kubeScheduler: {enabled: false}
kubeEtcd: {enabled: false}
kubeProxy: {enabled: false}
prometheus:
  prometheusSpec:
    retention: 6h
    evaluationInterval: 30s
    resources: {requests: {cpu: 50m, memory: 256Mi}, limits: {memory: 512Mi}}
alertmanager:
  alertmanagerSpec:
    resources: {requests: {cpu: 10m, memory: 32Mi}, limits: {memory: 128Mi}}
  config:
    route:
      receiver: "null"
      routes:
        - {receiver: live-check, matchers: ['team="omnikrux-live"']}
    receivers:
      - name: "null"
      - name: live-check
        webhook_configs: [{url: "http://host.docker.internal:9911/alertmanager"}]
```

With Helm: `helm upgrade --install kps prometheus-community/kube-prometheus-stack -n monitoring --version 93.1.1 -f kps-values.yaml --wait`.

**The Loki ruler.** Turn the ruler on in the Loki values of [The kind tests](#the-kind-tests), with a **writable rule store**. Loki's `local` rule store is read-only through the API (a write answers 500 and a delete "unsupported in rule local store"), so use the object-store backend on the scratch volume:

```yaml
loki:
  rulerConfig:
    rule_path: /tmp/rules
    alertmanager_url: "http://kps-kube-prometheus-stack-alertmanager.monitoring:9093"
    enable_api: true
  structuredConfig:
    storage_config:
      use_thanos_objstore: true
      object_store: {filesystem: {dir: /var/loki/chunks}}
    ruler_storage: {backend: filesystem, filesystem: {dir: /var/loki/rules}}
```

Add these to the `loki:` block of those values and upgrade the release (or sync its Application). Loki restarts, and its pushed log lines go with it, so [push them again](#pushing-the-log-lines). Without the ruler the Loki test skips. A ruler that holds no rule yet answers a list of rules with 404 "no rule groups found"; OmniKrux counts that as on.

**Mailpit.** `docker run -d --name omnikrux-mailpit -p 127.0.0.1:1025:1025 -p 127.0.0.1:8025:8025 axllent/mailpit:v1.33.1`. The gate's `-m "not kind and not cloud_live"` doesn't exclude `mailpit`, so while Mailpit runs on your machine the Mailpit test runs in the gate too (it mails only 127.0.0.1); without Mailpit it skips.

**Log lines.** The Loki ruler test reads `{job="omnikrux-live-check"}`; the three `omnikrux-live-check` lines the kind tests already need fit. Either state it ends in (`ok` or `firing`) passes; only `error` fails it.

Run them from `backend`:

```bash
python -m uv run --frozen pytest -q -m kind tests/e2e/test_monitoring_kind.py
python -m uv run --frozen pytest -q tests/monitoring/test_mailpit.py
```

The first takes about four minutes (Prometheus loads rules on a schedule, and Alertmanager waits before it sends).

## Installing the tools

OmniKrux installs Prometheus, Alertmanager, node-exporter and kube-state-metrics (one release of kube-prometheus-stack), and Loki and Grafana Alloy (two releases), into a Kubernetes cluster with a Helm and chart archives pinned in the image. For Docker hosts and servers it only writes files. Every change it makes in a cluster is a server-built plan through the action pipeline (review, confirm, audit, apply), and it never rolls back on its own. The user guide's [Installing the tools](../user/monitoring.md#installing-the-tools) says what users see.

### Code layout and routes

Backend, under `backend/omnikrux/monitoring/install/`:

| File | What it holds |
| --- | --- |
| `pins.py` | `HELM_VERSION`, `CHARTS` (`ChartPin`: version, app version, SHA-256, URL), and for the generators `IMAGES`, `CHART_IMAGE_VERSIONS` and `SERVER_BINARIES`. |
| `tools.py` | `ToolsCheck`: is the pinned Helm there (`helm version`), and is each chart archive there byte for byte. Checked once, kept until `refresh()`. |
| `helm.py` | The only Helm argument builders (`template_args`, `upgrade_args`, `uninstall_args`, `show_crds_args`), the `HelmRunner` protocol, `SubprocessHelm`, and `helm_error_message` (Helm's words, scrubbed). |
| `kubeconfig.py` | `helm_kubeconfig`: the private kubeconfig one Helm call gets, and the sweep of leftover folders at startup. |
| `settings.py`, `values.py` | `InstallSettings` and its checks; the values per release (`values_for`), the Alloy config, `RELEASES` (what each release runs), `DATA_INSTANCES`, `AMC_NAME`. |
| `render.py` | `render` (`helm template` with our values, never a kubeconfig) and `chart_crds` (`helm show crds` of kube-prometheus-stack). |
| `facts.py` | What a review reads from the cluster: its version, the default storage class, the namespace, the Operator's CRDs, a Prometheus Operator OmniKrux didn't install, and Helm's release Secrets with OmniKrux's names (`decode_release`). |
| `action.py` | `InstallAction`: the install review (`make_plan`) and its apply, which starts the job. |
| `job.py`, `readiness.py`, `connect.py` | The install job: namespace, CRDs, one `helm upgrade --install` per release, waiting for each workload, connecting the sources. |
| `uninstall.py` | `UninstallAction` and the uninstall job. |
| `contacts.py` | `ContactSyncAction`: the `AlertmanagerConfig` and Secret for OmniKrux's contact points, and `contact_changes` for the rule and contact-point saves. |
| `status.py` | What the Monitoring tools page shows, read live. |
| `store.py` | `InstallStore`: one record per cluster (table `monitoring_installs`, migration `0010`). |
| `generate.py`, `probe.py` | The docker-compose file and the server script, and the probe of the addresses a user gives. |
| `api.py`, `messages.py` | The routes and every sentence they say. |

Routes, under `/api/monitoring/install`: `GET /tools`, `POST /plan` (the install review), `GET /clusters/{id}` (the live status), `POST /clusters/{id}/uninstall/plan`, `POST /clusters/{id}/contacts/sync` (a review, or `done` when nothing changed), `POST /generate` and `POST /probe`. Every plan is applied through the pipeline's `POST /api/actions/{plan_id}/apply`; install and uninstall apply as jobs (`GET /api/actions/jobs/{id}`, `POST …/cancel`). The browser can never ask for `install` or `uninstall` through `POST /api/actions/plan`: those handlers aren't in the pipeline's `ACTIONS`.

Frontend, under `frontend/src/monitoring/install/`: `api.ts` (the client and its keys), `ToolsPage.tsx` (Monitoring tools), `InstallReviewHost.tsx` and `useInstallReviews.ts` (the install, uninstall and contact-point reviews in the shared `ActionDialog`, one at a time with M4's tool review queue), `InstallSettingsPanel.tsx` and `UninstallOptions.tsx` (what goes in the dialog's `options` slot), `InstallProgress.tsx`, `GenerateTools.tsx` and `useToolsProbe.ts`. Setup, the project page and the Sources page link to them.

`monitoring_installs` holds, per cluster (unique `cluster_id`): the namespace, components, settings and chart versions, the state (`installing`, `installed`, `failed`, `cancelled`, `uninstalling`) and its message, the running job, the project the install was started from, the three source ids, and the contact points' last applied digest, time and message. Nothing in it is secret. At startup a record left `installing` or `uninstalling` is marked interrupted.

### The pins

The image and a developer machine must install with the same files:

- `pins.py` holds the versions and SHA-256 sums;
- the Dockerfile's `monitoring-tools` stage has the same values as ARGs (`HELM_VERSION`, `HELM_AMD64_SHA256`, `HELM_ARM64_SHA256`, `KPS_CHART_VERSION`, `KPS_CHART_SHA256`, `LOKI_CHART_VERSION`, …), downloads Helm and the three archives, checks all four with one `sha256sum --strict -c -`, and the final stage copies them to `/usr/local/bin/helm` and `/app/charts` and sets `OMNIKRUX_HELM_BINARY` and `OMNIKRUX_CHARTS_DIR` to them;
- `scripts/dev-monitoring-tools.sh` reads the chart pins from those ARGs and puts Helm for your machine and the archives in `.tools/` (ignored), checking each against its sum (a mismatch deletes the file and stops). It prints the two variables to export.

`tests/monitoring/test_install_pins.py` keeps `pins.py`, the Dockerfile and the script equal. Without the variables, OmniKrux looks for `helm` on `PATH` and says installing isn't available.

### Bumping a chart or Helm version

1. Read the new versions and their sums from the official files, in a scratch folder outside the repository:

   ```bash
   helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
   helm repo add grafana https://grafana.github.io/helm-charts
   helm repo update
   helm search repo prometheus-community/kube-prometheus-stack --versions | head -3
   helm search repo grafana/loki --versions | head -3
   helm search repo grafana/alloy --versions | head -3
   helm pull prometheus-community/kube-prometheus-stack --version <V>   # and loki, alloy
   sha256sum kube-prometheus-stack-<V>.tgz loki-<V>.tgz alloy-<V>.tgz
   helm show chart kube-prometheus-stack-<V>.tgz | grep -E '^(appVersion|kubeVersion|deprecated)'
   curl -fsSL https://prometheus-community.github.io/helm-charts/index.yaml -o idx-pc.yaml
   curl -fsSL https://grafana.github.io/helm-charts/index.yaml -o idx-gr.yaml
   python -c "import sys,yaml; e=[x for x in yaml.safe_load(open(sys.argv[1]))['entries'][sys.argv[2]] if x['version']==sys.argv[3]][0]; print(e['urls'][0], e.get('digest'))" idx-pc.yaml kube-prometheus-stack <V>
   curl -fsSLO https://get.helm.sh/helm-v<H>-linux-amd64.tar.gz.sha256sum   # and -linux-arm64, and your own machine's build
   ```

   Each archive's SHA-256 must equal the index `digest`; Helm's sums come from the release's `.sha256sum` files. Never write a sum you didn't compute or read from the official file. A chart marked `deprecated: true` is not a candidate.
2. For the generators, read the versions the new charts deploy (`helm show values <archive> | grep -A3 -E '^\s+image:'` and each chart's `appVersion`) and the server binaries' sums from their releases (`curl -fsSL <release>/sha256sums.txt | grep linux-amd64` for Prometheus, Alertmanager and node_exporter; `SHA256SUMS` for Loki and Alloy).
3. Change the Dockerfile ARGs (and their comments naming where each value was read) and `pins.py` together: `CHARTS`, `HELM_VERSION`, `IMAGES`, `CHART_IMAGE_VERSIONS`, `SERVER_BINARIES`. For your own machine's Helm, update `HELM_DEV_VERSION` and its `HELM_DEV_SHA256_<os>_<arch>` in the script.
4. Run `bash scripts/dev-monitoring-tools.sh`, then from `backend` `python -m uv run --frozen pytest -q -m helm tests/monitoring` and the unit tests. The `helm` tests render each chart with our values and fail when a release's workload or Service name changes, a CRD the app needs is missing, or Loki's retention settings move.
5. Read each chart's upgrade notes for the versions you skip.
6. On kind, install with the previous image, then start the new one and use **Update to the shipped versions…** (`test_monitoring_install_kind.py` covers a fresh install, an update and a reinstall).
7. Commit as `build: bump the monitoring charts to …`.

### The Helm runner

`SubprocessHelm` runs the pinned binary with an environment that holds nothing of OmniKrux's (no `OMNIKRUX_*`), a private `HELM_*` cache and config folder per call, and `KUBECONFIG` naming that call's kubeconfig. Output is capped (4 MiB, 32 MiB for `show crds`, whose CRDs are large); a call past its time limit or cancelled is terminated and killed after 20 seconds. On Windows a terminate ends Helm at once.

A Helm stopped before it records how its change ended (killed after the grace, a terminate on Windows, or OmniKrux stopping) leaves the release `pending-install` or `pending-upgrade`, and Helm refuses any further change to it ("another operation is in progress"). With no OmniKrux job running there, the install review blocks on such a release of OmniKrux's and points to uninstalling (Helm uninstalls a pending release); OmniKrux never rewrites Helm's records.

There is no `--wait`, `--atomic` or rollback. Helm returns once it has applied the objects (and run the charts' hooks); the job then waits for each workload itself (`readiness.py`: rolled out and ready as `kubectl rollout status` judges it, 10 minutes at most), so progress can name what holds it up and a cancel stops between steps. A failed install is left as Helm left it, and the next install upgrades from there.

### The kubeconfig for Helm

Helm never gets OmniKrux's kubeconfig. `helm_kubeconfig` builds one from the connection OmniKrux already uses (`ClusterConnections.configuration`, so a cloud login or an exec plugin becomes a plain token), writes it into a private temporary folder (`omnikrux-helm-…`), and removes the folder when the call ends, on success, failure or cancel. Folders left by a crash are swept at startup. Credentials are never in Helm's arguments or environment values, and Helm's output is scrubbed of the token, the client key and (for cloud clusters) the server address before it reaches a message or a log.

### The handlers and the jobs

The three changes are handlers on the shared `make_plan`, like M4's `PrometheusRuleAction`:

- **`InstallAction`** (kind `namespaces`, action `install`). Planning reads the facts, renders each release with `render` (so a chart that refuses the cluster blocks the review in its own words), reads the CRDs from `chart_crds`, and blocks on a foreign Prometheus Operator, a foreign release with our name, another namespace already used, a running job, a release of OmniKrux's that Helm left `pending-*`, or settings that would change the volume claim of the installed Loki StatefulSet (`facts.loki_volume`; Kubernetes refuses that, so Helm would fail half way). The plan's state holds what the apply checks again (settings, chart sums, each release's revision, the CRDs, a digest of the values); anything changed answers "Review it again". The apply starts the job: the namespace, the CRDs (POST or PUT, so no last-applied annotation), `helm upgrade --install` for each release in order (metrics, Loki, Alloy), waiting, then `connect_installed`. After the CRD step and at the end it forgets the cached kind catalog and the sources' capability and health caches, so a PrometheusRule or AlertmanagerConfig review right after an install doesn't read "not served".
- **`UninstallAction`** (action `uninstall`, destructive: the review opens on Cancel). Blocked while rules run in the installed tools. The job removes the releases (Alloy, Loki, then metrics, and before metrics the Operator's Prometheus and Alertmanager resources, while the Operator still runs to finish them), waits for what each ran to stop, removes the metrics chart's hook-made Secret `omnikrux-metrics-admission` (by exact name and uid; Helm doesn't own it), removes the `AlertmanagerConfig` and Secret when they carry `app.kubernetes.io/managed-by: omnikrux`, deletes the data volumes when asked (PersistentVolumeClaims matched by `app.kubernetes.io/instance` in `DATA_INSTANCES`), removes the sources (audited) and the record. The namespace and the CRDs stay.
- **`ContactSyncAction`** (kind `alertmanagerconfigs.monitoring.coreos.com`, `create`, `edit` or `delete`), see below.

One job runs per cluster (the record says which); a cancel stops Helm and finishes the record and the audit entry. Typed confirmation follows the pipeline: on a production cluster install and uninstall ask for the namespace name.

### Release and object names

| Release | Chart | Workloads | Services |
| --- | --- | --- | --- |
| `omnikrux-metrics` | kube-prometheus-stack | Deployments `omnikrux-metrics-operator`, `omnikrux-metrics-kube-state-metrics`; DaemonSet `omnikrux-metrics-prometheus-node-exporter`; StatefulSets `prometheus-omnikrux-metrics-prometheus` and `alertmanager-omnikrux-metrics-alertmanager` (made by the Operator) | `omnikrux-metrics-prometheus` 9090, `omnikrux-metrics-alertmanager` 9093 |
| `omnikrux-loki` | loki | StatefulSet `omnikrux-loki` | `omnikrux-loki` 3100 |
| `omnikrux-alloy` | alloy | Deployment `omnikrux-alloy` | — |

They come from each release's `fullnameOverride` and live in `values.RELEASES`; readiness, status, connect and uninstall read them from there. Each release's values carry a top-level `omnikrux.managedBy: omnikrux` that no chart reads: Helm stores it in the release, and `decode_release` reads it back from the release Secret (`sh.helm.release.v1.<name>.v<revision>`: the API's base64, Helm's base64, gzip, JSON) to tell OmniKrux's releases from others. A chart change that renames something is caught by the `helm` tests (`test_install_charts_helm.py`), and a change in how Helm stores releases by the kind install test.

### The AlertmanagerConfig and the secret rule

OmniKrux's Alertmanager selects `AlertmanagerConfig`s labelled `app.kubernetes.io/managed-by: omnikrux` in its own namespace, with `alertmanagerConfigMatcherStrategy: None`, so the routes see every alert. `desired_contacts` builds one `AlertmanagerConfig` (`monitoring.coreos.com/v1alpha1`, name `omnikrux-contact-points`): a route to the `omnikrux-none` receiver with a child route per rule and contact point, matching `omnikrux_rule` (the label every rule OmniKrux writes carries) and `continue: true`, grouped by `alertname`, `omnikrux_rule` and `omnikrux_project`; and one receiver per contact point, whose address, key or password is a reference into the Secret `omnikrux-contact-points`.

The values come only from M4's `export_receivers`, which refuses (`SecretRuleRefused`) any Alertmanager source not marked installed by OmniKrux. They exist only while the Secret body and the digest are built: the plan, its diff and the audit show the `AlertmanagerConfig` alone, and the record keeps a SHA-256 digest of the whole configuration. The apply builds it again and refuses when the digest differs. `contact_changes` runs inside rule and contact-point saves and never raises: a problem is stored as the contacts' message.

### The generators

`generate.py` writes a `docker-compose.yml` (dictionaries dumped as YAML, the images from `IMAGES`, configs inline, never the Docker socket) or `omnikrux-monitoring.sh` (fixed text with validated, shell-quoted values; it downloads each binary in `SERVER_BINARIES`, checks it with `sha256sum -c` before installing anything, and installs systemd units). Tests check the compose file with `docker compose config` (marker `compose`) and the script with `bash -n`, and that every Alloy config has one attribute per line. Neither file is started by the tests.

### Tests and fakes

- `tests/monitoring/fake_helm.py`: `FakeHelm` records each call and answers from a script (`script["upgrade"]` and friends), `AvailableTools` says the pinned tools are there, `pinned_tools()` finds `.tools/` for the `helm` tests.
- `tests/monitoring/install_env.py`: plan and apply through the API, wait for a job, Helm release records and workloads on the fake cluster (`prepare_install`, `helm_writes_releases`, `helm_uninstall_removes`, `mark_all_ready`), and the `installed_cluster` fixture's pieces.
- `tests/fakekube.py`: `storage_class`, `helm_release_secret`, `prometheus_operator_deployment`, and generic objects in any served kind.
- Markers: `helm` (the pinned Helm and charts from `scripts/dev-monitoring-tools.sh`), `compose` (Docker with `docker compose`), `kind`. See [Testing](testing.md#markers).

### The install on kind

`backend/tests/e2e/test_monitoring_install_kind.py` installs on a second kind cluster, `omnikrux-install` (or `OMNIKRUX_KIND_INSTALL_CLUSTER`), so the Argo-managed tools in `omnikrux-dev` that the other kind tests use stay as they are. The test starts OmniKrux on `omnikrux-dev`'s kubeconfig and adds the second cluster through `POST /api/clusters/kubeconfig`, as Settings → Import kubeconfig does, so it also proves an install touches only the cluster it names; each test ends by checking that `omnikrux-dev` has no OmniKrux release and its Argo apps are still Synced and Healthy. In order, on one app:

- `test_install_review_apply_and_connect`: a review with small settings, the job, three releases `deployed` and every workload ready, Helm 4's release Secrets decoded, three sources, the Operator's resources labelled with the release, kube-state-metrics and node-exporter scraped, Alloy shipping `{namespace="kube-system"}` lines, and Loki's retention settings live. On a cluster a previous run left installed, it first checks that the review refuses a different Loki volume size, then keeps the installed size.
- `test_install_again_waits_for_the_new_statefulsets`: an update that changes Prometheus' memory request ends only when the Operator's new StatefulSet is rolled out.
- `test_contact_sync_routes_a_tool_rule_to_the_webhook`: a webhook contact point at the test's own receiver on port 9911 (kind reaches it as `host.docker.internal`), a `vector(1)` rule in the tool, its PrometheusRule review, then the contact-point review; the installed Alertmanager posts the alert with `omnikrux_rule`, the address never reaches Audit, and removing the rule removes the `AlertmanagerConfig`.
- `test_uninstall_then_install_again`: uninstall deleting the data (no release, source or volume left, the namespace and CRDs kept), an install cancelled once Helm has recorded the release (when that leaves it `pending-install`, as a terminate on Windows does, the review must block and an uninstall clears it), and an install with the defaults, which stays.

It needs the pinned Helm and charts (`OMNIKRUX_HELM_BINARY` and `OMNIKRUX_CHARTS_DIR`, or `.tools/`), and port 9911 free. The first install pulls about 1 to 1.5 GB of images into the cluster.

## Import and export

Dashboards, projects and groups leave OmniKrux as an export file, and dashboards come in from an export file, a pasted document, a Grafana dashboard file or a Grafana itself. Everything lives in `backend/omnikrux/monitoring/transfer/`; the user guide's [Export and import](../user/monitoring.md#export-and-import) says what users see.

### Code layout and routes

| Path | What it holds |
| --- | --- |
| `types.py` | The shared shapes: `ConvertedDashboard`, `AlertDraft`, `SkippedItem`, `SourceRefFound`, `Identity`, `TransferError` and the words of refusals. |
| `envelope.py`, `export.py` | The export file: writing it, and reading it back with exact paths for every problem. |
| `detect.py` | Reading pasted or uploaded text (10 MB limit) and telling what kind of file it is. |
| `grafana/` | The Grafana converter (below). |
| `alerts.py` | `alert_from_draft`, `draft_from_alert`, and the import and export of a panel alert. |
| `mapping.py` | The source mapping: the suggestion offered for each source reference and the document once mapped. |
| `importing.py` | `POST /import/preview` and `POST /import/commit`. |
| `update.py` | The origin route and Update from source. |
| `origins.py`, `grafana_store.py` | The tables behind them. |
| `grafana_client.py` | Reading a Grafana. |
| `api.py` | `POST /export` and the Grafana connection routes. |

Routes under `/api/monitoring`: `POST /export`; `GET` and `POST /grafana`, `PATCH` and `DELETE /grafana/{id}`, `POST /grafana/test` and `POST /grafana/{id}/test`, `GET /grafana/{id}/dashboards` and `POST /grafana/dashboards` (a connection as entered, not stored); `POST /import/preview` and `POST /import/commit`; `GET /dashboards/{id}/origin`, `POST /dashboards/{id}/update-from-source/preview` and `POST /dashboards/{id}/update-from-source`. Request bodies are read by the handler itself (`read_body`), so a bad body answers in plain words (`invalid_input`) and never echoes what was sent. Frontend code is in `frontend/src/monitoring/transfer/`, and the setup's step 3 in `frontend/src/monitoring/setup/`.

### Tables

Migration `0011` (`0011_monitoring_transfer.py`) adds two tables:

- `monitoring_grafana`: a Grafana connection (name, `reach` of `url` or `cluster`, the address or the cluster, namespace, service, port and scheme, a path prefix, `auth_type`, an optional user name and the encrypted secret). A name is unique. The secret is encrypted with the same secret box as a source's.
- `monitoring_dashboard_origins`: one row per imported dashboard (`dashboard_id` is the key): where it came from (`kind` and `via`, the label shown to the user, the Grafana connection, uid and dashboard version, or the export id), the source mapping the import used, which source panel became which panel (`panels`), a digest of what was imported, and when and at which version it was imported and last updated. The row is deleted with its dashboard in the same transaction (`DashboardStore.delete` and `delete_owned`); removing a Grafana connection only clears `grafana_id`.

### The export envelope, format 1

An export is one JSON object:

| Field | Meaning |
| --- | --- |
| `omnikrux` | The literal `"monitoring-export"`. |
| `formatVersion` | `1`. |
| `kind` | `dashboard`, `project` or `group`. |
| `exportedAt` | UTC time as `YYYY-MM-DDTHH:MM:SSZ`. |
| `owner` | `{kind, name}` of the project or group the dashboards belonged to. |
| `project` | For a project: `name`, `kind`, `cluster` (a name) and `links` (a source key and its filter). |
| `group` | For a group: `name` and `projects` (names). |
| `sources` | The project's sources (for a dashboard export, the sources it uses): `key` (`src-1`, `src-2`, …), `type` (`prometheus`, `loki` or `alertmanager`; an Alertmanager is listed but never read by a query, so a query naming it is read as naming an unlisted source), `name`, `reach`, `url` or `cluster` (name, namespace, service, port, scheme), `pathPrefix`, `auth` (the type only), `headerNames`. |
| `dashboards` | One to 200 entries: `exportId`, `owner`, `version` and `dashboard`, the dashboard document with every source id replaced by its key (or null). |

Sources are named by keys, never by this instance's ids. **Never exported**: a password, token, API key, client key, certificate, header value, a source's user name, an internal cluster id, or a contact point's settings (a panel alert names its contact points by name only). A file with a `formatVersion` above 1 is refused with the words "comes from a newer OmniKrux". An incompatible change to the envelope (a renamed or removed field, a changed meaning) needs `formatVersion` 2 and a reader for both versions; adding an optional field does not.

### Detecting and converting

`detect_format` is the one place a format is recognised, and so the place a new importer plugs in. It tells an export (by its `omnikrux` mark), a Grafana API answer (a `dashboard` object beside `meta`), a bare OmniKrux dashboard (panels with `queries` and no `gridPos`) and a bare Grafana dashboard (`panels`, `rows` or a `schemaVersion` of 2 or more); a list or anything else is refused in words. A new format adds a branch there, a converter that returns a `ConvertedDashboard` (the document, the source references it reads, the skipped items, its alerts as drafts and its problems) and a name in `FormatName`; preview and commit then work on it unchanged.

### The Grafana converter

`grafana/convert.py` reads a dashboard as the classic API serves it: the panels list with `gridPos`, panels inside collapsed rows (a row's own panels are put where the row was), and the old `rows` of spans. Nothing in it raises: a failure inside becomes a problem for that dashboard, so one broken dashboard never sinks an import.

- **Layout** (`layout.py`): `gridPos` is clamped to a 24-column grid. Old rows turn spans into widths and pixel heights into rows of 30 px. `place` then moves overlapping panels down to the first free row, moves each panel up as far as the panels above allow, and leaves out any that would end below row 999.
- **Panels** (`panels.py`): `PANEL_TYPES` maps `graph` and `timeseries` to time series, `singlestat` and `stat` to stat, `gauge` to gauge, `bargauge` and `barchart` to bar, `table` and `table-old` to table and `logs` to logs. Every other type is skipped by name. `UNIT_MAP` maps units, thresholds become good, warning and bad tones, and at most 10 queries and 10 thresholds are kept. Anything dropped is a `SkippedItem` (where, what, why).
- **Variables** (`variables.py`): only `label_values(...)` query variables on Prometheus or Loki; data source variables only decide which source a panel reads.
- **Data sources** (`datasources.py`, `expressions.py`): a Grafana data source (by uid or name) becomes a source reference keyed `grafana:uid:…` or `grafana:name:…`, with its type guessed when Grafana didn't say. Expressions are rewritten for OmniKrux's variables.
- **The skipped copy** is written for the person importing, never the converter's internals; the review shows the list per dashboard and a total.

To add a fixture, put the Grafana JSON in `backend/tests/monitoring/grafana_fixtures/`, convert it in `test_grafana_convert.py` with `conv(name)` and assert the layout, types, queries, `skipped` and `problems`. The live check dashboard has its own fixture and test (see [The Grafana check](#the-grafana-check)).

### The alert adapter

`grafana/alerts.py` turns Grafana's two alert kinds into an `AlertDraft` (one query, a reducer, `above` or `below`, a threshold and a wait): the old per-panel alert, and a Grafana-managed rule in the ruler's shape (`grafana_alert` with `data` and `condition`, plus `for` and the annotations). A unified rule belongs to a panel by its `__dashboardUid__` and `__panelId__` annotations, and its query is matched to the panel's own by its expression text. It must reduce one query with last, mean, max, min or sum and compare it with `lt` or `gt`; its no-data and error states and a paused rule are reported, not copied. `transfer/alerts.py` then builds M4's alert from the draft (`alert_from_draft`): engine `omnikrux`, no contact points, the rule's summary as message and its `severity` label, or M4's defaults, and only a `last` reducer (the others are skipped in words). `draft_from_alert` reads an M4 alert back as a draft, which the kind check uses. See [The alert object of the dashboard document](#the-alert-object-of-the-dashboard-document).

### Part 2 contracts

- **Mapping.** `transfer/mapping.py` `cluster_service_of(url)` reads `{namespace}/{service}` from an in-cluster Service address; `suggest` tries it after `SAME_ADDRESS` against links with `reach == "cluster"` (`SAME_SERVICE_URL`), then the first source of the type. `apply_mapping` compacts the layout when a mapped-out panel leaves a gap (`grafana/layout.py` `compact`).
- **Connections.** `GrafanaOut.same_as` and `GrafanaTestOut.same_as` name another connection that reaches the same Grafana (targets only, never credentials; `same_grafana`); `POST /grafana/test?editing={id}` leaves the edited connection out. Removing a connection hands its dashboards' origins to the one in `same_as` and the audit details carry `handed_to`.
- **Update preview.** The preview carries `no_new_version` (the source version equals the last one taken): the dialog shows `From {connection} · version {v}` and only **Close**.
- **Other fields.** `LinkOut.source_cluster_id` (the cluster id when `reach == "cluster"`), `POST /sources/{id}/filter-check`, `TestResult.answered` and `SourceCheck.answered` (an address that answers as something else), `ReadyMadeOut.source_name`, `SourceCatalogOut.stream_window_seconds`, `DashboardCopyIn.defaults` (variable values kept by Copy to edit), `DryRunOut.holding_now` (the condition holds at the last point but `for` hasn't passed), `CountsOut.firing_unsilenced` (rules with a firing, unsilenced instance), `SilenceProblemOut.source_id` and `unreachable`, `DELETE /silences/omnikrux/{id}?expired=1` (409 `still_active` for a silence that hasn't ended), `GET /clusters/{id}/uses`, and `details.change` in audit records.
- **Editor undo.** `pastKey` in `EditingState` names the last step; an edit with the same key continues it instead of pushing another (see Drafts above).

### Preview and commit

Both calls take the same input (a text, or a Grafana connection and the uids) and nothing is kept between them. `preview` reads and converts the input and answers each dashboard's problems, skipped list, whether its title is taken and a **digest** of what was shown, with the source references and a suggested source for each. The body may carry the review's `mapping` so far: only its left-out sources change what a preview lists (each dashboard's panels, alerts and skipped items, as the commit will make them), and the digest stays that of the dashboard as converted, which the commit checks. `commit` reads and converts the input again and checks everything before writing: each chosen dashboard still has its digest (else 409 `changed`), the target exists and fits the export, each mapped source is linked to the target project, each document is valid for its owner once mapped, and the titles are free. Every write is audited first, then the dashboards go in one transaction (all of them or none), and the new panel alerts reconcile afterwards; the answer carries their `alert_changes` for M4's review. Audit details never hold a document, a query, a file's content or a secret.

### Origins and Update from source

Every import writes an origin row. `update.py` re-reads the source (the saved Grafana connection, or the file or text the person gives again), converts it, maps its sources with the stored mapping, keeps the dashboard's title and panel ids, and answers the document beside the current one with a digest. Applying it repeats the steps and writes only when the source and the result are what was reviewed and the dashboard is still at `base_version` (409 otherwise); when nothing differs it answers unchanged, with no version and no audit entry. Each alert keeps the user's contact points, engine and interval; its definition comes from the source. When Grafana's alert rules weren't read on this update (the file of a dashboard imported from a Grafana, or a ruler read that failed or was refused), the source's alerts are unknown, so each surviving panel keeps its current alert unchanged and the skipped list says so.

### The Grafana client and the anonymous cluster limit

`GrafanaClient` reads `/api/health`, `/api/search`, `/api/dashboards/uid/{uid}`, the data sources and the ruler (`/api/ruler/grafana/api/v1/rules`). It goes through M1's transports, so it never follows a redirect, keeps to a timeout and caps an answer at 32 MB, and its errors are plain words, never a response body. A connection by address signs in with its token or user name and password. A connection through a cluster goes through the Kubernetes API's service proxy, which carries no Grafana sign-in, so it is read **anonymously**, and a Grafana that refuses answers a message saying to use its address instead. A dashboard that Grafana's classic API won't send is that dashboard's problem, not the whole request's. Reading the data sources or the alert rules may be refused to an anonymous reader; the dashboards still import, and the review says that no alert was copied.

## Navigation, Alerts' times and the cluster removal review

- **Dates in Alerts.** `alerts/format.ts` `clockWords(ms, now)` reads `HH:MM` for today and `D Mon HH:MM` for any other day (an empty string for an unreadable time); `silences/when.ts` `whenShort` delegates to it, and the rule's Recent rows call it with the history's `dataUpdatedAt`. Tests that build rows from the clock pin it (`pinNoon()` in `alertsPage.test.tsx`).
- **The cluster removal review.** `projects/cluster_uses.py` returns the projects whose cluster it is together with every project that links a source reached inside it (a set, sorted without regard to case, once each), and the frontend's `afterRemoval(projects, sources)` writes "… need setting up again and linking to {names} again." The words of the two cluster sentences are in `sources/messages.py` (`CLUSTER_UNREACHABLE`, `SOURCE_CLUSTER_DOWN`, both ending in `GONE_FOR_GOOD`); the Project page's cluster banner keys on the `Can't reach {cluster}, so ` prefix, so keep it.
- **The sidebar follows the page.** `Sidebar` keeps a page id (project, group or dashboard); when it changes it opens the dashboard's owner in the tree (saved like a manual open, once per page shown), the row is `aria-current="page"`, and `scrollIntoView({ block: "nearest" })` runs only when the row lies outside the tree's visible box (and not while the drawer is folded or closed; each opening of the drawer scrolls again). Focus never moves. `MonitoringApp` has one layout effect on `[tabId, view]`: a tab shown again restores `nav.scrollTop`, another page or item in the same tab starts at 0. `dashboards/create/currentOwner.ts` `pageOwner(view, tree)` is the owner of the open page only; the bar's line, the row **+**, the Import icon and the `I` key use it, while the dialog's preselect, `N` and Alerts' New alert rule use `currentOwner` (the page's owner, else the most recent). `search/search.ts` `hitLine(hit)` gives a Find result's `{kind, owner}`; the owner is `flex: 0 0 auto`, the kind shrinks first. The shell's top bar Find box (`features/shell/Shell.tsx`, `MONITORING_FIND_BOX`) still shrinks at 375 px; it is outside Monitoring and not changed here.

## Running the tests

Backend, from `backend`:

```bash
python -m uv run --frozen pytest -q -m "not kind and not cloud_live"
python -m uv run --frozen ruff check .
python -m uv run --frozen ruff format --check .
```

Monitoring's tests are in `backend/tests/monitoring/`. They run against local fake tools (`tests/monitoring/fakes.py`: a Prometheus, a Loki, an Alertmanager and a Grafana, with every authentication type) and the fake cluster in `tests/fakekube.py`, so they need no cluster and no network. A watchdog in `tests/monitoring/conftest.py` bounds each of them: a test still running after five minutes prints every thread's stack and ends the run, so a hang names itself.

Frontend, from `frontend`:

```bash
npm test
npm run build
```

### The startup budget

The Monitoring app is a lazy chunk: the shell loads it only when you open Monitoring. `npm run build` ends with `check:startup`, which fails when the initial JavaScript is over 512,180 bytes or when anything under `frontend/src/monitoring/` ends up in it. The one exception is `shell/tabState.ts`, which the shell needs to restore tabs. So code under `frontend/src/monitoring/` must not be imported by shell code outside `MonitoringApp.tsx`'s lazy import, except for types, and nothing the shell imports may import the app's pages.

### The kind tests

`backend/tests/e2e/test_monitoring_kind.py` checks discovery, setup, queries, filters, dashboards, the catalog, the suggestion templates, the log views and empty reasons, and alerts against a real Prometheus and Loki (and, for import and export, a Grafana: see [The Grafana check](#the-grafana-check)) in the `omnikrux-dev` kind cluster (see [Setup](setup.md) for the cluster). They run with the other kind tests:

```bash
cd backend
python -m uv run --frozen pytest -q -m kind tests/e2e/test_monitoring_kind.py
```

Installing the tools is checked on a second cluster instead, by `test_monitoring_install_kind.py` (see [The install on kind](#the-install-on-kind)); these tests never install or remove anything in `omnikrux-dev`.

They need Prometheus and Loki in the namespace `monitoring` (the alert checks need more: see [Alerts on a kind cluster](#alerts-on-a-kind-cluster)), with Services named `prometheus-server` and `loki`, and log lines to read (below). Without the Services the tests skip and say so. They create their projects, sources and dashboards through the API and delete them again, leaving the tools installed.

The catalog and suggestion tests use both tools, and need log lines labelled `job="omnikrux-m3-check"`, `namespace="demo"` and a `level` of `info`, `warn` or `error`, from the last hour (push them again when the tests find the `job` value missing or the Loki volume empty; see below):

- `test_catalog_on_the_cluster` sets up a project over the found Prometheus and Loki with empty filters and reads its catalog. Prometheus is `ok` or `partial` and lists `prometheus_http_requests_total` as a `counter` with the labels `code` and `handler`, `prometheus_http_request_duration_seconds_bucket` with its `family`, and `kube_pod_container_status_restarts_total`. Loki lists `job` with the value `omnikrux-m3-check` and a `level` label.
- `test_suggestion_templates_run_on_the_cluster` fills the suggestion templates in for this cluster's metrics (`$__rate_interval` as `4m`, `$__interval` as `30s`) and sends them through `POST /query/batch` over the last hour at step 30. No item may answer `bad_query`, and the request rate and the log volume must return data. The two Loki queries use the log label the suggestion rule would pick: the test reads the catalog and takes the first of `namespace`, `app`, `service_name`, `job` and `container` that it lists (the same order as `STREAM_LABELS` in `build/writeQuery.ts`), so on this cluster they are `{namespace=~".+"}`, not `{job=~".+"}`.
- `test_catalog_names_detected_level`, `test_logs_overview_lists_recent_lines_on_otel`, `test_logs_overview_counts_errors_and_warnings` and `test_pod_health_logs_leave_out_loki_query_logs` check the level field and the log panels' queries against the live Loki; `test_pods_failing_counts_crash_loops` (skips when nothing crash-loops in `demo`) and `test_copy_of_node_health_reads_node_exporter` check the Namespace health query and the Prometheus a copy reads.
- `test_catalog_follows_a_filter_on_the_cluster` links the same Prometheus to a second project with the filter `job="prometheus"`; its catalog lacks `kube_pod_container_status_restarts_total` and the first project's has it.

The log-view and empty-reason tests use both tools and Pod logs shipped by the OpenTelemetry Collector (labels `k8s_namespace_name`, `k8s_pod_name`, `k8s_container_name`, `service_name`, `level`):

- `test_logs_overview_runs_on_otel_labels` lists **Logs overview** (`checked`, no notes), checks that every query names `k8s_namespace_name`, runs every query through `POST /query/batch` without `bad_query` and that **Log lines per second** returns a series.
- `test_pod_health_logs_use_otel_labels` checks the Logs panel's selector names `k8s_namespace_name` and `k8s_pod_name`, and that namespace `monitoring` with every Pod returns lines.
- `test_pod_restarts_are_whole_numbers` runs **Restarts** over six hours: every value is a whole number above zero (skips when no Pod restarted in that time).
- `test_why_empty_on_the_cluster` asks `POST /query/why-empty` about a made-up metric (`missing_metric`), a selector for a Pod that doesn't exist (`no_streams`) and, only when the cluster collects no `container_cpu_cfs_throttled_periods_total`, CPU throttling (`missing_metric` naming **CPU throttling**).
- `test_catalog_lists_otel_streams` checks the Loki catalog lists `k8s_namespace_name` with values and `stream_window_seconds` of 604800.

The ready-made tests over two Prometheus (`two_prometheus_project`: the operator's `kps-kube-prometheus-stack-prometheus` first, then `prometheus-server`) check that a view reads the one with kube-state-metrics, that requested CPU and memory are shares between 0 and 1, that workloads have no ReplicaSet hash or empty name, and that node health is named by node. They skip without the operator's Prometheus.

The dashboard tests use the Prometheus only:

- `test_ready_made_views_run_on_the_cluster` sets up a project with an empty filter and takes every ready-made view the project lists. It fills each panel's queries in as the browser does (variables as `.+`, the built-ins for a one-hour range at step 30), sends them all through `POST /query/batch` and fails if any item answers `bad_query`. It also checks that **Nodes ready** in Cluster health is at least 1, that **CPU by Pod** in Pod health returns a series, and that the view doesn't report kube-state-metrics or cAdvisor as missing.
- `test_node_health_on_the_cluster` checks that **CPU busy** in Node health has one series per node. It skips with "node-exporter isn't installed in the monitoring namespace." when the project's Prometheus has no `node_cpu_seconds_total`, which is the case with the values below.
- `test_dashboard_lifecycle_on_the_cluster` copies Cluster health into the project, saves a change, restores version 1 and deletes the dashboard, then checks that the four audit records exist in that order.

Install the tools any way you like, for example with Helm or Argo CD, as long as the Services have those names. This is what the checks were written against:

| Tool | Chart | Pinned version | Service |
| --- | --- | --- | --- |
| Prometheus | `prometheus-community/prometheus` | 29.48.0 | `prometheus-server` (port 80) |
| Loki | `grafana/loki` | 7.7.0 (Loki 3.6.11) | `loki` (port 3100) |

Prometheus values (a small server plus kube-state-metrics, no Alertmanager, Pushgateway, node-exporter or volume, six hours of retention). Set `prometheus-node-exporter: {enabled: true}` to run the Node health test instead of skipping it:

```yaml
alertmanager: {enabled: false}
prometheus-pushgateway: {enabled: false}
prometheus-node-exporter: {enabled: false}
kube-state-metrics: {enabled: true}
server:
  persistentVolume: {enabled: false}
  retention: 6h
  resources:
    requests: {cpu: 50m, memory: 256Mi}
    limits: {memory: 512Mi}
```

Loki values (single binary, filesystem storage, no persistence):

```yaml
deploymentMode: SingleBinary
loki:
  auth_enabled: false
  commonConfig: {replication_factor: 1}
  storage: {type: filesystem}
  schemaConfig:
    configs:
      - from: "2024-04-01"
        store: tsdb
        object_store: filesystem
        schema: v13
        index: {prefix: index_, period: 24h}
singleBinary:
  replicas: 1
  persistence: {enabled: false}
  # Chart 7.7.0 with persistence off leaves /var/loki read-only; give Loki an empty scratch volume there.
  extraVolumes: [{name: data, emptyDir: {}}]
  extraVolumeMounts: [{name: data, mountPath: /var/loki}]
read: {replicas: 0}
write: {replicas: 0}
backend: {replicas: 0}
gateway: {enabled: false}
chunksCache: {enabled: false}
resultsCache: {enabled: false}
lokiCanary: {enabled: false}
test: {enabled: false}
minio: {enabled: false}
```

With Helm, for example:

```bash
helm upgrade --install prometheus prometheus-community/prometheus -n monitoring --create-namespace --version 29.48.0 -f prometheus-values.yaml --wait
helm upgrade --install loki grafana/loki -n monitoring --version 7.7.0 -f loki-values.yaml --wait
```

Then push three log lines labelled `{job="omnikrux-live-check"}`. Open a port-forward to Loki and post them to its push endpoint:

```bash
kubectl -n monitoring port-forward svc/loki 3100:3100 &
now=$(date +%s)000000000
curl -s -X POST http://127.0.0.1:3100/loki/api/v1/push -H 'Content-Type: application/json' -d "{\"streams\":[{\"stream\":{\"job\":\"omnikrux-live-check\"},\"values\":[[\"$now\",\"live check line 1\"],[\"$((now+1))\",\"live check line 2\"],[\"$((now+2))\",\"live check line 3\"]]}]}"
```

Loki keeps them for as long as the pod runs; push them again after it restarts. With no persistent volume they are lost when the pod is replaced.

#### Pushing the log lines

To push the lines the catalog tests read, use the port-forward from above (start one only if none is running; it listens on port 3100) and send a line to each of three streams that differ only in `level`:

```bash
now=$(date +%s)000000000
for level in info warn error; do
  curl -s -X POST http://127.0.0.1:3100/loki/api/v1/push -H 'Content-Type: application/json' \
    -d "{\"streams\":[{\"stream\":{\"job\":\"omnikrux-m3-check\",\"namespace\":\"demo\",\"level\":\"$level\"},\"values\":[[\"$now\",\"$level line\"]]}]}"
done
```

These lines age out: the catalog tests read Loki's labels over the last hour, so push them again before a run when a test reports that the pushed log lines are missing. (The older `omnikrux-live-check` lines are read over seven days, so they last until Loki's pod is replaced.)

#### The Grafana check

The import tests (`test_grafana_is_found_and_lists_dashboards`, `test_import_from_the_cluster_grafana`, `test_export_and_import_round_trip` and `test_update_from_source_with_no_change`) need a Grafana in the namespace `monitoring` with a Service named `grafana` on port 80. Without that Service they skip with "Grafana isn't installed in the monitoring namespace". A Service whose Pod isn't ready is a failure with discovery's words, not a skip.

On the development cluster the Grafana is an Argo CD application (the `grafana-community/grafana` chart, 14.4.0, Grafana 13.3.0, release `grafana`), and everything the tests read is provisioned through its Helm `valuesObject`, so it comes back after every Pod restart (persistence is off). The values, besides the usual `grafana.ini`, `resources` and an admin Secret that is not described here:

- `grafana.ini` sets `auth.anonymous` to enabled with the role `Viewer`. The tests read the Grafana through the cluster, which carries no Grafana sign-in, so they use no token or password anywhere.
- `datasources.datasources.yaml` has two data sources: Prometheus with uid `prom` (default) at `http://prometheus-server.monitoring.svc:80`, and Loki with uid `loki` at `http://loki.monitoring.svc:3100`. They are the services the tests' own project reads, so every converted query runs against the same data.
- `dashboardProviders.dashboardproviders.yaml` declares one file provider named `omnikrux-check`, folder **OmniKrux check**, with `allowUiUpdates: true` and the path `/var/lib/grafana/dashboards/omnikrux-check`.
- `dashboards.omnikrux-check.omnikrux-live-check.json` holds `backend/tests/e2e/fixtures/grafana_live_check.json` verbatim: the dashboard **OmniKrux live check** (uid `omnikrux-live`) with a time series `rate(prometheus_http_requests_total[5m])`, a stat `sum(up)` (panel id 2), a logs panel `{job="omnikrux-live-check"}` and a `job` variable `label_values(up, job)`. The repository file is the source: when you change it, change the values too. A unit test (`tests/monitoring/test_grafana_live_fixture.py`) checks that the file converts with no problems.
- `alerting.rules.yaml` provisions one rule, **Targets down**, in the group `omnikrux-live-check` of the same folder: query `sum(up)` on `prom`, a reduce expression `last`, a threshold `lt 1`, `for: 5m`, and the annotations `__dashboardUid__: omnikrux-live` and `__panelId__: "2"`. The test expects the imported stat panel to carry an alert that reads `below 1`.

The tests target discovery's Grafana (`monitoring/grafana`, port `80`, scheme `http`, reach `cluster`, no sign-in). Grafana 13 serves the provisioned dashboard through the classic `/api/dashboards/uid` route, which is what OmniKrux reads. The logs panel may return no lines; the check is that none of its queries fails as `bad_query`. Each test removes what it made through the API (its projects, with their reviews, and the Grafana connection that the import saved), leaving the tools and the provisioned dashboard.
