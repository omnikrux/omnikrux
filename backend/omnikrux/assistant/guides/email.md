---
title: "Email"
---
# Email

The Email app is a mail client inside OmniKrux. It reads your mail from the provider, keeps a local copy of the message headers so lists and search are fast, and writes back to the provider: what you do here shows up in your other mail clients too.

It works with Microsoft 365 and Outlook.com, Gmail and Google Workspace, and any IMAP server with SMTP for sending.

## Connect an account

Accounts are kept by the hub, not by Email. Open **Settings**, add a mail account there, and grant the app the mail access it asks for. Email never holds your passwords or tokens: it asks the hub for a short lived credential each time it needs one. The same account can be shared with other apps.

Until an account is connected, the Email app shows a short note and a button that opens Settings.

### How each account signs in

OmniKrux signs in with a token wherever the provider lets a self-hosted install get one, and asks for an app password only where it does not. Each account row says which: **Signed in with Microsoft**, **Signed in with Google**, **Signed in with Nextcloud** or **App password**.

- **Microsoft 365 and Outlook.com** sign in with Microsoft, using an app registration you create once in your own Microsoft account.
- **Gmail and Google Workspace** sign in with Google, using a Google Cloud project you create once. The setup guide asks **Who will sign in?** and sets the audience to match. **Only me** uses **Personal**: no warning screen, no user limit, no 7 day sign-out, but only the Google account that created the project can sign in, and Google makes that choice permanent. **A Google Workspace organization** uses **Internal**. **Several Google accounts** uses **External** and **Publish app**, so the status is **In production**; Google then shows a "Google hasn't verified this app" screen (press Advanced, then continue) and allows 100 accounts for the life of the project. Never leave the app in Testing: Google signs everyone out every 7 days. A gmail.com address typed in **Add an account** goes to Sign in with Google.
- **Nextcloud** (calendar) signs in on your own Nextcloud's page. Type the server address, grant access there, and OmniKrux receives a password made only for it, which you never see. OmniKrux shows up in Nextcloud as a connected device. Removing the account in OmniKrux asks Nextcloud to revoke that password. A sign-in left waiting expires after 20 minutes.
- **Yahoo, AOL, iCloud, Proton Mail, Fastmail, Zoho Mail, GMX, mail.com, Yandex and other IMAP and CalDAV servers** need an app password, because these providers do not let a self-hosted app sign in with a token. Each provider card says why, opens the provider's page where you create the app password, offers a link to copy for doing it on a phone, and links to where you revoke it later. Typing your address first picks the provider for you, including for your own domain when its mail is hosted by Google, Microsoft, Zoho or Fastmail (a plain DNS lookup, nothing is sent to a third party). **Test** checks receiving and sending apart before you save.
- **Proton Mail** works only through Proton Mail Bridge on a paid Proton plan, on a computer OmniKrux can reach (when Bridge runs on the machine OmniKrux runs on in Docker, type `host.docker.internal` as the server, not `127.0.0.1`), and Proton calendars cannot be connected. The first time, OmniKrux shows Bridge's certificate fingerprint; confirm it and the account trusts exactly that certificate. If the certificate changes, the account stops and asks you to confirm again.

## Read

The left column lists all inboxes together, then Flagged, Snoozed, Scheduled and Drafts. Each account also lists its own folders with unread counts. The middle column is the conversation list, grouped by day, with filters for All, Unread and Flagged. The right column is the reading pane.

Flagged lists the flagged mail of every folder but Trash and Junk, read from the local copy, so it opens at once. A folder you opened before shows its list at once too, and says **Refreshing** while Email asks the server for what changed.

Each account says how fresh it is ("Updated 40 s ago"). When an account has not updated for three minutes, a banner names the account and the reason, with a **Try now** button. A sign-in that expired pauses that account only; the others keep working. When a mail server limits how often an account signs in (Yahoo does), the banner says so and when Email tries again, and Email retries by itself. A password the server keeps refusing says to sign in again in Settings. Both show the last successful sync.

Email keeps one signed-in connection per account and reuses it, so opening mail, flagging and moving do not sign in each time. Mail you open is kept for a while, so opening it again is instant.

Messages open in a sandboxed frame. Pictures from the internet are blocked until you choose to show them for that message. Links open in a new tab.

Drag the line between the list and the reading pane to make the list wider or narrower, or focus it with Tab and use the arrow keys. The width is kept in this browser.

On a narrow window (a phone or a small split) the three columns become one: the folders open from a **Folders** button, the list fills the window, and a conversation opens full width with a **Back** button.

An account that was only granted read access shows a **Read only** badge. Its mail can be read and searched, but Send, Reply, Archive, Move, Delete, Flag and answering invitations are turned off, with a note saying why. Grant the missing access in Settings to turn them on.

Archive, Move and Delete (to Trash) wait five seconds before they reach the provider, with an **Undo** button in the notice (press `z` to undo from the keyboard). The mail shows in its new folder at once. If only some of the mails could be moved, a notice says how many were left and to try again. The address bar follows the folder you are in (`#/email/folder/Projects`), so a reload or a bookmark comes back to it; a folder that no longer exists opens All inboxes with a notice. In Drafts and Sent the list shows who the mail went **To** instead of the sender, and a conversation in Snoozed says when it comes back. Image mail from a plain http address shows after you choose to show pictures, the same as https. Pictures that point at this computer or your local network never show, even after you choose to show pictures. A message built with thousands of parts or nested very deeply is not opened: it shows a short note in its place, and the rest of the conversation still shows.

Reply, Reply all and Forward open the composer filled in; Forward lists the files it takes along. The open mail is part of the page address, so the browser's Back closes it and a reload keeps it open. Move to Trash and Delete for good ask the provider to do it, and are recorded in the [audit log](https://omnikrux.com/docs/user/audit-and-settings).

## Folders

Under each account, the **+** next to the **Folders** label makes a folder (top level only). Built in folders come first, then your own folders from A to Z. The name cannot be empty, cannot repeat a folder of the account and cannot contain a slash. On IMAP the name uses plain letters and digits. Hover or focus a folder you made and use its **...** button, or right click it, to **Rename** or **Delete** it. Inbox, Sent, Drafts, Trash, Junk, Archive and Snoozed cannot be renamed or deleted, and neither can a folder with subfolders.

On Microsoft 365 and IMAP, Delete first moves every message in the folder to Trash, then removes the folder. If a message cannot be moved, the folder stays and a notice says what failed, so mail is never lost. On Gmail the folders are labels: deleting one removes only the label, the mail stays in All mail and nothing goes to Trash. On Microsoft 365 they are mail folders.

To file mail, drag a conversation from the list onto a folder of the same account in the left column; the folder highlights while you hover, and **Undo** works as for Move. A drop on another account, or on Flagged, Snoozed, Scheduled or Drafts, does nothing. From the keyboard, use the Move menu. In a wide window the open message is centered in the reading pane.

With a conversation open, bare keys do what the buttons do: `j` and `k` open the next or previous conversation, `r` replies, `a` replies to all, `e` archives, `#` deletes to Trash and `s` flags or unflags the conversation. They are ignored while you type, while a menu or dialog is open and with Ctrl, Alt or Cmd held; `?` lists every key. A person with the Viewer role on Email sees these buttons switched off with the reason, and opening a mailbox that was shared with them does not mark its mail read for the owner. In a long conversation the older mail you have already read folds to one line; click a line to open it.

## Search

Type in the search box (press `/` to jump to it). The hint under it shows what you can match: from, to, subject and has:attachment. Each part you search for shows as a chip you can remove. A line under the box shows the number of matches, and names an account that could not be searched, or not in time on a large IMAP account (then it says to narrow the search), with **Try again**. has:attachment looks at the newest 1,000 messages of each folder. The tabs above the results filter them without searching again. Search covers Inbox, Sent, Archive and every folder you made, but not Trash or Junk; while it runs the list says it is searching your folders. On IMAP, Inbox, Sent and Archive are searched first.

## Write

**Write** opens a draft on the provider. It is saved by itself every few seconds, so you can continue it from another client. Sending with an empty subject asks "Send without a subject?" first. **Send** closes the composer as soon as the draft is saved; a notice says Sending, then Sent. If the server does not confirm a send, the notice says the mail may have gone out and to check Sent; it is never sent again on its own. If the provider refuses it, the notice says why, the mail stays in Drafts and the writing box opens again with everything you had typed, including Bcc and attachments. Closing the box while the draft cannot be saved keeps it open and shows the error, so your text is not lost. With a file attached the draft saves every 30 seconds instead of every few, and always when you close or send. **Send** records the send in the audit log first, then sends through the account; if the audit log cannot be written, nothing is sent. An IMAP account sends through SMTP, which leaves no copy, so Email files one in the account's Sent folder; if the account has no Sent folder the notice says no copy was kept. Microsoft 365 and Gmail keep their own copy.

- **Send later** picks a time (quick choices or your own date and time). The mail waits as a draft on the provider and goes out when the time comes. The **Scheduled** view lists these as Waiting, Missed or Failed, with **Send now**, **Change time**, **Edit** and **Discard**. **Change time** keeps it one scheduled mail and sends it once, at the new time. A mail that may already have gone out, including one the server did not confirm, can be edited or discarded but not sent again; check Sent first. **Edit** takes the mail off the schedule and opens it for writing; use Send later again to schedule it, or close the box to keep it in Drafts. A mail up to one hour late still goes out, and you get a notice saying it was sent late. After one hour it is not sent: it stays in Scheduled, marked missed, until you send or discard it.
- **Snooze** moves a conversation to a Snoozed folder and brings it back to the top of the inbox, unread, at the time you chose. The Snoozed list groups conversations by the day they come back. A snoozed conversation says "Snoozed until ..." above the message, with an **Unsnooze** button, and the notice after snoozing has **Undo**.
- **Templates** are reply texts you insert at the cursor. Manage them from the reply templates entry in the left column. While writing, type `/` and the start of a template name to pick one: **Enter** or **Tab** inserts it, **Escape** keeps what you typed. Each account has its own **signature**, added when the mail is saved.

- **Send as** appears under From when the mailbox has more than one address. The mailbox's own address is first; a reply to a mail sent to another of its addresses starts from that one. Gmail lists the aliases Google accepts. For other accounts, the owner of the mailbox (or an Email admin) types the list in Settings, Email, Send from. Your mail server decides whether it lets you send from an address, and Microsoft may put the main address back. The server refuses an address that is not on the list, both when the draft is saved and when it is sent; if an address is taken off the list after you saved a draft, the send is refused with a sentence and the draft stays.
- **Make a task** (in the reading pane, for people who may use Calendar) makes a Calendar task from the mail. The title is the subject, cut to 200 characters, and everyone who can open Calendar sees it. The task links back to the mail; someone who cannot open that mailbox is told the mail is not in their mailboxes.

Scheduled mail and snoozed mail are run by the Email app itself, so Email has to be running at that time. If it was stopped, it catches up when it starts, under the same one hour rule.

## Meeting invitations

A message with a meeting invitation shows a card with **Accept**, **Tentative** and **Decline**. Microsoft 365 and Gmail answer through the provider; with IMAP the answer is sent as a standard calendar reply to the organizer. After you answer, the card shows your answer and **Change answer**, and it keeps showing it when you open the mail again. Changing an answer to Decline removes the event Calendar added.

With Calendar installed, accepting or answering Tentative to an invitation from an IMAP account also adds the event to a CalDAV calendar, and the card says where it went. Choose that calendar in Settings, Calendar; until you do, the card links there and nothing is lost. The event goes there only for people who may use that calendar's account; for anyone else the card asks to choose a calendar, so an invitation never lands in someone else's calendar. Answering the same invitation again, or a newer version of it, updates the event instead of adding a second one. Declining adds nothing. If Calendar does not answer, your answer still reaches the organizer and the card says the event was not added. When the organizer cancels a meeting Calendar added, the card offers **Remove from Calendar**; nothing is removed until you press it. Microsoft 365 and Gmail put the event in their own calendar, so the card only says it was added.

Email answers an invitation only when its organizer sent the mail (the From or Reply-To address). An invitation forwarded by someone else, or one naming an organizer who did not send it, shows the card but refuses the answer and says why; answer it from the organizer's own mail or in your calendar.

## On Today

Today lists meeting invitations you have not answered, and scheduled mails that did not go out (missed, failed or unsure), only from mailboxes you may open. A cancelled, answered or already finished invitation is not listed, and an updated one is listed once, at its new time. Today reads Email's own store and never waits for a mail server. An invitation answered in another program counts as answered only when its own mail says so.

## I have this

On a mailbox that more than one person may open, a button above the mail says **I have this**. Press it and your name shows on the conversation, in the list and in the reading pane, for everyone who shares the mailbox, so two people do not answer the same mail. **Give back** removes your name. When someone else has it, the button says **Take over**: Email first asks, naming that person, and only then moves the name to you. If two people press at the same moment, one gets it and the other sees whose it is. A new mail in the conversation or moving it to another folder keeps the name; a person who loses access to the mailbox loses the name too. Nothing changes on the mail server, and a mailbox only you can open shows no button. Taking, taking over and giving back are in the audit log with the account address, never the subject.

## What Email records

The audit log records sending mail, moving it to Trash, deleting it for good, answering an invitation, changes to the addresses a mailbox can send from, taking, taking over and giving back a conversation, changes to templates, and creating, renaming and deleting folders, with the account address and the number of recipients, never the text of a message.

## Limits in this version

- A conversation list is cut by date when an account is large: older mail loads with **Load more**.
- Microsoft 365 accounts first sync the last 60 days.
- When the server stops answering, a banner above the list says the list is the last copy and when it was taken.
- Without the UIDPLUS extension, an IMAP server expunges every mail marked deleted in the folder when you use Delete for good, not only the one you chose. Most servers have it; use Move to Trash on an old server.
