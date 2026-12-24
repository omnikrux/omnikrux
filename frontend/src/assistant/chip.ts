import type { AssistantContext } from "../features/shell/assistant";

/** An id a person can read (a short name); opaque ids (uuids, "ready:…") are left out. */
const readable = (id?: string) => (id && id.length <= 24 && !/[:]|^[0-9a-f]{8}/i.test(id) ? id : undefined);

/** The chip text: "Kubernetes, Workloads: Deployment checkout, shop, prod-eu, 2 selected, filter: namespace shop". */
export function chip(c: AssistantContext | null, title: string, short = false): string {
  if (!c) return "";
  const head = [title, c.page].filter(Boolean).join(", ");
  if (short) return head;
  // A dashboard on the dashboard page is not "dashboard: dashboard Pods".
  const kind = c.ref?.kind?.toLowerCase() === c.page?.toLowerCase() ? "" : c.ref?.kind;
  const r = c.ref && [[kind, c.ref.name ?? readable(c.ref.id)].filter(Boolean).join(" "), c.ref.namespace, c.ref.cluster].filter(Boolean).join(", ");
  const f = Object.entries(c.filters ?? {}).filter(([, v]) => v).map(([k, v]) => `filter: ${k} ${v}`);
  return [r ? `${head}: ${r}` : head, c.selection?.length ? `${c.selection.length} selected` : "", ...f].filter(Boolean).join(", ");
}
