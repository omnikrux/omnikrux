// Reads an Uptime Kuma list (v1 export file or a plain list with the v2 column names) and says,
// row by row, what becomes a check and what is not taken over. Runs in the browser: channel
// passwords and tokens in the file are never put into what is sent, only the fields of CheckInput.

import type { Check, CheckInput } from "./api";

export const MAX_BYTES = 5 * 1024 * 1024;
export const MOST = 200;
/** Kuma 2 has no file export: this read-only command prints the list as JSON. */
export const KUMA2_COMMAND = `docker exec uptime-kuma sqlite3 -json /app/data/kuma.db "SELECT id, name, type, url, keyword, method, interval, active, upside_down, invert_keyword, ignore_tls, auth_method, accepted_statuscodes_json, push_token, basic_auth_user, headers FROM monitor"`;

export interface KumaRow {
  key: string;
  name: string;
  kind: "web" | "job" | null;
  /** Why it is not taken over, or why it is off by default (already there). */
  reason: string | null;
  input: CheckInput | null;
  /** Said before saving when the interval was changed to one OmniKrux has. */
  note: string | null;
  already: boolean;
}

type Raw = Record<string, unknown>;
const str = (x: unknown): string => (typeof x === "string" ? x : "");
const yes = (x: unknown) => x === true || x === 1 || x === "1";
const WEB_EVERY = [1, 5, 15, 60] as const;

/** 20 s becomes 1, 300 s 5, 2 h 60: the nearest of 1, 5, 15, 60 minutes, never zero. */
export function nearestMinutes(seconds: number): number {
  const m = seconds / 60;
  return WEB_EVERY.reduce((best, c) => (Math.abs(c - m) < Math.abs(best - m) ? c : best), 1 as number);
}

function listOf(text: string): Raw[] {
  let data: unknown;
  try { data = JSON.parse(text); } catch { throw new Error("This is not a JSON file. Use the export of Uptime Kuma 1, or the command for Uptime Kuma 2."); }
  const raw = Array.isArray(data) ? data : data !== null && typeof data === "object" ? (data as Raw).monitorList : null;
  const list = Array.isArray(raw) ? raw : raw !== null && typeof raw === "object" ? Object.values(raw as Raw) : null;
  if (!list) throw new Error("No list of monitors found in this file.");
  return list.filter((x): x is Raw => x !== null && typeof x === "object");
}

function accepted(m: Raw): string[] {
  const j = m.accepted_statuscodes_json ?? m.accepted_statuscodes;
  try { const v = typeof j === "string" ? JSON.parse(j) : j; return Array.isArray(v) ? v.map(String) : ["200-299"]; } catch { return ["200-299"]; }
}

function one(m: Raw, i: number, existing: Check[]): KumaRow {
  const name = (str(m.name).trim() || `Monitor ${i + 1}`).slice(0, 100);
  const type = str(m.type);
  const base = { key: `${i}`, name, input: null, note: null, already: false };
  const out = (reason: string): KumaRow => ({ ...base, kind: null, reason });
  const type_ok = type === "http" || type === "keyword" || type === "push";
  if (!type_ok) return out(`Type "${type || "unknown"}" is not taken over`);
  if (yes(m.upside_down) || yes(m.upsideDown)) return out("Upside down mode is not taken over");
  if (yes(m.invert_keyword) || yes(m.invertKeyword)) return out("An inverted keyword is not taken over");
  if (yes(m.ignore_tls) || yes(m.ignoreTls)) return out("Ignoring the certificate is not taken over");
  const method = str(m.method) || "GET";
  if (type !== "push") {
    if (method.toUpperCase() !== "GET") return out(`Method ${method} is not taken over, only GET`);
    const auth = str(m.authMethod) || str(m.auth_method);
    if (str(m.basic_auth_user) || str(m.basicAuthUser) || (auth && auth !== "null")) return out("A check with a password is not taken over");
    const headers = str(m.headers).trim();
    if (headers && headers !== "{}" && headers !== "null") return out("A check with headers is not taken over");
  }
  const paused = m.active === false || m.active === 0;
  const seconds = Number(m.interval) || 60;
  const input: CheckInput = type === "push"
    ? { kind: "job", name, every_minutes: Math.min(50400, Math.max(5, Math.round(seconds / 60))), grace_minutes: 30, severity: "critical", paused }
    : { kind: "web", name, url: str(m.url).trim(), every_minutes: nearestMinutes(seconds), severity: "critical", paused };
  if (input.kind === "web") {
    if (!/^https?:\/\//i.test(input.url ?? "")) return out("It has no http or https address");
    if ((input.url ?? "").length > 2000 || !URL.canParse(input.url ?? "")) return out("The address is not valid or too long");
    const codes = accepted(m);
    const single = codes.length === 1 && /^\d{3}$/.test(codes[0] ?? "") ? Number(codes[0]) : null;
    if (single !== null) input.expect_status = single;
    if (type === "keyword" && str(m.keyword)) input.expect_text = str(m.keyword).slice(0, 200);
  }
  const already = existing.some((c) => c.name === name && (input.kind === "job" ? c.kind === "job" : c.kind === "web" && c.url === input.url));
  const wanted = input.kind === "job" ? Math.round(seconds / 60) : seconds / 60;
  const changed = input.every_minutes !== wanted;
  const note = changed ? `Every ${seconds >= 3600 ? `${seconds / 3600} h` : seconds >= 60 ? `${seconds / 60} min` : `${seconds} s`} becomes every ${input.every_minutes} min` : null;
  return {
    ...base, kind: input.kind, input, note, already,
    reason: already ? "Already there with the same name and address" : null,
  };
}

/** Throws a sentence for the screen when the file cannot be read. */
export function readKuma(text: string, existing: Check[]): KumaRow[] {
  if (text.length > MAX_BYTES) throw new Error("This file is larger than 5 MB.");
  return listOf(text).map((m, i) => one(m, i, existing));
}
