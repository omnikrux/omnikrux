// The words of the Websites tab: what a check is doing, said the way a person would say it.

import { clockTime } from "../alerts/page/words";
import type { Check } from "./api";

export const NO_CHECKS = "Watch a website with only its address. OmniKrux tells who is on call when it stops answering, and shows when its certificate is about to end.";
export const NEEDS_ADMIN = "Adding, changing or removing a website needs the Admin role in Monitoring.";

const DAY = 86_400_000;

/** Whole days until the certificate ends (0 or less once it has). */
export const daysLeft = (iso: string | null, now: number): number | null => (iso ? Math.floor((Date.parse(iso) - now) / DAY) : null);

export const daysWords = (days: number): string => (days <= 0 ? "The certificate has ended" : `Certificate ends in ${days} ${days === 1 ? "day" : "days"}`);

/** The state as one short sentence, for the row and the details. */
export function stateWords(c: Check, now: number): string {
  if (c.paused) return "Paused";
  if (c.state === "new") return "Not checked yet";
  if (c.overdue) return `Not checked since ${clockTime(c.last_at ?? "")}`;
  if (c.state === "failing") return `Not answering since ${clockTime(c.state_since ?? c.last_at ?? "")}`;
  if (c.state === "cert_soon") return daysWords(daysLeft(c.cert_ends_at, now) ?? 0);
  return "Answers";
}

/** Which pill colour the incident styles give it: red, amber or quiet. */
export const pillState = (c: Check): "nobody" | "taken" | "fixed" =>
  c.paused || c.overdue || c.state === "new" ? "fixed" : c.state === "failing" ? "nobody" : c.state === "cert_soon" ? "taken" : "fixed";
