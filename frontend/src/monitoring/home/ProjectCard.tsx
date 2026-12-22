import type { HealthOut, ProjectOut, SourceOut } from "../api/types";
import { DOT } from "../sidebar/Sidebar";

/** A health reading older than this is shown with its age, never as current. */
export const STALE_MS = 2 * 60_000;

export type Health = Record<string, HealthOut>;

/** "checked 5 min ago" for a reading older than two minutes; null for a fresh one or one never taken. */
export function ageNote(checkedAt: string | null, now: number): string | null {
  if (!checkedAt) return null;
  const age = now - Date.parse(checkedAt);
  if (!Number.isFinite(age) || age < STALE_MS) return null;
  const minutes = Math.floor(age / 60_000);
  return minutes >= 120 ? `checked ${Math.floor(minutes / 60)} h ago` : `checked ${minutes} min ago`;
}

export const firingWords = (n: number) => `${n} firing`;

export const STATE_WORDS = { up: "Up", down: "Can't be reached", unknown: "Not checked yet" } as const;

/** What a source's health reads as: a reading that was never taken is unknown, whatever the state says. */
export function stateOf(h: HealthOut | undefined): HealthOut["state"] {
  return h && h.checked_at ? h.state : "unknown";
}

/** The project's colour: its cluster's provider, or the project kind's. */
export function projectDot(p: ProjectOut): string {
  if (p.kind === "kubernetes" && p.cluster_provider && p.cluster_provider in DOT) return DOT[p.cluster_provider as keyof typeof DOT];
  return p.kind === "docker" || p.kind === "servers" ? DOT.onprem : DOT.custom;
}

export function kindLine(p: ProjectOut, clusterName: string | null): string {
  switch (p.kind) {
    case "kubernetes": return clusterName ? `Kubernetes · ${clusterName}` : "Kubernetes";
    case "docker": return "Docker host";
    case "servers": return "Servers";
    case "custom": return "Your own project";
  }
}

/** Counts of a set of sources by health: unknown is what was never checked or has no reading. */
export function summarize(sources: Pick<SourceOut, "id">[], health: Health): { up: number; down: number; unknown: number } {
  const out = { up: 0, down: 0, unknown: 0 };
  for (const x of sources) out[stateOf(health[x.id])] += 1;
  return out;
}
