---
title: "Rename, unlink and delete"
---
# Rename, unlink and delete

- Use **Rename** beside a project's or group's name to change it.
- **Unlink** removes a project's link to a source. The source stays on the Sources page. Before it unlinks, OmniKrux lists the dashboards and alert rules of the project that read from that source, so you can see what will stop working. You can still unlink.
- On the Sources page, each source has **Test**, **Edit** and **Delete**.

Deleting always shows a review first, and nothing is removed until you confirm.

- **Delete project…** lists the dashboards that go with it (each with its number of saved versions), the sources it created that go with it, the sources it created that other projects still use (these stay), the other sources that are only unlinked, and the groups it leaves. If something changes while the review is open, OmniKrux asks you to review again and changes nothing.
- **Delete source** lists the projects that lose it, and the dashboards and alert rules that stop getting data from it (each with its project or group). A dashboard or rule that falls back to another source of the same type in its project isn't listed.
- **Delete group** says that its projects stay as they are, and names the group's dashboards, which go with it.

A source a project did not create, or that another project still uses, is never removed together with a project.
