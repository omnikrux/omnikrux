import type { CalendarOut } from "./api/types";

const KIT = ["var(--okx-green)", "var(--okx-blue)", "var(--okx-cyan)", "var(--okx-violet)", "var(--okx-warning)"];

/** Each calendar gets the next colour of the kit, so events can be told apart whatever the provider reports. */
export function distinctColours(calendars: CalendarOut[]): Record<string, string | null | undefined> {
  return Object.fromEntries(calendars.map((c, i) => [c.key, KIT[i % KIT.length]]));
}
