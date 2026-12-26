// Alerts in words: states, where a rule runs, durations, the one-line sentence of a condition and
// the dry run's answer. Pure; imports types only (the chart chunk's unit table stays out, so the
// unit words are kept here).

import { clockText } from "../clockText";
import type { Unit } from "../dashboards/schema";
import type { DryRunOut, Engine, PeriodOut, TargetOut, TargetState, ToolKind } from "./api";
import type { PanelAlert } from "../dashboards/schema";
import { parseDuration } from "./limits";

export const STATE_LABEL: Record<TargetState, string> = {
  ok: "OK",
  pending: "Pending",
  firing: "Firing",
  no_data: "No data",
  unreachable: "Can't check",
  error: "Query error",
  paused: "Paused",
  // Never checked yet (OmniKrux's first check is due, or a tool hasn't loaded the rule): no state
  // has been read, so none is shown as current.
  waiting: "Not checked yet",
  not_applied: "Not applied",
};

/**
 * A threshold as a person writes it: no float noise (`0.30000000000000004` is `0.3`) and no
 * exponent (`1e-7` is `0.0000001`).
 */
export function numberText(n: number): string {
  if (!Number.isFinite(n)) return String(n);
  const clean = Number(n.toPrecision(15));
  const text = String(clean);
  if (!/e/i.test(text)) return text;
  if (Math.abs(clean) >= 1) return BigInt(clean).toString();
  const [mantissa, exponent] = clean.toExponential().split("e");
  const decimals = Math.min(100, Math.max(0, (mantissa.split(".")[1]?.length ?? 0) - Number(exponent)));
  return clean.toFixed(decimals);
}

/** A badge whose state is still being read from the server (nothing is known yet). */
export const STATE_READING = "Loading";

/** A state with what it says: `{label} · {message}`, or the message alone when it already
 * starts with the label ("Not checked yet: the first check runs within 1 min."). */
export function stateWithMessage(label: string, message: string | null | undefined): string {
  if (!message) return label;
  return message.startsWith(label) ? message : `${label} · ${message}`;
}

export type Tone = "ok" | "warn" | "bad" | "muted";

const TONE: Record<TargetState, Tone> = {
  ok: "ok",
  pending: "warn",
  firing: "bad",
  no_data: "muted",
  unreachable: "warn",
  // A query that fails isn't an alert firing: warn, never Firing's rose.
  error: "warn",
  paused: "muted",
  waiting: "muted",
  not_applied: "warn",
};

export const stateTone = (state: TargetState): Tone => TONE[state];

const WHERE: Record<ToolKind, string> = { prometheus_rule: "in Prometheus", loki_ruler: "in Loki" };

/** Where a target runs, in words: "checked by OmniKrux", "in Prometheus" or "in Loki". */
export function whereLabel(t: Pick<TargetOut, "engine" | "tool"> | { engine: Engine; tool: ToolKind | null }): string {
  return t.engine === "tool" && t.tool !== null ? WHERE[t.tool] : "checked by OmniKrux";
}

/** `45 s`, `12 min`, `3 h 5 min`, `2 d`: the largest unit that isn't zero and the one right
 * below it when that isn't zero (3 h 0 min 30 s is "3 h", never "3 h 30 s"). */
export function durationWords(seconds: number): string {
  let rest = Math.max(0, Math.round(seconds));
  const parts: string[] = [];
  for (const [size, word] of [[86400, "d"], [3600, "h"], [60, "min"], [1, "s"]] as const) {
    const n = Math.floor(rest / size);
    rest -= n * size;
    if (parts.length === 0) {
      if (n > 0) parts.push(`${n} ${word}`);
    } else {
      if (n > 0) parts.push(`${n} ${word}`);
      break;
    }
  }
  return parts.length ? parts.join(" ") : "0 s";
}

/** A state read earlier that a later refresh couldn't confirm: never shown as current. */
export const STATE_UNKNOWN = "Unknown";
/** `Couldn't refresh. Last known: Firing at 14:02:11.` (`atMs`: when it was read, ms since the epoch). */
export function notRefreshedWords(label: string, atMs: number): string {
  return `Couldn't refresh. Last known: ${label} at ${clockText(atMs)}.`;
}

/** `45s`, `12m`, `3h`, `2d`: the largest whole unit, for a list. */
export function sinceShort(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s >= 86400) return `${Math.floor(s / 86400)}d`;
  if (s >= 3600) return `${Math.floor(s / 3600)}h`;
  if (s >= 60) return `${Math.floor(s / 60)}m`;
  return `${s}s`;
}

// Written after the number; no word for a plain count or a fraction written as one.
const SUFFIX: Record<Unit, string> = {
  none: "",
  short: "",
  percent: "%",
  percentunit: "",
  s: " s",
  ms: " ms",
  bytes: " B",
  Bps: " B/s",
  reqps: " req/s",
  cores: " cores",
  bps: " b/s",
  pps: " pkt/s",
  ops: " ops/s",
  iops: " IOPS",
  opm: " ops/min",
  rds: " reads/s",
};

/** What is written after a threshold in `unit`: ` s`, `%`, ` req/s`; "" for a plain count. */
export const unitSuffix = (unit: Unit): string => SUFFIX[unit];

/** `Alert when any route is above 0.3 s for 5 min`; `the total` when it adds the series up; no
 * wait (`for` 0s) reads `right away`. */
export function sentence(
  alert: Pick<PanelAlert, "of" | "op" | "threshold" | "for">,
  opts: { seriesWord: string; unit: Unit },
): string {
  const subject = alert.of === "total" ? "the total" : `any ${opts.seriesWord}`;
  const seconds = parseDuration(alert.for) ?? 0;
  const wait = seconds === 0 ? "right away" : `for ${durationWords(seconds)}`;
  return `Alert when ${subject} is ${alert.op} ${numberText(alert.threshold)}${SUFFIX[opts.unit]} ${wait}`;
}

const LEGEND_LABEL = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/;

/** The first `{{label}}` of a legend, else `series`. */
export function seriesWord(legend: string): string {
  return LEGEND_LABEL.exec(legend)?.[1] ?? "series";
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = (n: number) => String(n).padStart(2, "0");

/**
 * A time beside a state or an event: `HH:MM` when it is today, else `D Mon HH:MM` (any other day,
 * before or after), in local time; "" for a time that can't be read. Both in ms since the epoch.
 */
export function clockWords(ms: number, now: number): string {
  if (!Number.isFinite(ms)) return "";
  const d = new Date(ms);
  const today = new Date(now);
  const clock = `${two(d.getHours())}:${two(d.getMinutes())}`;
  const sameDay = d.getFullYear() === today.getFullYear() && d.getMonth() === today.getMonth() && d.getDate() === today.getDate();
  if (sameDay) return clock;
  const year = d.getFullYear() === today.getFullYear() ? "" : ` ${d.getFullYear()}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${year} ${clock}`;
}

/** `HH:MM` today, `yesterday HH:MM`, else `D Mon HH:MM`, in local time. Seconds since the epoch. */
function whenWords(at: number, now: number): string {
  const d = new Date(at * 1000);
  const today = new Date(now * 1000);
  const clock = `${two(d.getHours())}:${two(d.getMinutes())}`;
  const dayOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((dayOf(today) - dayOf(d)) / 86_400_000);
  if (days === 0) return clock;
  if (days === 1) return `yesterday ${clock}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${clock}`;
}

function periodWords(p: PeriodOut): string {
  return p.ongoing ? "still going" : durationWords(p.end - p.start);
}

/** What the dry run found, in a sentence. `now` is seconds since the epoch, like `out.start`.
 * `across`: a group's projects that were counted, said at the end of the first sentence. */
export function dryRunSentence(out: DryRunOut, now: number, windowLabel = "6 hours", across?: number): string {
  const lead = `Over the last ${windowLabel} this would`;
  const where = across === undefined ? "" : ` (across ${across} project${across === 1 ? "" : "s"})`;
  const firingNow = out.firing_now ? " It is firing now." : "";
  if (out.fired === 0 || out.periods.length === 0) return `${lead} not have fired${where}.${firingNow}`;
  const last = out.periods.reduce((a, b) => (b.start > a.start ? b : a));
  const detail = `${whenWords(last.start, now)}, ${periodWords(last)}`;
  if (out.fired === 1) return `${lead} have fired once (${detail})${where}.${firingNow}`;
  return `${lead} have fired ${out.fired} times (last ${detail})${where}.${firingNow}`;
}
