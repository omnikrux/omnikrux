---
title: "Sign-in and access"
---
# Sign-in and access

Every request to OmniKrux needs a signed-in person or a service token. People sign in with your single sign-on provider (one per install). One local administrator (also called break-glass), with a password and, if you add one, an authenticator app, is there for when single sign-on is down. Without single sign-on, an administrator can [invite people](#invite-a-person) who sign in with a password and an authenticator.

## First start: the setup code

A new install has no administrator. Until one is created, every screen asks for the setup code, and the hub prints a fresh code to its log at each start:

```bash
docker compose logs hub | grep "Setup code"
```

In Windows PowerShell:

```powershell
docker compose logs hub | Select-String "Setup code"
```

With Helm:

```bash
kubectl -n <namespace> logs deploy/<release>-omnikrux-hub | grep "Setup code"
```

In Windows PowerShell:

```powershell
kubectl -n <namespace> logs deploy/<release>-omnikrux-hub | Select-String "Setup code"
```

1. Open OmniKrux and type the setup code.
2. Choose the administrator's user name and a password of at least 14 characters that does not contain the user name, and type the password a second time. The setup code step says it proves you own this server.
3. Optionally, scan the QR code with an authenticator app, or type the key, then enter the 6-digit code it shows. Leave the code empty to sign in with the password only; you can add an authenticator later in Settings, **My account**, **Add an authenticator**. [Compliance mode](#compliance-mode) makes one required.

The code is used up once the administrator exists. Upgrading an install keeps all its data; it still asks for a setup code once, because older versions had no administrator.

## Local administrator sign-in

Without single sign-on the sign-in screen is this form. With it, choose "Sign in with a password". Enter the user name, password and, when the account has an authenticator, a current code. Each code works once, and after five wrong tries from one address the form waits 15 minutes; each such lockout writes one audit record and raises one notice. Every local administrator sign-in raises a notice in the bell and writes an audit record, so others see it was used.

To change the password or the authenticator while signed in, press your name in the top bar and choose **Password and authenticator**. Lost them? Run this in the hub container. It asks for a new password, shows a new key, checks one code, ends every local administrator session, revokes the service tokens that account made and writes an audit record:

```bash
docker compose exec hub python -m omnikrux.hub reset-break-glass
```

With Helm: `kubectl -n <namespace> exec -it deploy/<release>-omnikrux-hub -- python -m omnikrux.hub reset-break-glass`.

## Invite a person

With single sign-on off, an Admin on OmniKrux opens Settings, **People and roles** and chooses **Invite a person**. Enter their email and name and pick what they can do: **Looks at everything** (Viewer on every app, the Assistant included, and Auditor on OmniKrux, so they also read and export the audit log; people invited before this do not get it by themselves), **Makes changes** (Operator on Kubernetes, Cloud and Monitoring, Viewer elsewhere), **Runs OmniKrux** (Admin everywhere), **Mail and calendar only** (Operator on Email and Calendar), or one grant of your choice. **Create invite link** shows a link to send them yourself; it is shown only then, works once and expires after 48 hours. Open invites are listed under **Invited** until used, and the row's menu cancels one.

A browser holds one sign-in for all its tabs: opening the link in a browser that is already signed in asks to sign out first. With the link they set a password of at least 14 characters and add an authenticator app; they get in only with both, and every later sign-in asks for both, with their email as the user name. Wrong tries count as for the local administrator sign-in. Lost the password or the phone? An administrator chooses **Reset sign-in** in that person's row: their password and authenticator stop working at once, their sessions and service tokens end, and a new one-time link is shown. Every invite, cancel, use and reset is in the [audit log](https://omnikrux.com/docs/user/compliance/audit-log).

Single sign-on is still the better way for a team: with it on, invites are refused and people come through your provider.

## Single sign-on

For single sign-on (SSO), OmniKrux works with Microsoft Entra ID, Google, Okta, Keycloak, Authentik and any OpenID Connect provider. The sign-in and directory forms in Settings have a **How to get this** box with the steps in your provider.

1. In your provider, register a web app with the redirect address `<public address>/api/hub/signin/callback` (see [Public address](https://omnikrux.com/docs/user/accounts-and-notifications#public-address)).
2. In OmniKrux, open Settings, **Sign-in and sessions** and choose **Set up single sign-on**. Pick the provider and enter the issuer, client ID and client secret. The callback URL is shown there to copy. For Google you can limit sign-in to one email domain; for another OpenID Connect provider you can name the sign-in button.
3. After saving, **Test sign-in** opens a new tab that shows the name, email and groups your provider sends. Nothing changes and you stay signed in as before.

The secret is never shown again; leave it empty to keep it. **Turn off** in the same form removes single sign-on.

## Directory

With a directory read set up, OmniKrux reads the list of people and groups from your sign-in provider, so the Compliance app counts everyone in the company, not only the people who have signed in. It only reads: it never adds, changes, disables or invites anyone, and never changes a group.

An Admin on OmniKrux opens Settings, **Sign-in and sessions** and chooses **Set up directory read** under the single sign-on card. OmniKrux reads once a day and when you press **Read now**. For each person it keeps the provider's id, the email, the name, whether the account is active, and the groups; for each group, its id and name. A failed read is shown as failed with its time, and the list from the last good read is kept. Every change to these settings and every read is in the [audit log](https://omnikrux.com/docs/user/compliance/audit-log). The credentials are stored encrypted and never shown again; leave the field empty to keep them.

Who counts: the active people in the directory, or only the members of one group you pick. Guests are not read. Someone disabled in the provider drops out at the next read.

What each provider needs (all work on the provider's free tier):

- **Microsoft Entra ID**: the sign-in app registration can be reused. Give it the Microsoft Graph application permissions `User.Read.All` and `GroupMember.Read.All` and grant admin consent. Leave the client ID and secret empty to use the sign-in ones, or enter another app's. Members of nested groups count for the group.
- **Google**: a service account with domain-wide delegation for the scopes `https://www.googleapis.com/auth/admin.directory.user.readonly` and `https://www.googleapis.com/auth/admin.directory.group.readonly`. Upload its JSON key and give the address of a Google Workspace admin to read as.
- **Okta**: an API token created by an admin with the **Read-only Administrator** role.
- **Keycloak**: a client with service accounts turned on, whose service account has the `realm-management` roles `view-users` and `query-groups`. Leave the client ID and secret empty to use the sign-in client, or enter another one.
- **Authentik**: an API token of a user allowed to view users and groups.

Any other OpenID Connect provider has no directory OmniKrux reads: the Compliance app then counts the people who have signed in, and says so.

## Roles and grants

A person who signs in with no grant sees "No access yet" with the name they signed in as, to pass to an administrator. Someone with grants but none on an app sees "No access to Email yet" there, and the same for any other app, by its name. The notification channels, public address and security cards in Settings, and the cloud accounts, show only to people with a role on OmniKrux. A grant gives a person, or a group from your provider's `groups` claim, one role in one app:

| Role | Can |
| --- | --- |
| Admin | Everything in the app, including its settings |
| Operator | Look and change things |
| Viewer | Look |
| Auditor | Read the audit log |
| Member | Compliance only: their own tasks |

A higher role includes the lower ones in the same app and scope.

A grant can be narrowed: to a cluster or one namespace in Kubernetes, or to an environment in Cloud. Admin on the OmniKrux app manages people, sign-in and Settings.

In **People and roles**, **Add grant** gives a role to a group or a person; people appear after their first sign-in. **All apps** includes the Assistant; people who hold every app but the Assistant show as **all apps except Assistant**. Press a grant to change or remove it, or use the row's menu to remove all of a person's or group's grants. Admins of OmniKrux can change these, others with a role on OmniKrux see them read only. Grants can also be added with `POST /api/hub/grants` and removed with `DELETE /api/hub/grants/<id>`. When a grant is removed, open live views of that app close within a minute. The row's menu also has **End sessions**, which signs that person out on every browser at once and stops the service tokens they made; it is audited.

**Remove person**, in the same menu, is for leavers and test users. It ends their sessions and service tokens, cancels their open invites and reset links and the ones they made for others, removes every grant of their own, clears their password and authenticator, removes the mail and calendar accounts only they use, and takes them off accounts others shared with them. An account they shared goes to someone who can already use it and can open Accounts (you first, if you are one of them), so nobody gains a mailbox they could not open before; if there is nobody like that, it is removed too. The audit history stays under their name. Email alert channels they set up stop sending until someone picks another account. If they sign in again through single sign-on they start with no roles of their own (their groups' grants still count), and an invite to the same email makes a new person. You can't remove yourself, the last administrator or the local administrator. Emails in People and roles are shown only to Admins of OmniKrux.

In Kubernetes the roles are checked on every request. A Viewer sees resources, events, logs and YAML (Secret values stay hidden). An Operator can also apply, edit, delete, scale, restart, roll back, open shells and debug containers, start port-forwards and reveal Secret values. Someone scoped to one cluster or namespace does not see the others at all: not in lists, search, counts or links. Objects that belong to no namespace, such as nodes, need a grant on the whole cluster. Controls a person may not use are disabled, and hovering one says which grant is missing. A port-forward can be listed and stopped only by the person who started it, and it closes within a minute once they sign out or their grants change. A namespace scope is only as strong as the cluster's own rules: an Operator there can still create privileged Pods or Pods that mount the node's disk, and through those reach the node, unless the cluster turns on [Pod Security admission](https://kubernetes.io/docs/concepts/security/pod-security-admission/) (for example the `baseline` or `restricted` level on that namespace).

In Monitoring, Viewer opens dashboards, Explore and alerts; Operator also creates and edits dashboards and alert rules and silences alerts; Admin also manages sources, tools, setup and contact points. In Cloud, Viewer sees environments, resources, plans, drift and grade; Operator also plans, applies and edits; Admin also changes Cloud settings and the environment that holds the state bucket. Controls a person may not use are hidden, and the server refuses them anyway.

A person with a grant on one Cloud environment does not see the others at all, in lists, search, counts or links, and can act only where their role covers. Account-wide parts of Cloud (accounts, coverage, scans, settings) and rules that hide a kind of drift in every environment need the role on the whole app. The environment in a grant is the environment's id from `GET /api/infra/environments`, not its name. Cloud scopes are only as strong as the separation between your cloud accounts: code written for one environment runs with the credentials of its account.

Email and Calendar check roles. In Email a Viewer reads mail, an Operator also sends, replies, moves, deletes and keeps drafts and rules, and an Admin also changes the templates. In Calendar a Viewer sees events and tasks and asks for their own days off, an Operator also creates, edits and deletes events and tasks, and an Admin also changes the time zone and the invite calendar, sets who approves time off, and answers any request but their own. An Auditor is a Viewer there. In both apps a person sees only the [accounts they may use](https://omnikrux.com/docs/user/accounts-and-notifications#who-sees-an-account). Adding or changing a mail or calendar account in Settings takes Operator on Email or Calendar, or Admin on OmniKrux.

## Service tokens

Scripts and CI use a service token instead of a person. In Settings, **Service tokens**, choose **Create token**, give it a name, a lifetime (up to 366 days, 90 in compliance mode) and its grants. The token (`okx_...`) is shown once. The same list shows when each token was last used and revokes it.

A token never holds more than the person who made it: if that person loses a role, the token loses it too, and roles that come from single sign-on groups count only while that person keeps signing in. A token cannot make other tokens. Send it as `Authorization: Bearer okx_...`. The audit log records the caller as `token <name>`. For a script that only reads as you, make a [read token](https://omnikrux.com/docs/user/api) in **Settings**, **My account**, instead.

## Sessions

Press your name in the top bar to see your role, change your password and authenticator (people who sign in with a password), list your **Sessions**, or sign out. Sessions shows every browser where you are signed in and signs out all the others at once; your service tokens keep working. People who use single sign-on change their password with their provider. A session ends after 60 minutes without use or 12 hours in all; an administrator changes both in Settings, **Sign-in and sessions**, under **Session timeouts**. Use HTTPS when OmniKrux is reached from other machines, so the session cookie is never sent in clear text.

Behind a reverse proxy or an ingress that ends TLS, list the proxy's addresses in `OMNIKRUX_TRUSTED_PROXIES` on the hub (for example `10.0.0.5`, or the narrowest network that holds the proxy; several are separated by commas), or in the Helm value `trustedProxies`. Only requests from those addresses may say, with `X-Forwarded-Proto` and `X-Forwarded-For`, that they came over HTTPS and from which client, so never list a whole cluster or node network. It is empty by default, so those headers are ignored.

Upgrading an install that already runs behind an HTTPS proxy: set `OMNIKRUX_TRUSTED_PROXIES` first, or the session cookie loses its Secure flag. The hub logs one warning when a proxy that is not listed says the browser came over HTTPS.

## Compliance mode

Compliance mode turns on stricter settings that help you meet audit rules. It is off by default. The Compliance app turns it on after a scan with no open blocker, and only once the public address in Settings starts with `https://`; there is no button for it in Settings. Settings, **Compliance mode** shows each setting as it is now and what compliance mode requires, with facts about this install (the process user, its capabilities, a read-only root, where the secret key comes from, how your request arrived, single sign-on, the local administrator authenticator, the audit chain, and when each app last made a backup and passed a restore test, with whether that is within 7 days and 12 months). Anyone with a role on OmniKrux can read it there or at `GET /api/hub/compliance`.

While it is on:

- The local administrator needs an authenticator. Without one, the next sign-in shows a key to add before it goes in. `reset-break-glass` still works.
- Sessions end after at most 30 minutes without use and 12 hours in all.
- Service tokens last 90 days at most; turning it on cuts longer ones to 90 days from then.
- Audit records are kept for ever or at least 400 days, also when `OMNIKRUX_AUDIT_KEEP_DAYS` asks for less.
- Every audit record is also written to the hub's output as a JSON line, with the chain head every hour, and the whole chain is checked every day. A break raises a notice and a channel message.
- Local administrator sign-ins, lockouts, a broken chain, compliance mode changes, tokens made with Admin and retention changes go to the default notification channel. That channel can't be the OmniKrux one or be removed while it is the default.
- Signing in, setup and sessions work only over HTTPS (direct, or from a trusted proxy) or from the machine OmniKrux runs on.
- New mail accounts without encryption to another machine, and clusters on another machine that skip certificate checks or use plain http, are refused. Existing ones are listed.
- A secret key read from its file in the data folder instead of `OMNIKRUX_SECRET_KEY` raises a notice.
- A node shell needs the Admin role on its cluster.
- Privileged work asks for a short reason, refuses an empty one and keeps it in the audit record: opening or reconnecting a node shell, revealing a Cloud secret, applying a plan on a protected Cloud environment, and, on a production cluster, every change OmniKrux reviews first (such as delete or scale), shells into node shell Pods, debug containers and revealing Kubernetes Secret values. A script sends it as `reason`.

To turn it off, an Admin on OmniKrux gives a reason and types `turn off` in the same card. That is audited, and every administrator and the default channel are warned.

If nobody can sign in to do that, for example because OmniKrux is reached over plain HTTP from another machine, turn it off from a shell in the hub's container. It asks for a reason and for `turn off`, and it is audited as "shell in the hub container". Then restart the hub:

```sh
docker compose exec hub python -m omnikrux.hub compliance-off
docker compose restart hub
```

With Helm: `kubectl -n <namespace> exec -it deploy/<release>-omnikrux-hub -- python -m omnikrux.hub compliance-off`, then `kubectl -n <namespace> rollout restart deploy/<release>-omnikrux-hub`.
