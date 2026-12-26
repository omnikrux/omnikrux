// The words and small sums of the Servers screens: a state in plain words, the same few numbers for
// a server that reports itself and one a Prometheus knows.

import { clockTime } from "../alerts/page/words";
import type { PromServer, Server } from "./api";

export const SELF = "Reports itself";
export const NO_SERVERS_YET = "Servers you add show here, with how busy each one is and whether it still reports. Add one with a small program, or read the ones a connected Prometheus already knows.";
export const NODE_EXPORTER_HELP = "OmniKrux reads machines that run node_exporter, and its systemd option shows failed services. Connect the Prometheus that scrapes them under Sources, and they list here.";
export const RANGE_NAMES = ["1 hour", "24 hours", "7 days", "30 days"] as const;
export const RANGE_HOURS = [1, 24, 168, 720] as const;

export type Tone = "ok" | "bad" | "wait" | "paused";
export interface Row {
  key: string;
  name: string;
  source: string;
  tone: Tone;
  state: string;
  cpu: number | null;
  memory: number | null;
  disk: number | null;
  load: number | null;
}

export const percent = (n: number | null | undefined) => (n == null ? "unknown" : `${Math.round(n)}%`);
export const load = (n: number | null | undefined) => (n == null ? "unknown" : n.toFixed(2));

export function stateWords(s: Pick<Server, "state" | "paused" | "state_since">): string {
  if (s.paused) return "Paused";
  if (s.state === "waiting") return "Waiting for the first report";
  if (s.state === "silent") return `Silent since ${s.state_since ? clockTime(s.state_since) : "a while"}`;
  return "Reporting";
}

const ratio = (pair: (number | null)[] | undefined) => (pair && pair[0] != null && pair[1] ? (100 * pair[0]) / pair[1] : null);

export function ownRow(s: Server): Row {
  const old = s.state === "silent"; // the last report is old: no figure of it is shown as now
  const disks = (s.latest.disks ?? []).map((d) => (d.used != null && d.total ? (100 * d.used) / d.total : null));
  const fullest = disks.reduce<number | null>((a, b) => (b == null ? a : a == null || b > a ? b : a), null);
  return {
    key: `own:${s.id}`,
    name: s.name,
    source: SELF,
    tone: s.paused ? "paused" : s.state === "ok" ? "ok" : s.state === "silent" ? "bad" : "wait",
    state: stateWords(s),
    cpu: old ? null : (s.latest.cpu ?? null),
    memory: old ? null : ratio(s.latest.memory),
    disk: old ? null : fullest,
    load: old ? null : (s.latest.load?.[0] ?? null),
  };
}

export function promRow(p: PromServer, source: string, sourceId: string): Row {
  return {
    key: `prom:${sourceId}:${p.instance}:${p.job}`,
    name: p.host,
    source,
    tone: p.up === false ? "bad" : "ok",
    state: p.up === false ? "Not answering" : p.up === null ? "Known, state unknown" : "Answering",
    cpu: p.cpu,
    memory: p.memory,
    disk: p.disk,
    load: p.load1,
  };
}

/** Trouble first, then by name. */
export const byTrouble = (a: Row, b: Row) =>
  Number(b.tone === "bad") - Number(a.tone === "bad") || a.name.localeCompare(b.name);

export function bytes(n: number | null | undefined): string {
  if (n == null) return "unknown";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${u[i]}`;
}
