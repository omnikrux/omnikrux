import type { Cluster, KindInfo, ResourceRow } from "../../api/types";
import { kindSearchAliases, matchTier, subsequence } from "../palette/commands";
import { kindTitle, type Territory } from "../territories/model";

export type HomeResult =
  | { group: "Clusters"; cluster: Cluster }
  | { group: "Kinds"; kind: KindInfo }
  | { group: "Pods"; row: ResourceRow; cluster: Cluster }
  | { group: "Find"; kind: KindInfo; text: string };

function ranked<T>(q: string, items: T[], words: (item: T) => readonly string[], aliases?: (item: T) => readonly string[]): T[] {
  return items.map(item => ({ item, tier: matchTier(q, words(item), aliases?.(item)) }))
    .filter((hit): hit is { item: T; tier: number } => hit.tier !== null)
    .sort((a, b) => a.tier - b.tier).slice(0, 8).map(hit => hit.item);
}

const lowered = new WeakMap<ResourceRow, string>();
const lowerName = (row: ResourceRow) => { let s = lowered.get(row); if (s === undefined) lowered.set(row, s = row.name.toLowerCase()); return s; };

/** The same tiers as `matchTier` for one name, without lowercasing or splitting it again per search. */
function nameTier(q: string, name: string): number | null {
  if (name === q) return 0;
  if (name.startsWith(q) || (name.includes(q) && name.split(/[^a-z0-9]+/).some(w => w.startsWith(q)))) return 1;
  return subsequence(q, name) ? 2 : null;
}

const PODS_SHOWN = 8;

/** Uses only the pods already watched for the cards; searching never opens another watch. */
export function searchHome(query: string, ctx: { clusters: Cluster[]; kinds: KindInfo[]; pods: Territory[]; pinned: readonly string[] }): HomeResult[] {
  const q = query.trim();
  if (!q) return [];
  const clusters: HomeResult[] = ranked(q, ctx.clusters, c => [c.name]).map(cluster => ({ group: "Clusters", cluster }));
  // The key carries the API group (…aquasecurity.github.io): loose letter matching over it buries pods.
  const kinds: HomeResult[] = ranked(q, ctx.kinds, k => [kindTitle(k), k.plural_label, k.plural, k.kind, k.label, ...k.short_names, ...((matchTier(q, [k.key]) ?? 2) < 2 ? [k.key] : [])], kindSearchAliases)
    .map(kind => ({ group: "Kinds", kind }));
  const lq = q.toLowerCase();
  const tiers: HomeResult[][] = [[], [], []];
  scan: for (const t of ctx.pods) {
    if (t.state !== "ready") continue;
    for (const row of t.rows) {
      const tier = nameTier(lq, lowerName(row));
      if (tier === null || tiers[tier].length >= PODS_SHOWN) continue;
      tiers[tier].push({ group: "Pods", row, cluster: t.cluster });
      if (tiers[0].length >= PODS_SHOWN) break scan; // nothing can rank above eight exact names
    }
  }
  const pods = tiers.flat().slice(0, PODS_SHOWN);
  const served = new Map(ctx.kinds.filter(k => k.clusters.length > 0).map(k => [k.key, k]));
  // Deployments and services are always offered, as the placeholder says: no watch holds their names here, so Find opens the kind filtered by the text.
  const keys = [...new Set([...ctx.pinned, "deployments.apps", "services"])];
  const find: HomeResult[] = keys.filter(key => key !== "pods" && served.has(key)).slice(0, 8)
    .map(key => ({ group: "Find", kind: served.get(key)!, text: q }));
  return [...clusters, ...kinds, ...pods, ...find];
}
