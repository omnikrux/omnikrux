---
title: "Monitoring"
---
# Monitoring

Monitoring is the second app in OmniKrux. It is in development. So far you can describe what you run, connect the tools that hold its metrics and logs, have OmniKrux check that it can reach them and query them safely, build dashboards on top of that, ask one-off questions of your metrics and logs in Explore, get alerts when something crosses a line, install the tools a project is missing, and export and import dashboards, also from Grafana.

Open it from the left rail, or press `Alt 2`.

## The ideas

- A **source** is one monitoring tool OmniKrux can ask questions: a Prometheus-compatible metrics service (Prometheus, Thanos, VictoriaMetrics and the like) or a Loki log service. OmniKrux only reads from it.
- A **project** is one thing you run, such as a cluster, a Docker host, some servers or anything of your own. It links to the sources that hold its data, and it only ever sees its own part of them.
- A **label filter** is how a project sees only its part of a source. It is a list of label matchers, for example `cluster="prod-east"` or `namespace="shop", team!="infra"`. OmniKrux adds the filter to every query a project makes, so one shared Prometheus or Loki can serve several projects without any of them seeing another's data. Two projects can use the same source with different filters.
- A **group** combines projects you pick, so you can look at them together. The projects stay where they are, and a project can be in several groups.
- An **alert rule** watches a query and tells you when it crosses a line. See [Alerts](https://omnikrux.com/docs/user/monitoring/alerts).
- A **dashboard** is a page of panels that run queries against a project's sources (or, for a group, against each of its projects). Every dashboard belongs to one project or one group, and its title is unique among that owner's dashboards (letter case and spaces at either end don't make a new title). Dashboards are described in [Dashboards](https://omnikrux.com/docs/user/monitoring/dashboards) below.

**Who made it.** The page of a rule, dashboard, project, group, source or contact point says "Created by" with the name of the person who made it and the date, and a silence carries that name too. Things made before OmniKrux kept this note show nothing. Only the name is shown, never an email address.
