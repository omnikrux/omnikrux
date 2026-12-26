// The words of the incident screens, in one place so the list, the page and Today say the same.

import { durationWords } from "../alerts/format";
import type { EventKind, Incident, Severity } from "./api";

export const NO_INCIDENTS = "No incidents. One opens when a critical alert fires, or open one yourself.";
export const NO_ROLE = "You can read incidents here. Taking one, adding a note or closing it needs the Operator role in Monitoring.";
export const NOBODY_TOLD = "Nobody is told yet. Choose how.";
export const NOBODY_TOLD_OTHERS = "Nobody is told yet. An admin can choose how.";

export const SEVERITY_WORDS: Record<Severity, string> = { critical: "Critical", warning: "Warning", info: "Info" };

/** The state as a short sentence: who has it, or that nobody does. */
export function stateWords(i: Pick<Incident, "state" | "taken_by">): string {
  if (i.state === "fixed") return "Closed";
  return i.state === "taken" && i.taken_by ? `${i.taken_by} is on it` : "Nobody has it yet";
}

/** "Open for 28 min" while it lasts, "Lasted 30 min" when it is over. */
export function timeWords(i: Pick<Incident, "opened_at" | "closed_at">, now: number): string {
  const from = Date.parse(i.opened_at);
  if (i.closed_at) return `Lasted ${durationWords((Date.parse(i.closed_at) - from) / 1000)}`;
  return `Open for ${durationWords(Math.max(0, now - from) / 1000)}`;
}

export const EVENT_WORDS: Record<EventKind, string> = {
  fired: "Fired", opened: "Opened", told: "Told", not_told: "Not told", took: "Taken", note: "Note", silenced: "Silenced",
  silence_ended: "Silence ended", ok: "Back to normal", firing_again: "Firing again", also_down: "Also down", cant_check: "Can't check",
  severity: "How bad", rule_deleted: "Rule deleted", closed: "Closed",
};

/** The `take` button for this person, or null: it is theirs, it is closed, or they may not press it. */
export function takeAction(i: Pick<Incident, "state" | "taken_by">, me: string | null, operator: boolean): "take" | "over" | null {
  if (!operator || i.state === "fixed") return null;
  if (i.state === "nobody") return "take";
  return i.taken_by && i.taken_by === me ? null : "over";
}
