import type { AssistantContext } from "../features/shell/assistant";

/** The chip text: "Kubernetes, Workloads: Deployment checkout, shop, prod-eu, 2 selected, filter: namespace shop". */
export function chip(c: AssistantContext | null, title: string, short = false): string {
  if (!c) return "";
  const head = [title, c.page].filter(Boolean).join(", ");
  if (short) return head;
  const r = c.ref && [[c.ref.kind, c.ref.name ?? c.ref.id].filter(Boolean).join(" "), c.ref.namespace, c.ref.cluster].filter(Boolean).join(", ");
  const f = Object.entries(c.filters ?? {}).filter(([, v]) => v).map(([k, v]) => `filter: ${k} ${v}`);
  return [r ? `${head}: ${r}` : head, c.selection?.length ? `${c.selection.length} selected` : "", ...f].filter(Boolean).join(", ");
}
