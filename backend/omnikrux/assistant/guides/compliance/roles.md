---
title: "Roles and permissions"
---
# Roles and permissions

A grant gives a person or a provider group one role in one app. How to add grants is in [Sign-in and access](https://omnikrux.com/docs/user/sign-in#roles-and-grants). Every request is checked on the server.

## Roles

| Role | Includes |
| --- | --- |
| Admin | Every role below, and the app's settings |
| Operator | Viewer, plus changes |
| Auditor | Viewer, plus reading the audit log (the log itself needs it on the OmniKrux app) |
| Viewer | Reading |
| Member | Compliance only: their own tasks |

## Matrix

Each column also has what the one to its left has.

| App | Viewer | Operator | Admin |
| --- | --- | --- | --- |
| OmniKrux | See settings, people, grants, tokens and channels; your own mail and calendar accounts | Nothing more | People, grants, tokens, single sign-on, sessions, clusters, cloud accounts, channels, apps, audit retention |
| Kubernetes | Resources, events, logs, YAML and metrics, without Secret values | Apply, edit, delete, scale, restart, roll back, cordon, drain, shells, debug containers, node shells, port-forwards, reveal Secret values | Nothing more |
| Monitoring | Dashboards, Explore, alerts, queries and data export | Dashboards, alert rules, silences, Grafana import | Sources, projects, tool install and removal, contact points, setup |
| Cloud | Environments, resources, plans, drift and grade | Plan, apply, edit, adopt, reveal stored secrets | Cloud settings and state storage |
| Email | Read mail | Send, move, delete and drafts | Shared templates |
| Calendar | See events and tasks | Create, edit and delete | Time zone and invite calendar |
| Security | Findings, repositories, pipelines, exposure and SIEM pages, without names of owners | Scans, owners, accepting risk, fix pull requests, detection states | Connections, registries, signing, turning checks off, detection rules, Wazuh and agent installs, SIEM destinations |

The OmniKrux app's Auditor reads and exports the audit log of every app.

In [Compliance](https://omnikrux.com/docs/user/compliance/isms), Viewer reads, Operator adds records, policy drafts and evidence files, Admin publishes policies and deletes records, Auditor also downloads the export of an audit period, and Member sees only their own tasks.

Adding or changing a mail or calendar account needs Operator on Email or Calendar, or Admin on OmniKrux.

## Scopes

| App | A grant can be narrowed to |
| --- | --- |
| Kubernetes | One cluster, or one namespace in it |
| Cloud | One environment |
| OmniKrux, Monitoring, Email, Calendar | Nothing: the grant covers the whole app |

Node shells and other objects outside a namespace need a grant on the whole cluster. In [compliance mode](https://omnikrux.com/docs/user/sign-in#compliance-mode) a node shell needs Admin there. An Operator of one namespace can still reach the node through privileged Pods unless the cluster enforces Pod Security admission.

## Local administrator

One local account (also called break-glass), with a password of at least 14 characters and an authenticator code, holds Admin on every app. It is for when single sign-on is down. Each use raises a notice and writes an audit record.

## Service tokens

Only an Admin of OmniKrux creates them, and a token cannot create another. A token holds only the grants chosen for it, never more than its maker holds now, and expires after at most 366 days (90 days in compliance mode). It can be revoked at any time.
