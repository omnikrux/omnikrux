// What GET /api/changes answers, and every word the timeline says about it.

import { sentenceOf } from "../audit/labels";
import type { AuditRecord } from "../../api/types";

export interface Field { field: string; before: string | null; after: string | null }
export interface Place { kind: "cluster" | "environment" | "server"; id: string; name: string }
export interface Change {
  id: string; source: "seen" | "omnikrux"; at: string; after: string | null; action: string; place: Place | null;
  kind: string; namespace: string | null; name: string | null; by: string | null; what: Field[]; record: AuditRecord | null;
}
export interface Gap { from: string; to: string; why: string | null }
export interface Watched extends Place { state: string; why: string | null; blind: string[]; first: string; gaps: Gap[] }
export interface ChangesReply { changes: Change[]; next_before: string | null; places: Watched[]; audit: "included" | "not_allowed"; keep_days: number }

/** The hub's words for a cluster nothing was ever reported on: its `first` is not a watched moment. */
export const NOT_REPORTED = "The Kubernetes app has not reported on this cluster yet.";
/** The hub gives a removed place no gap up to now, so the screen says it in a line. */
export const REMOVED = "It was removed from OmniKrux.";
export const NAMES_FOR_AUDITORS = "Changes made through OmniKrux are listed with names only for people with the Auditor role.";
/** True for both: nothing added yet, and nothing this person may see. */
export const NOTHING_WATCHED = "There is no cluster, cloud environment or server to show you. OmniKrux watches them once they are added, and you see the ones you have access to.";

const clock = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
export const dayWords = (iso: string) => new Date(iso).toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" });
export const dateTime = (iso: string) => `${new Date(iso).toLocaleDateString([], { day: "numeric", month: "long" })}, ${clock(Date.parse(iso))}`;

/** "10:02", or with the day when it is not the day of `like`. */
const timeNear = (iso: string, like: string) => (dayWords(iso) === dayWords(like) ? clock(Date.parse(iso)) : dateTime(iso));

export const timeWords = (c: Pick<Change, "at" | "after">) =>
  c.after ? `between ${timeNear(c.after, c.at)} and ${clock(Date.parse(c.at))}` : clock(Date.parse(c.at));

export const gapWords = (place: string, g: Gap) => `OmniKrux did not see ${place} from ${dateTime(g.from)} to ${timeNear(g.to, g.from)}`;
/** A gap that starts at `first` means the watching did not start then. */
export const firstWords = (p: Watched) =>
  p.gaps.some((g) => g.from === p.first)
    ? `Nothing is known about ${p.name} before ${dateTime(p.first)}.`
    : `Watching ${p.name} since ${dateTime(p.first)}. Earlier changes are not known.`;

export function fieldWords(f: Field): string {
  if (f.before !== null && f.after !== null) return `${f.field} went from ${f.before} to ${f.after}`;
  if (f.after !== null) return `${f.field} is now ${f.after}`;
  if (f.before !== null) return `${f.field} was ${f.before}`;
  return `${f.field} changed`;
}

/** The row's sentence, and the field lines it does not already say. */
export function told(c: Change): { sentence: string; fields: Field[] } {
  if (c.record) return { sentence: sentenceOf(c.record), fields: c.what };
  const thing = `${c.kind} ${c.name ?? ""}`.trim() + (c.namespace ? ` in ${c.namespace}` : "");
  if (c.what.length === 1) return { sentence: `${thing}: ${fieldWords(c.what[0])}`, fields: [] };
  return { sentence: `${thing} ${c.action === "restarted" ? "restarted" : `was ${c.action}`}`, fields: c.what };
}

/** `named`: the reader may see who used OmniKrux. Without it, a cluster change seen there may be OmniKrux's own. */
export function whoWords(c: Change, named: boolean): string {
  if (!named && c.source === "seen" && c.place?.kind === "cluster") return c.by ? `With ${c.by}` : "Through OmniKrux or outside it";
  if (c.record) return `${c.record.actor}, through OmniKrux`;
  if (c.source === "omnikrux") return "Through OmniKrux";
  return c.by ? `Outside OmniKrux, with ${c.by}` : "Outside OmniKrux";
}

export function changesHash(f: { place?: string; since?: string; until?: string; range?: string }): string {
  const q = new URLSearchParams(Object.entries(f).filter((e): e is [string, string] => !!e[1])).toString();
  return q ? `#/changes?${q}` : "#/changes";
}
