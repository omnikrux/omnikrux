---
title: "Agent terminal"
---
# Agent terminal

The agent terminal runs terminals and agent programs (Codex, OpenCode, or one you add) on your server, in a terminal in the browser that only you can use. The program is already connected to OmniKrux, so you need no computer of your own with the agent on it. What an agent prepares waits for your review in the [assistant window](https://omnikrux.com/docs//user/assistant), like a change from any other agent.

OmniKrux ships no agent program. The maker's own installer downloads it into the terminal's home volume, and you sign in on the vendor's own screen with your own account. Its terms apply. OmniKrux never reads or keeps that sign-in. Check your AI provider's terms for how your plan may be used.

## Claude Code

Claude Code does not run in this terminal. Anthropic asks products that install or run Claude Code to accept its Commercial Terms, and OmniKrux has not accepted them. **Claude Code** is the last line on the **Programs** sheet, with a quiet button, **Use Claude Code**. It opens a notice that installs and starts nothing, and tells you how to use Claude Code on your own computer, connected to OmniKrux through MCP: create a token in **Settings, Connect your own agent**, run the command shown there in a terminal on your computer, and check it with `claude mcp list`. The notice links to [Anthropic's page](https://code.claude.com/docs/en/legal-and-compliance). If a Claude Code you installed yourself is already in the terminal's home volume, OmniKrux does not touch it.

## Turn it on

It is off unless you start it with its own profile, next to your OmniKrux install. First add `OMNIKRUX_JOIN_KEY_AGENTS=` with a random key of its own to `.env`, made like the other join keys, then run:

```bash
docker compose --profile agents up -d
```

Connecting a program to OmniKrux also needs the OmniKrux assistant app (profile `assistant` or `all`). The `all` profile leaves the agent terminal out. Until it runs, the **Agent terminal** page and **Settings, OmniKrux assistant, Connect your own agent** show this command with a copy button. Once it runs, the card there has an **Open** button. In a cluster, see [Install with Helm](https://omnikrux.com/docs/user/getting-started#install-with-helm).

## First visit

Only an OmniKrux administrator sees **Agent terminal** in the rail. The first visit goes step by step:

1. **This terminal is yours.** Select **Take this terminal**. The first administrator to do so owns it, and there is no password or code to enter.
2. **Open Agent terminal.** A terminal is ready to type in at once. For an agent program, open **Programs** from the **+** menu and select **Install** on its line. This downloads the program from its maker, and its line links to the maker's page.
3. **Connect to OmniKrux.** This makes a personal token named after the program, valid for 90 days, and gives it to the program. You never see it or type it. It also appears under **Connect your own agent**, where you can remove it.
4. **Start.** Codex opens in the terminal. Sign in on its own screen. Codex signs in with `codex login --device-auth`, which shows a link and a one-time code; turn on device code sign-in in your ChatGPT security settings first.

## Every day

Opening the page opens one terminal, ready to type in. Each terminal or program is a tab. The **+** after the last tab opens a new terminal in a new tab at once. The small arrow next to it opens a menu: **Terminal**, each installed program, and **Programs**. Ten can run at once, and they share the container's 4 GB memory limit (see below), so a few heavy programs can use it up.

A new tab never replaces what another pane shows. A terminal gets the lowest free number and keeps it ("Terminal", "Terminal 2"), so ending one does not rename the others. Double-click a tab or press F2 to rename it, drag a tab to move it, or, while the tab has focus, press Ctrl, Shift and Left or Right Arrow. Names and order are kept with the terminal, so a reload brings them back. A tab shown on screen is marked, the current one more strongly, and a tab whose program ended by itself says so.

The terminal fills the page and takes every key. To leave it for the tabs, press Alt and Up Arrow (with a split, from the top pane): the focus moves to the current tab. Left and Right Arrow change tab, and Enter goes back into the terminal.

To end a session, click the small **×** on its tab or middle-click the tab. The tab goes at once, with no question, and a notice over the bottom of the terminal says "Terminal 2 ended" with **Undo** for 5 seconds. Several ended together read "3 ended" with **Undo all**. The program stops after that, not before.

Inside a terminal, **Text size** (or Ctrl and plus, minus or 0) sets 10 to 20 points, kept per browser. **Find** (Ctrl, Shift and F) searches the output with next, previous and a count. Ctrl and click opens an http or https link in a new tab. A right click pastes when nothing is selected and copies when something is.

Sessions run on. Closing the tab, or going to another app, leaves them running; coming back shows the last 256 KB of output. A session ends when you end it, when the program quits (the tab keeps its last output and offers **Start again**), or 8 hours after the last viewer left. If the connection drops, the page reconnects by itself.

On a phone the terminal shows one pane, with the tabs scrolling along the top.

## Install what you need

You have no root, so installs go to your own home and last with its volume. `apk add ripgrep` (or any Alpine package), `apk del`, `apk update`, `apk upgrade`, `apk search`, `apk info` and `apk list` work on your own packages; anything else says in one line what it does here. `npm install -g` goes to `~/.local`, and `pip install --user` works. The image already has nano, vim, jq, less, ssh, make, Node.js, npm, pip, unzip, tar and procps. When a command is not found, the terminal suggests `apk search <name>`. There are no compilers. After OmniKrux moves to a newer Alpine version, the terminal says once: run `apk upgrade` to renew your packages. Temporary files go to `~/.cache/tmp`, emptied when the container starts, and installs stop when less than 1 GB is free on the volume.

## Programs

**Programs** (from the **+** menu) is a sheet with one line per program: name, version, state and one main button (**Install**, **Connect** or **Start**), the rest behind a menu. Installed programs come first, then the ones on offer (Codex and OpenCode), then **Add a program**, then Claude Code. After an install or an update finishes well, the same tab goes on: it starts the program, or gives a prompt. If it fails, the tab keeps the output and gives a prompt.

**Add a program** takes a name (1 to 40 characters), a start command (up to 500, one line) and, if you like, an install command. It is kept with the owner, up to 20, and you can edit or remove it. It starts as `bash -c <command>`. The audit records adding, changing, removing and starting by name, and never the command. A command that runs or installs Claude Code is refused with the notice above. Taking the terminal over deletes your own programs.

## As a window

Select **Open as a window** (the window button at the right of the toolbar) and the terminal floats over every page, like the assistant's window, and stays open while you go from app to app. Move it by its title bar, resize it from any edge, double-click the title bar for fullscreen, or use the buttons to minimize it to a pill, go fullscreen or close it. Closing with the **×** only hides the window: your terminals keep running, and the pill ("3 terminals") brings it back, as does Ctrl and the backquote key. The place and size are kept per browser. Only one place shows the terminal at a time: choosing **Agent terminal** while it is a window shows the terminal on the page and the window goes away.

Ctrl and the backquote key (the one under Esc) shows or minimizes the window from anywhere, even inside a terminal.

## Split screen

The **Split** button opens four arrows: up, left, right and down. The one you pick cuts the current pane in two on that side, up to four panes, and opens a new terminal in the new half at once, ready to type in. When a split is refused, a short notice says why (four panes are open, ten terminals are open, or the screen is too narrow). A session shows in one pane at most. Drag a tab onto a pane to show it there, or choose a tab while its pane is current. Drag a divider, or focus it and use the arrow keys. With several panes, a new tab goes into the current pane and the session it replaced stays as a tab, marked as not on screen. The small **×** in a pane's corner closes the pane and keeps its session as a tab, and ending a session closes its pane when another is open. Undo after ending a session puts it back in its own pane, split and all. The layout is kept while the browser tab stays open.

With no terminal open the page says "No terminals are open", with **New terminal** and **Programs**.

| Keys | What it does |
| --- | --- |
| Ctrl + ` | Show or minimize the terminal window |
| Ctrl + Shift + Arrow | In a terminal: split to the side the arrow points to. On a focused tab, Left and Right Arrow move the tab |
| Alt + Arrow | Go to the pane on that side. Alt + Up Arrow with no pane above goes to the tabs. With one pane, Alt + Left and Right switch to the previous and next program |
| Alt + Shift + Arrow | Move the divider that way |
| Ctrl + Shift + X | Fill the area with the current pane, again to put the others back |
| Ctrl + Shift + O | Open as a window, or put it back on the page |
| Ctrl + Shift + K | Close the current terminal (5 second Undo) |
| Ctrl + Shift + F | Find in the output |
| Ctrl + Shift + C, Ctrl + Shift + V | Copy and paste |
| Ctrl + C | Copies when text is selected, then clears the selection; otherwise it reaches the program |

Inside a terminal OmniKrux takes the keys with Alt or with Ctrl and Shift before the program sees them, so a program that uses one of them (some editors use Alt with an arrow) does not receive it. Ctrl + C reaches the program unless text is selected.

## What the programs are told

When you start Codex or OpenCode, OmniKrux writes a short text into its own instructions file in the terminal (`~/.codex/AGENTS.md`, or `~/.config/opencode/AGENTS.md` for OpenCode), between two marker lines. It says what OmniKrux is, which tools are connected, that changes wait for your review in the assistant window, and that the program should never print a token. Select **What it is told at the start** in a program's menu to read the exact text. Your own instructions go in the same file, outside the marker lines: only the text between them is replaced, and the rest of the file is never changed. If the file is a link or too large, it is left alone and the program starts anyway.

## Take it over

One person owns the terminal. Another administrator can take it over: type the owner's name to confirm. Taking over deletes the previous owner's sign-ins and files in the terminal's home, and cannot be undone.

## What it can reach

The terminal runs in its own container, `agents-shell`. It gets no OmniKrux key, no Docker socket and no host folder, only its home volume `agents-home`. It shares a network with nothing but the agent terminal app and the hub's public port (for MCP), and it reaches the internet to install the programs and talk to their providers. Docker cannot keep it off the host's own network: anything on your LAN that answers without a password, the terminal can reach, and on Docker Desktop so can ports the host serves only on `127.0.0.1`. Its limits are 4 GB of memory, 2 CPUs and 512 processes, shared by all sessions; change them with `OMNIKRUX_AGENTS_MEMORY`, `OMNIKRUX_AGENTS_CPUS` and `OMNIKRUX_AGENTS_PIDS`.

Only a browser signed in as the owner can open it, also with single sign-on. Personal tokens, other apps and other sites cannot reach it, and losing the administrator role or signing out closes an open terminal. The terminal asks for no password or code, so anyone at a browser signed in as the owner gets this command line: sign out on shared computers. The audit records setting it up, taking it over, installs, sessions opened and ended, and connections to OmniKrux. What you type and what the programs print is never logged or audited.

The programs reach OmniKrux's MCP at `http://localhost:8080` inside the terminal. If you set `OMNIKRUX_ALLOWED_HOSTS`, keep `localhost` in it.

## Turn it off and remove it

Stop only the terminal with `docker compose --profile agents rm --stop --force agents agents-shell`. OmniKrux itself keeps running, your sessions end, and the home volume stays. (`docker compose --profile agents down` would stop the hub too.) To delete the installed programs, their sign-ins and every file in the terminal, also remove the volume: `docker volume rm` the `agents-home` volume of your install. Then remove the connections under **Connect your own agent**, which revokes their tokens.

A connection lasts 90 days. When it runs out, or the program asks you to sign in to OmniKrux again, select **Connect again** in its menu: it makes a new token and revokes the one the terminal made before. Tokens you made yourself are never touched.
