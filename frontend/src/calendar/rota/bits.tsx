import { useIsFetching, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { PersonOut, PtoKind, Role } from "../api/types";
import { fromZoned, iso, zonedParts } from "../time";
import styles from "../Calendar.module.css";
import css from "./OnCall.module.css";

const two = (n: number) => String(n).padStart(2, "0");
const opts = (zone: string, o: Intl.DateTimeFormatOptions) => ({ timeZone: zone, ...o });

/** "Mon 7 Dec 09:00" */
export const when = (at: Date | string, zone: string) =>
  new Date(at).toLocaleString("en-GB", opts(zone, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })).replace(/,/g, "");
/** "Mon 09:00" */
export const wkTime = (at: Date | string, zone: string) =>
  new Date(at).toLocaleString("en-GB", opts(zone, { weekday: "short", hour: "2-digit", minute: "2-digit" })).replace(/,/g, "");
/** "Thu 24 Dec" for a date with no zone. */
export const dayText = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).replace(/,/g, "");
/** "24 h", "3 days", "2 d 6 h" */
export function lengthText(ms: number): string {
  if (ms < 3_600_000) return `${Math.max(1, Math.round(ms / 60_000))} min`;
  const h = Math.round(ms / 3_600_000);
  if (h <= 24) return `${h} h`;
  const d = Math.floor(h / 24), r = h % 24;
  return r ? `${d} d ${r} h` : `${d} days`;
}
export const ROLE_NAMES: Record<Role, string> = { primary: "Primary", secondary: "Secondary" };
export const PTO_NAMES: Record<PtoKind, string> = { vacation: "Vacation", national: "National day", sick: "Sick", other: "Other" };
/** One colour per type: the class sets --pto, which every PTO band, bar, meter and legend dot reads. */
export const ptoTone = (k: PtoKind) => styles[`t_${k}`];

/** Local "YYYY-MM-DDTHH:MM" of an instant, and back. */
export const stamp = (at: Date | string, zone: string) => { const p = zonedParts(new Date(at), zone); return `${iso(p.y, p.m, p.d)}T${two(p.h)}:${two(p.min)}`; };
export const valid = (local: string) => /^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(local);
export const instant = (local: string, zone: string) => {
  const [d, t] = local.split("T");
  const [y, m, day] = d.split("-").map(Number);
  const [h, min] = t.split(":").map(Number);
  return fromZoned(y, m, day, h, min, zone);
};

/** Tags and symbols never count: "Ben <b>" is "B". */
export const initials = (name: string) => name.replace(/<[^>]*>/g, " ").split(/\s+/).map(w => w.replace(/[^\p{L}\p{N}]/gu, "")[0]).filter(Boolean).slice(0, 2).join("").toUpperCase();

/** True while any of these lists has not answered yet (so an empty list is not shown as empty too early). */
export function useLoading(...keys: string[]): boolean {
  const client = useQueryClient();
  useIsFetching({ queryKey: ["calendar"] }); // only to render again when a request ends
  return client.getQueryCache().findAll({ queryKey: ["calendar"] }).some(q => keys.includes(String(q.queryKey[1])) && q.state.status === "pending");
}

/** Set by a page that sends the reader to People and PTO to add someone: that page opens the Add person form once. */
export const intent = { addPerson: false };

/** "Primary Mon 7 Dec 00:00 to Mon 7 Dec 09:00, Primary ... and 2 more": the first `max` overlaps by name, then the count. */
export function overlapList(items: { role: Role; start: Date; end: Date }[], zone: string, max = 3): string {
  const names = items.slice(0, max).map(c => `${ROLE_NAMES[c.role]} ${when(c.start, zone)} to ${when(c.end, zone)}`);
  return items.length > max ? `${names.join(", ")} and ${items.length - max} more` : names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0] ?? "";
}
const COLOURS = ["var(--okx-green)", "var(--okx-blue)", "var(--okx-violet)", "var(--okx-warning)", "var(--okx-cyan)"];
/** A steady colour per person, from their id. */
export function colourOf(id: string | null | undefined): string {
  if (!id) return "var(--okx-text-muted)";
  let h = 0;
  for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return COLOURS[h % COLOURS.length];
}
export function Avatar({ id, name, size = 30 }: { id: string | null | undefined; name: string; size?: number }) {
  return <span className={css.av} aria-hidden="true" style={{ "--c": colourOf(id), width: size, height: size, fontSize: Math.round(size * 0.44) } as CSSProperties}>{initials(name)}</span>;
}

const COPY_ICON = <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="5" y="5" width="9" height="9" rx="2" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M11 3.2V3a1.5 1.5 0 0 0-1.5-1.5h-6A1.5 1.5 0 0 0 2 3v6a1.5 1.5 0 0 0 1.5 1.5h.3" fill="none" stroke="currentColor" strokeWidth="1.4" /></svg>;

/** A copy button that says "Copied" for a moment. The text goes to the clipboard only. */
export function Copy({ text, label, show }: { text: string; label: string; show?: boolean }) {
  const [said, setSaid] = useState<"" | "Copied" | "Couldn't copy">("");
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const say = (s: typeof said) => { setSaid(s); clearTimeout(timer.current); timer.current = setTimeout(() => setSaid(""), 1500); };
  const copy = () => {
    const clip = typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    if (!clip) return say("Couldn't copy");
    clip.writeText(text).then(() => say("Copied"), () => say("Couldn't copy"));
  };
  return (
    <button type="button" className={show ? css.cp : css.cpIcon} aria-label={label} title={said || label} onClick={copy} data-done={said === "Copied"}>
      {show ? <span>{text}</span> : COPY_ICON}
      <span aria-live="polite" className={css.cpSaid}>{said}</span>
    </button>
  );
}

export const personLine = (p: PersonOut | undefined) => [p?.role, p?.is_me ? "Me" : ""].filter(Boolean).join(", ");
