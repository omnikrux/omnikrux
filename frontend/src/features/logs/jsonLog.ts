import type { LogLine } from "../../api/types";
import { formatTs } from "./logTime";

export type JsonLine = Record<string, unknown>;

const TIME_KEYS = ["time", "ts", "timestamp", "@timestamp", "t"];
const LEVEL_KEYS = ["level", "severity", "lvl", "log.level"];
const MESSAGE_KEYS = ["msg", "message", "log", "event"];
const OWN_KEYS = new Set([...TIME_KEYS, ...LEVEL_KEYS, ...MESSAGE_KEYS]);
/** pino and bunyan write the level as a number. */
const NUMBER_LEVELS: Record<number, string> = { 10: "trace", 20: "debug", 30: "info", 40: "warn", 50: "error", 60: "fatal" };

const parsed = new WeakMap<LogLine, JsonLine | null>();

/** The line as a JSON object, or null when it is anything else. Each line is parsed once. */
export function parseLine(line: LogLine): JsonLine | null {
  let out = parsed.get(line);
  if (out === undefined) {
    out = null;
    if (line.text.startsWith("{")) {
      try {
        const value: unknown = JSON.parse(line.text);
        if (value !== null && typeof value === "object" && !Array.isArray(value)) out = value as JsonLine;
      } catch {
        // not JSON: it stays a plain line
      }
    }
    parsed.set(line, out);
  }
  return out;
}

export const mostlyJson = (lines: readonly LogLine[]) => lines.filter((l) => parseLine(l) !== null).length * 2 > lines.length;

/** A value as one cell shows it. */
export const shown = (v: unknown): string => (v === undefined ? "" : typeof v === "string" ? v : JSON.stringify(v));

const first = (o: JsonLine, keys: readonly string[]) => keys.map((key) => o[key]).find((v) => v !== undefined && v !== null && v !== "");

export function timeOf(o: JsonLine, stamped: string | null): string {
  const v = first(o, TIME_KEYS);
  // A number is seconds since 1970, or milliseconds.
  if (typeof v === "number") {
    const at = new Date(v < 1e11 ? v * 1000 : v);
    if (!Number.isNaN(at.getTime())) return formatTs(at.toISOString());
  }
  if (typeof v === "string") {
    // The column says UTC, so a time written with another offset is moved there first.
    const at = /[+-]\d\d:?\d\d$/.test(v) ? new Date(v) : null;
    return formatTs(at && !Number.isNaN(at.getTime()) ? at.toISOString() : v);
  }
  return stamped === null ? "" : formatTs(stamped);
}

export function levelOf(o: JsonLine): string {
  const v = first(o, LEVEL_KEYS);
  return (typeof v === "number" && NUMBER_LEVELS[v]) || shown(v);
}

/** The message; an object without one shows whole, so nothing is lost. */
export function messageOf(o: JsonLine, raw: string): string {
  const v = first(o, MESSAGE_KEYS);
  return v === undefined ? raw : shown(v);
}

/** The other fields the lines carry, for the picker. */
export function fieldsOf(lines: readonly LogLine[]): string[] {
  const keys = new Set<string>();
  for (const line of lines) for (const key of Object.keys(parseLine(line) ?? {})) if (!OWN_KEYS.has(key)) keys.add(key);
  return [...keys].sort();
}
