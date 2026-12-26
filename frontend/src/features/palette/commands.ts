import type { KindInfo, ResourceRow } from "../../api/types";
import { isKeyed, type RowAction } from "../actions/tools";
import { capsOf } from "../chrome/shortcuts";
import { DEFAULT_PINNED } from "../settings/pinnedKinds";
import { kindTitle, rowTitle } from "../territories/model";

/** The fixed groups, and any group an app names for its search results ("Mail", "Findings"). */
export type CommandGroup = "Actions" | "Create" | "Views" | "Go to" | KindGroup | (string & {});

export type KindGroup = "Pinned" | "Workloads" | "Network" | "Config" | "Storage" | "Cluster" | "Custom resources";

export interface Command {
  id: string;
  label: string;
  /** Said after the label, quieter: a kind's full key. */
  hint?: string;
  group: CommandGroup;
  /** What else it answers to: plural, kind, key and short names for a kind. */
  keywords: string[];
  aliases?: readonly string[];
  /** Its keycaps, for an action that also has a key on the row. */
  keys?: readonly string[];
  run: () => void;
}

/** The selected row, as the palette offers actions on it. */
export interface SelectedRow {
  row: ResourceRow;
  kind: KindInfo;
  /** The cluster's name, so the palette says where an action lands. */
  clusterName: string;
  /** What the row offers (`rowActions`). */
  actions: readonly RowAction[];
}

/** Somewhere else in OmniKrux: an app or a cluster. */
export interface Place { id: string; label: string; keywords: string[]; run: () => void; /** Its heading; "Go to" when absent ("People", "Settings"). */ group?: string }

export interface CommandContext {
  /** Every kind some cluster serves. */
  kinds: readonly KindInfo[];
  pinned?: readonly string[];
  onKind: (key: string) => void;
  selected: SelectedRow | null;
  /** Runs an action on the selected row the way its key would: the same forms and reviews. */
  onRowAction: (action: RowAction) => void;
  onAudit?: () => void;
  onSettings?: () => void;
  onNewTab?: () => void;
  onCloseTab?: () => void;
  /** Opens the port-forwards menu; absent while there are none. */
  onForwards?: () => void;
  /** Opens an empty New from YAML; absent outside Kubernetes. */
  onNewYaml?: () => void;
  places?: readonly Place[];
}

/** Groups in the order an empty palette lists them. */
export const KIND_GROUP_ORDER: readonly KindGroup[] = ["Pinned", "Workloads", "Network", "Config", "Storage", "Cluster", "Custom resources"];
export const GROUP_ORDER: readonly CommandGroup[] = ["Actions", "Create", "Views", "Go to", ...KIND_GROUP_ORDER];
/** The groups kind mode (`:`) shows. */
export const KIND_GROUPS: ReadonlySet<CommandGroup> = new Set<CommandGroup>(KIND_GROUP_ORDER);

const BY_PLURAL: Record<string, KindGroup> = {};
for (const [group, plurals] of [
  ["Workloads", "pods deployments statefulsets replicasets daemonsets jobs cronjobs horizontalpodautoscalers replicationcontrollers poddisruptionbudgets helm-releases"],
  ["Network", "services endpoints endpointslices ingresses ingressclasses networkpolicies"],
  ["Config", "configmaps secrets resourcequotas limitranges serviceaccounts"],
  ["Storage", "persistentvolumeclaims persistentvolumes storageclasses volumeattachments csidrivers csinodes csistoragecapacities volumesnapshots"],
] as const) for (const plural of plurals.split(" ")) BY_PLURAL[plural] = group;

export function kindSearchAliases(kind: KindInfo): readonly string[] {
  return kind.key === "poddisruptionbudgets.policy" ? ["PodDistributionBudget"] : [];
}

/** A kind lives in one group: Pinned when it is pinned, else its category. */
export function kindGroup(k: KindInfo, pinned: readonly string[] = DEFAULT_PINNED): KindGroup {
  if (pinned.includes(k.key)) return "Pinned";
  return k.builtin ? BY_PLURAL[k.plural] ?? "Cluster" : "Custom resources";
}

/** Pins first in pin order, then each category in title order. */
function kindOrder(a: KindInfo, b: KindInfo, tabs: readonly string[]): number {
  const ga = kindGroup(a, tabs);
  const gb = kindGroup(b, tabs);
  if (ga === "Pinned" && gb === "Pinned") return tabs.indexOf(a.key) - tabs.indexOf(b.key);
  return GROUP_ORDER.indexOf(ga) - GROUP_ORDER.indexOf(gb) || kindTitle(a).localeCompare(kindTitle(b));
}

/** "Scale web…": an ellipsis where a form or a review comes first. */
const ACTION_LABEL: Record<RowAction, (name: string) => string> = {
  details: (n) => `Details of ${n}`,
  yaml: (n) => `YAML of ${n}`,
  logs: (n) => `Logs of ${n}`,
  pinLogs: (n) => `Pin logs of ${n}`,
  previousLogs: (n) => `Previous logs of ${n}`,
  shell: (n) => `Shell in ${n}`,
  workloadLogs: (n) => `Logs of ${n}'s pods`,
  reveal: (n) => `Keys of ${n}`,
  edit: (n) => `Edit ${n}…`,
  scale: (n) => `Scale ${n}…`,
  restart: (n) => `Restart ${n}…`,
  rollback: (n) => `Roll back ${n}…`,
  cordon: (n) => `Cordon ${n}…`,
  uncordon: (n) => `Uncordon ${n}…`,
  drain: (n) => `Drain ${n}…`,
  nodeShell: (n) => `Shell on node ${n}…`,
  portForward: (n) => `Port-forward ${n}…`,
  delete: (n) => `Delete ${n}…`,
  evict: (n) => `Evict ${n}…`,
  suspend: (n) => `Suspend ${n}…`,
  resume: (n) => `Resume ${n}…`,
  run_now: (n) => `Run ${n} now…`,
  argo_refresh: (n) => `Refresh ${n}…`,
  argo_sync: (n) => `Sync ${n}…`,
  flux_reconcile: (n) => `Reconcile ${n} now…`,
};

export function buildCommands(ctx: CommandContext): Command[] {
  const out: Command[] = [];
  const sel = ctx.selected;
  if (sel) {
    const title = rowTitle(sel.row);
    for (const action of sel.actions) {
      out.push({
        id: `action:${action}`,
        label: ACTION_LABEL[action](title),
        group: "Actions",
        keywords: [action, title, sel.row.name, sel.kind.label, sel.row.kind],
        keys: isKeyed(action) ? capsOf(action) : undefined,
        run: () => ctx.onRowAction(action),
      });
    }
  }
  if (ctx.onNewYaml) out.push({ id: "action:new-yaml", label: "New from YAML", group: "Create", keywords: ["create", "apply", "yaml", "new"], keys: capsOf("newYaml"), run: ctx.onNewYaml });
  if (ctx.onAudit) out.push({ id: "view:audit", label: "Audit log", group: "Views", keywords: ["audit", "history", "changes"], run: ctx.onAudit });
  if (ctx.onSettings) out.push({id:"view:settings",label:"Settings",group:"Views",keywords:["settings","preferences","pinned kinds"],run:ctx.onSettings});
  if (ctx.onNewTab) out.push({id:"view:new-tab",label:"New tab",group:"Views",keywords:["new tab"],run:ctx.onNewTab});
  if (ctx.onCloseTab) out.push({id:"view:close-tab",label:"Close tab",group:"Views",keywords:["close tab"],run:ctx.onCloseTab});
  if (ctx.onForwards) {
    out.push({ id: "view:forwards", label: "Port-forwards", group: "Views", keywords: ["forwards", "ports"], run: ctx.onForwards });
  }
  for (const p of ctx.places ?? []) out.push({ ...p, id: `view:go:${p.id}`, group: p.group ?? "Go to" });
  const pins = ctx.pinned ?? DEFAULT_PINNED;
  const kinds = [...ctx.kinds].sort((a, b) => kindOrder(a, b, pins));
  for (const k of kinds) {
    out.push({
      id: `kind:${k.key}`,
      label: kindTitle(k),
      hint: k.key,
      group: kindGroup(k, pins),
      keywords: [k.plural_label, k.plural, k.kind, k.label, k.key, ...k.short_names],
      aliases: kindSearchAliases(k),
      run: () => ctx.onKind(k.key),
    });
  }
  return out;
}

export const MAX_RESULTS = 50;

/** Whether `q`'s letters appear in `text` in order. */
export function subsequence(q: string, text: string): boolean {
  let i = 0;
  for (const ch of text) if (ch === q[i] && ++i === q.length) return true;
  return q.length === 0;
}

/** Exact keyword or short name, a prefix or a word start, alias prefix, then the query's letters in order. */
export function matchTier(query: string, keywords: readonly string[], aliases?: readonly string[]): number | null {
  const q = query.trim().toLowerCase();
  const words = keywords.map((w) => w.toLowerCase());
  if (words.some((w) => w === q)) return 0;
  const parts = words.flatMap((w) => [w, ...w.split(/[^a-z0-9]+/)]);
  if (parts.some((w) => w.startsWith(q))) return 1;
  if (aliases?.some((alias) => alias.toLowerCase().startsWith(q))) return 1.5;
  if (words.some((w) => subsequence(q, w))) return 2;
  return null;
}

/**
 * The commands that match, best first: an exact short name (or name), then a prefix, alias, or the
 * query's letters in order; ties keep their order. At most 50 matches; an empty query keeps them in order (all of them in kind mode).
 */
export function rankCommands(query: string, cmds: readonly Command[]): Command[] {
  const q = query.trim().toLowerCase();
  // An empty query lists everything in kind mode (87 kinds); the mixed palette stays short.
  if (q === "") return cmds.some((c) => !KIND_GROUPS.has(c.group)) ? cmds.slice(0, MAX_RESULTS) : [...cmds];
  const scored: [number, Command][] = [];
  for (const c of cmds) {
    const t = matchTier(q, [c.label, ...c.keywords], c.aliases);
    if (t !== null) scored.push([t, c]);
  }
  return scored
    .sort((a, b) => a[0] - b[0])
    .slice(0, MAX_RESULTS)
    .map(([, c]) => c);
}
