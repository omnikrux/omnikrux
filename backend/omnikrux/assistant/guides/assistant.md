---
title: "OmniKrux assistant"
---
# OmniKrux assistant

The OmniKrux assistant is a window you open from any app with Alt+A, or from the command palette. It knows the app you are in and what is on the page, and it can prepare changes for you. The window never applies a change itself. Every change waits there until you review it and apply it. Your own agent can apply changes only if you allow it. [What the assistant can do](https://omnikrux.com/docs/user/assistant-actions) lists, app by app, what it reads and prepares.

It also knows these guides. Ask it how to do something in OmniKrux and it looks the answer up in the guides on its own copy, with no internet needed, tells you the menu path and links the page it used. The link shows under the answer as the source. If the guides do not cover your question, it says so instead of guessing. This works for everyone who can open the window, whatever apps they may read. Your own agent (see below) gets the same two read-only tools, `docs_search` and `docs_read`.

## Set up a provider

The assistant needs a model. Open **Settings**, then **OmniKrux assistant**, and pick a tile under **Turn the OmniKrux assistant on** (or choose **Add a provider** once one exists). A provider is the service the assistant's questions go to. Choose its kind:

- **OpenAI compatible**, for any server with the OpenAI API, hosted or your own gateway;
- **Anthropic**;
- **ChatGPT plan**, to use your own ChatGPT plan (see below);
- **Ollama**, **LM Studio** or **llama.cpp**, for models that run on a machine or network you control.

Each kind shows its steps in the form: where to get a key, and which address to type. Give it a name and an address. For a model on the machine OmniKrux runs on, the address is already filled in as `http://host.docker.internal:11434` for Ollama (and the same host for LM Studio and llama.cpp), not `localhost`, which would be OmniKrux itself. A wrong or unreachable address fails with a plain reason that says what to type. The key is stored encrypted and shown only by its last four characters. Leave the key empty for a model that needs none.

For Ollama, set the context length to 16k: in the Ollama app open **Settings** and move **Context length** to 16k, or start the server with `OLLAMA_CONTEXT_LENGTH=16384`. 16k is enough, and a very large value fills memory. When Ollama has a model loaded with far more context than that, or too little for the assistant's tools, the model's row says so in one sentence.

When you add a provider, OmniKrux checks it. It lists the models and says what each one can do: use native tools, use tools through the prompt, or use no tools. You can change the tools setting of a model yourself. A failed check shows its reason, and **Check again** tries once more. You can turn a provider off, or remove it. Conversations stay when a provider is removed.

An administrator adds team providers. For each one they choose **Where it runs**, on this machine or on your own network, and they can set a monthly token cap, counted for everyone together or per person. Each model can have a price in US dollars per million tokens, one for what is sent and one for what the model writes; whoever may change the provider types it, and the change is audited. The usage list then shows about how much each person spent this month, and how many tokens had no price, which are never counted as free. A ChatGPT plan has no price per token. If the administrator turns on **People may add their own provider** under **Rules for everyone**, each person can also add a provider that only they use.

A model that runs on this machine or your own network (Ollama, LM Studio or llama.cpp) has to be added by an administrator, also when it is only for them. In the form an administrator chooses **Where it runs**, and can change it later from the provider's menu. If you are not an administrator and pick one of these kinds, the form says so before you press **Add**: ask an administrator, or choose a service on the internet.

### Use your ChatGPT plan

Under **Your own subscription**, pick **ChatGPT plan** and press **Continue with ChatGPT**. You sign in at OpenAI, and the assistant's answers then use your own ChatGPT plan, with no API key. It is a provider only you can use: an administrator cannot make it a team provider, and nobody else sees it.

- It works when OmniKrux runs on your own computer and you open it there, at `localhost` or `127.0.0.1`. On a shared server the button stays off and the form points you to an API key instead.
- Your questions, and the data the assistant reads for you, go to OpenAI.
- ChatGPT credits can be spent here too. You set or stop that in ChatGPT under **Settings**, then **Usage**. The provider's row and the usage limit message link to it as **Manage usage**.
- When the plan's limit is reached the window says so, keeps the text that had arrived, and links to **Manage usage**. When OpenAI ends the sign-in, the row shows **Sign in again**, which must be the same account.
- **Remove** stops the assistant using it and asks OpenAI to end the access. You can also remove it in ChatGPT's settings.

Until a provider is on, the window asks you to add a model. Changes your own agent prepared (see below) can still be reviewed without one.

## The window

- **Chat** is where you ask. Press Enter to send, or Shift+Enter for a new line. Tick **Ask without this page** to send only the app's name, not the page you are looking at.
- **Model** picks the provider and model for the conversation, when more than one is on.
- **Conversation** starts a new one, renames the current one or deletes it. Deleting removes the conversation for good. Changes it prepared stay.
- **Changes** appears when two or more changes are waiting, oldest first.
- **Before and after** appears when a dashboard change is waiting, and shows its panels before and after.
- **Stop** ends an answer that is still coming.
- Minimizing the window to its pill keeps a running answer and the text you typed.

Under the box, a line says whether your question goes to a provider on your network or to a remote service, and how many tokens you have used this month. A turn stops after 8 rounds of reading and answering, or after 10 tool calls in one round.

## Review the changes it prepares

When the assistant prepares a change, a card appears. It shows the title, the app and the place, and what would change: the value before and the value after. **Prepared after reading** lists what the assistant read first, and when.

- **Review change** opens the review sheet. It shows why the assistant prepared the change and what it read. Read it, then apply it or cancel. If the plan has changed since the assistant prepared it, the sheet says so. Read the changes again before you apply.
- **Dismiss** removes the card.
- **Production** marks a change to a production environment. **Deletes or removes** marks a change that removes something.
- A change that the window can apply has **Review change**. A card without that button only shows what would change.
- If you can only view, the card says **You can view only**. An operator or administrator can apply.
- A change that is not reviewed within 24 hours expires.
- Each person can have at most 50 changes waiting for review. At that limit the assistant asks you to review the waiting ones first.

When you apply a change, the conversation keeps one line where it happened: **Applied**, the change's name (a link to what it made, where there is a page for it), the time and **Undo**. **Undo** asks the assistant to prepare the reverse of an applied change from its old values. You review and apply it like any other change.

A next step the assistant planned starts by itself and shows as **Planned next:**; if it could not start, select **Try again**. Reads are summed up in one line ("Read Monitoring 6 times, Kubernetes once") that opens to the list, and a read that failed stays on its own line. Answers say where the information comes from and when it was read.

## What leaves your network

- The assistant reads with your rights. It sees what you can see and nothing more.
- Secrets are masked before the model sees them. This covers the data of Kubernetes Secrets, the values of environment variables and ConfigMap entries whose names look secret, password and token fields, and tokens, Bearer values and passwords that appear in logs. A change that tries to send a masked value back is refused. A draft keeps the real values, and the model never sees them.
- A local provider receives everything the assistant reads for your question. A remote provider receives only the data of the apps it is allowed to see.
- Mail and calendar contents go to a remote provider only after consent is recorded with the provider's **May read mail and calendar** switch (an administrator for a team provider, the owner for a personal one). Consent can be withdrawn. It stops on the next question.
- Conversations are kept for 30 days by default. An administrator sets the number of days under **Rules for everyone**. 0 keeps nothing: chats are not saved, and every stored conversation is deleted. Saving 0, or a lower number that deletes stored conversations, asks you to confirm first.
- A provider key is never shown again after you add it.

## Connect your own agent (MCP)

You can let an agent you already use, such as Claude Code, Codex CLI or VS Code with Copilot, read OmniKrux as you. The agent signs in to your own account on your own computer, and OmniKrux never sees that sign-in. Check your AI provider's terms for how your plan may be used.

Everyone who has access to the Assistant can connect their own agent. The agent's token holds at most your own role in the Assistant, so it is never more than you can do: Operator if you are an operator, otherwise Viewer. You can have up to 10 connected agents. Administrators see every token under **Settings**, then **Access**.

1. Open **Settings**, then **OmniKrux assistant**, and go to **Connect your own agent**. The same four steps are listed there.
2. Choose the client, give the connection a name, and select **Connect**.
3. Select **Copy setup** now. The token is shown once. It lasts 90 days.
4. Paste the setup where the note above it says. The copied command for a terminal agent uses `--scope user`, so it works from any folder, not only the one where you ran it.
5. Start a new session of the agent and ask it a first question, such as `Using omnikrux, which pods are failing?`. The panel offers one for an app you can read, with a **Copy question** button. The agent then sees the tools of the apps it may read.

Each agent has a group named **What** followed by the agent's name. It holds a **Read** box for each app (Kubernetes, Monitoring, Cloud, Security, Compliance, Email and Calendar) and a **Prepare changes** box. A new agent may read every app except Email and Calendar, and it cannot prepare changes. The person who connected the agent can change these boxes at any time.

In each app it may read, the agent sees what you can see there now, and never more than its own role: an agent with a Viewer token reads as a viewer even where you are an administrator. When you lose access to an app, the agent loses it at once.

A person whose role only reads sees **Prepare changes** off and disabled, because an agent cannot prepare changes for them. Preparing changes also needs the operator role.

The personal token works only for the agent. It does not open the assistant window or any other part of the assistant.

A change from your agent waits for you unless you turn off **Ask me before applying changes** (see [when an agent applies changes](https://omnikrux.com/docs/user/assistant-actions#ask-me-before-applying-changes)). A waiting change appears as a card in the window, and its **Prepared after reading** line names the agent. Review and apply it there, like any other change. With no model connected, the pill still says how many changes wait and opens the window with the cards and their **Review change** buttons; only the question box stays off. The window stays open after the last change until you close it.

For a bigger screen, the same assistant is also a full page: see [Chat](https://omnikrux.com/docs/user/chat).

To remove a connection, select **Remove**. Its token is revoked at once, and the agent stops working.

## Agent terminal

The agent terminal runs Codex or a plain shell for you inside your OmniKrux install, already connected to OmniKrux. It has its own page: [Agent terminal](https://omnikrux.com/docs//user/agent-terminal).
