---
title: "Accounts and notifications"
---
# Accounts and notifications

OmniKrux keeps your mail and calendar accounts and your notification channels in one place, in Settings. Apps ask for them; you set them up once.

## Public address

In Settings, the "Public address" section of the "Address and secret key" page is the address people open OmniKrux at. Sign-in providers send the browser back to `<public address>/api/hub/oauth/callback`. Settings shows the exact address to copy.

Anything other than localhost must be https. Put OmniKrux behind a reverse proxy or a Kubernetes ingress with TLS, then save that https address.

## Connect Microsoft

Use this for Outlook, Microsoft 365 and Hotmail mailboxes and calendars. You need an app registration in Microsoft Entra.

1. In the [Microsoft Entra admin center](https://entra.microsoft.com), go to Entra ID, App registrations, New registration.
2. Pick a name. Under Supported account types, choose the option that allows organizational and personal accounts ("Any Entra ID Tenant + Personal Microsoft accounts", earlier called "Accounts in any organizational directory and personal Microsoft accounts").
3. Register. Copy the Application (client) ID.
4. Under Manage, Authentication, Add Redirect URI, pick the Web platform and paste the callback address from Settings.
5. Under Manage, Certificates & secrets, create a new client secret and copy its value at once.
6. Under API permissions, add these delegated Microsoft Graph permissions: `offline_access`, `openid`, `email`, `User.Read`, `Mail.ReadWrite`, `Mail.Send`, `Calendars.ReadWrite`. OmniKrux asks only for what the installed apps need.
7. In Settings, paste the client ID and the secret, then choose "Sign in with Microsoft".

## Connect Google

1. In the Google Cloud console, create an OAuth client of type Web application and add the callback address from Settings as an authorized redirect URI. Copy the client ID and secret (the secret is shown once).
2. Enable the Gmail API and the Google Calendar API. The scopes OmniKrux uses are `openid`, `email`, `gmail.modify`, `gmail.send` and `calendar`.
3. Paste the client ID and secret into Settings and sign in with Google.

This is done once, by whoever runs OmniKrux. Until then, **Sign in with Google** says so first and offers **Use an app password**, which connects your own Gmail mailbox (mail only). Microsoft mail has no app password way: ask the person who runs OmniKrux.

Which setup fits you:

- **Google Workspace:** set the consent screen audience to "Internal".
- **Personal Gmail mailbox:** the simplest path is an app password over IMAP instead of OAuth. It needs 2-Step Verification; create the password at `myaccount.google.com/apppasswords`. Then add the mailbox as an IMAP account (below).
- **Personal Google Calendar:** the app must be published "In production". In testing mode, authorizations expire after 7 days. Google shows an unverified app screen; as the owner, choose "Advanced", then continue.

## IMAP, SMTP and CalDAV accounts

For any other provider, add an account with host, user and password. OmniKrux checks the login before it saves. A wrong password says so and nothing is saved. The button that opens your provider's app password page opens it in a new tab and leaves the form open with what you typed. Microsoft mailboxes must use "Sign in with Microsoft".

- **No sign-in on the sending server.** Some servers, such as a local relay, take mail without a login. If the SMTP server offers no sign-in, Test says "This server sends without sign-in" and the account still connects.
- **http addresses.** CalDAV and Nextcloud addresses must be https, except for the machine OmniKrux runs on: `localhost` and `host.docker.internal` may use http. A server on your network that only speaks http needs TLS in front of it first.

## Account cards

Each account is a card in Settings.

- **Connected:** it works.
- **Sign-in expired:** use "Sign in again".
- **Could not reach server:** check the server address and your network.
- The card lists which apps use the account.
- A mailbox and its calendar connected with one app password (Yahoo, iCloud and others) are one card that says Email and Calendar. Rename, Edit connection and Remove act on both.
- You can rename it.
- Remove it and the apps drop that account's data, also an app that was stopped at the time: it forgets the account when it starts again. If the hub lists no accounts at all, for example on a new or restored hub volume, the apps keep everything they hold.
- Signing in again with fewer permissions drops the ones you no longer granted.

## Who sees an account

A mail or calendar account belongs to the person who connected it. Only they see it in Settings, and Email and Calendar show its mail and events only to them. A card says "Yours. Only you can use it." or, for an account someone shares with you, "Shared with you by" and the owner's name. Only the owner can sign in again, edit, rename, share or remove it. Adding or changing an account, and testing its server, also takes Operator on Email or Calendar, or Admin on OmniKrux; a Viewer or Auditor only sees the list.

- **Share:** opens a panel where you add people, or groups from single sign-on (pick one and press Add, or type a group name), then Save sharing. The people you share with can use the account in Email and Calendar, with the role their grant gives them there. Remove someone from the list and save to stop sharing. For an account with a calendar, each person or group can be set to "Everything" or "Only when I am busy": the second shows them blocks of time in Calendar and nothing else, not even in Email, search or the assistant.
- **Hand over:** in the same panel, gives the account to another person who can open Accounts in Settings (Viewer or higher on OmniKrux, Email or Calendar). You no longer see it unless they share it back.
- **Accounts from before sign-in** belong to the local administrator after the install is claimed. Sign in as that administrator and hand each one to its owner.
- **Notices about an account**, such as a scheduled mail sent late, show in the bell only for the people who may use it, and never go to the default channel.
- **One owner per address:** an address someone else already connected cannot be connected again. Ask them to share it with you.

## Channels

In Settings, "Channels" decides where notices go. Each channel form has a **How to get this** box with the steps to make the webhook, topic or key it asks for. The built-in OmniKrux channel (the bell) is always there and is the default on a new install.

| Channel | What you give it |
| --- | --- |
| Email | A connected account and a recipient |
| Slack | An incoming webhook address, starting `https://hooks.slack.com/` |
| Microsoft Teams | An incoming webhook or Workflows webhook address |
| Discord | A webhook address, starting `https://discord.com/api/webhooks/` |
| Mattermost | An incoming webhook address on your server |
| Telegram | A bot token from BotFather and a chat id |
| Matrix | Your server address, a room id starting with `!` and an access token |
| ntfy | Server (default `https://ntfy.sh`), a topic, an optional token |
| Webhook | An https address and an optional bearer token |

The Webhook channel posts JSON with the fields `app`, `title`, `when`, `link`, `level`, `late` and `sent_at`.

Use "Send test" on a channel to check it, and "Make default" to choose where notices go when an app does not name a channel.

Only the title, the time and a link leave OmniKrux. Times in outside messages are in UTC for now. A channel that fails shows a warning in the bell.

## Who watches OmniKrux

If the server stops, it cannot warn you itself. Under Settings, Channels, "Who watches OmniKrux?", paste a check address from a service outside, for example a free Healthchecks project or an uptime monitor. OmniKrux calls it once a minute, and that service warns you when the calls stop. The address is stored encrypted and the card shows only its host and when the last call worked. Remove the address to stop the calls.

## The bell

The bell collects notices from all apps, newest first, each marked Info or Warning with the name of the app it came from. Mark them read one by one or with "Mark all read". The X on a notice removes it, and "Clear read" removes every read notice; notices older than 30 days that someone has read go away on their own. Reading and removing are yours alone: they change your bell and nobody else's, and they never change what caused the notice. "Turn on browser notifications" makes your browser show new notices as they arrive.

The bell shows only what your roles cover: a notice about one Cloud environment or one Kubernetes cluster reaches only people who may see it, and an app's notices need at least Viewer on that app.

An email channel sends from a mail account on behalf of the person who set it up. If that account is no longer shared with them, the channel stops sending and says so as its last message; pick another account to fix it.

See also [Audit and Settings](https://omnikrux.com/docs/user/audit-and-settings).
