// The words of the Websites tab: what a check is doing, said the way a person would say it.

import { clockTime } from "../alerts/page/words";
import type { Check } from "./api";

export const NO_CHECKS = "Watch a website with only its address, or a job that calls OmniKrux when it has run. OmniKrux tells who is on call when the website stops answering or the call does not come.";
export const NEEDS_ADMIN = "Adding, changing or removing a website or a job needs the Admin role in Monitoring.";
/** What the job said when it called `/fail`; the server writes the same words. */
export const JOB_SAID = "The job said that it failed";

const MIN = 60_000;
/** "5 minutes ago", "2 hours ago", "3 days ago". */
export function agoWords(iso: string, now: number): string {
  const m = Math.max(0, Math.floor((now - Date.parse(iso)) / MIN));
  if (m < 1) return "just now";
  if (m < 60) return `${m} ${m === 1 ? "minute" : "minutes"} ago`;
  if (m < 2880) return `${Math.floor(m / 60)} ${m < 120 ? "hour" : "hours"} ago`;
  return `${Math.floor(m / 1440)} days ago`;
}

/** "every hour", "every day", "every 90 minutes". */
export function everyWords(minutes: number): string {
  if (minutes === 60) return "every hour";
  if (minutes === 1440) return "every day";
  if (minutes === 10080) return "every week";
  return `every ${minutes} minutes`;
}

/** The copy the job runs: it calls the address, and `/fail` when it failed. */
export const curlLine = (address: string): string => `curl -fsS -m 10 --retry 5 "${address}"`;

const DAY = 86_400_000;

/** Whole days until the certificate ends (0 or less once it has). */
export const daysLeft = (iso: string | null, now: number): number | null => (iso ? Math.floor((Date.parse(iso) - now) / DAY) : null);

export const daysWords = (days: number): string => (days <= 0 ? "The certificate has ended" : `Certificate ends in ${days} ${days === 1 ? "day" : "days"}`);

/** The state as one short sentence, for the row and the details. */
export function stateWords(c: Check, now: number): string {
  if (c.paused) return "Paused";
  if (c.kind === "job") {
    if (c.state === "failing") return c.last_error === JOB_SAID ? JOB_SAID : `Late since ${clockTime(c.state_since ?? c.last_at ?? "")}`;
    return c.last_at ? `Called ${agoWords(c.last_at, now)}` : "Waiting for the first call";
  }
  if (c.state === "new") return c.last_at && c.last_error ? "The first look failed, it is tried again" : "Not checked yet";
  if (c.overdue) return `Not checked since ${clockTime(c.last_at ?? "")}`;
  if (c.state === "failing" && c.behind) return `Down, behind ${c.behind}`;
  if (c.state === "failing") return `Not answering since ${clockTime(c.state_since ?? c.last_at ?? "")}`;
  if (c.state === "cert_soon") return daysWords(daysLeft(c.cert_ends_at, now) ?? 0);
  return "Answers";
}

/** Which pill colour the incident styles give it: red, amber or quiet. */
export const pillState = (c: Check): "nobody" | "taken" | "fixed" =>
  c.paused || c.overdue || c.state === "new" ? "fixed" : c.state === "failing" ? "nobody" : c.state === "cert_soon" ? "taken" : "fixed";
