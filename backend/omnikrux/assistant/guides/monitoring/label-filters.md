---
title: "Label filters"
---
# Label filters

Each link between a project and a source has a filter. On the project's page, every source has a **Filter** field. Edit it and press **Save filter**; the page confirms with "Filter saved." and the next query uses it.

- Write matchers like `cluster="prod-east"`, separated by commas. The operators are `=`, `!=`, `=~` and `!~`, and braces around the whole filter are optional. An empty filter means no filter: the project sees everything on that source. A filter can't select by metric name.
- For a Kubernetes project, OmniKrux fills in the filter when it can tell one is needed. It looks at the labels that usually name a cluster (`cluster`, `cluster_name`, `k8s_cluster_name`, `kubernetes_cluster`). When one has several values and one of them is this cluster's name, the filter keeps that value, and the field says why. A source that runs inside the cluster holds only its data and needs no filter. If a source holds several clusters and none is named like yours, the filter stays empty and OmniKrux asks you to set it.
- An automatic filter is only a suggestion. You can change it at any time, and your change is kept.
- Projects of other kinds start with no filter.
- A filter that selects nothing in its source is said at once: a moment after you stop typing, OmniKrux asks the source one small question and, only when it proves the answer, says "Nothing in {source} matches this filter. Check the label names and values." A source that can't answer says nothing, because a failed check proves nothing.

**Check data** on a source in a project page reports how many metrics and labels the project can see through its filter (for a Loki source, how many labels). Use it to confirm that a filter keeps what you expect. The count belongs to the saved filter: it goes away when you edit or save the filter, so check again afterwards. When nothing at all is visible the line turns amber and says "Nothing in {source} is visible to this project. Check the filter." While the filter field itself says nothing matches the text in it, no count is shown beside it. **Unlink** says **Unlinked {name}.** with **Undo** for a few seconds, and "Filter saved." fades after a few seconds. A source inside the project's own cluster never carries the warning about mixing clusters.
