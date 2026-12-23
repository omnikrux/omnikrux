---
title: "Add a source by hand"
---
# Add a source by hand

Use **Add a source by hand** in the setup, or **Add a source** on the **Sources** page. Fill in:

- **Type**: Prometheus-compatible, Loki or Alertmanager (see [Alertmanager sources and channels](https://omnikrux.com/docs/user/monitoring/alerts#alertmanager-sources-and-channels)).
- **How to get this**: the form opens with numbered steps for the chosen type, a command to check the address from a terminal and a link to the maker's page. The Grafana and alert contact forms have the same box.
- **Address**: the tool's URL, for example `http://prometheus.example:9090`. Use `https://` for a tool with TLS. If the tool is served under a path prefix, include it.
- **Name**: optional. Left empty, OmniKrux names the source after its type and host.
- **Authentication**: how OmniKrux signs in.
  - **None**: no sign-in.
  - **Basic**: a **User name** and **Password**.
  - **Bearer token**: a **Token**, sent as an `Authorization: Bearer` header.
  - **API key header**: a **Header name** (for example `X-API-Key`) and the **Key**.
  - **Client certificate (mTLS)**: a **Client certificate (PEM)** and a **Client key (PEM)**.
- **Custom headers**: extra headers sent with every request. Use **Add header** (up to 20) and **Remove**. Header values are treated as secrets.
- **CA certificate (PEM, optional)**: trust a private certificate authority for an `https://` address.

**Test connection** asks the tool a simple question and reports what it answered, including its version. An address that answers but isn't the kind of tool you picked (a web page, say) is told apart from one that doesn't answer: the words say so and name the type to choose instead. Changing the type clears an earlier test result, and the name is filled in from the type and host until you write your own. In a source's edit form, **Test connection** tries the address and sign-in as typed, with any saved secret you left empty, and stores nothing. **Save source** stores it (in setup, the button is **Use this source** and the source is stored with the project).

Passwords, tokens, keys and header values are stored encrypted and are never shown again. When you edit a source, a saved secret shows "Saved. Leave empty to keep it."; leave the field empty to keep it, or type a new value to replace it. A source's type and how it is reached can't change after it is saved; add a new source instead. If you change a source's address to another host, port or scheme, its saved sign-in and headers are not sent there: enter them again. Addresses that are cloud metadata or link-local (such as 169.254.169.254) are refused, and answers over 8 MB are cut off with a message. A source found inside a cluster is reached through that cluster's connection, so its address and sign-in aren't edited here.

The **Sources** page and a source's own page say where each source stands in the same words: **Up**, **Not checked yet** (while it reads **Checking…**), **Can't be reached** or, for an address that answers as something else, **Answers, but not as …**. When a source lives in a cluster OmniKrux can't reach, the words name the cluster instead of the tool: "Can't reach {cluster}, so {name} can't be read. Check that the cluster is running. If it's gone for good, remove it in Settings." Removing a cluster in Settings shows a review first (see [Rename, unlink and delete](https://omnikrux.com/docs/user/monitoring/rename-and-delete)). A source's page opens as a read view: its type, its address or the service it is reached through inside a cluster, its sign-in (only whether each secret is set, never the secret), its headers and CA certificate, its state and the projects that use it, with **Edit**, **Test connection** and **Delete source…**. **Edit** opens the form in place; **Cancel** or Escape goes back to the read view. Names of sources, projects and groups are unique whatever their case ("Shop" and "shop" can't both exist). A source isn't saved with a CA or client certificate that can't be read, and a CA certificate on an http address is marked as not used.
