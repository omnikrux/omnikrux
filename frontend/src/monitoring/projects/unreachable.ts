import type { HealthOut, LinkOut } from "../api/types";
import { stateOf } from "../home/ProjectCard";

/**
 * The cluster every failing source fails for, when each says it can't reach that very cluster
 * (the server's words, `Can't reach {cluster}, so …`); any other reason keeps its own line.
 */
export function unreachableCluster(links: LinkOut[], health: Record<string, HealthOut>, nameOf: (id: string) => string | null): string | null {
  const failing = links.filter((l) => stateOf(health[l.source_id]) === "down");
  // One link that answers (or has not been checked) is enough to keep each link's own reason.
  if (failing.length === 0 || failing.length < links.length) return null;
  const ids = new Set(failing.map((l) => l.source_cluster_id ?? null));
  const id = ids.size === 1 ? [...ids][0] : null;
  const name = id === null ? null : nameOf(id);
  if (name === null) return null;
  return failing.every((l) => (health[l.source_id]?.message ?? "").startsWith(`Can't reach ${name}, so `)) ? name : null;
}
