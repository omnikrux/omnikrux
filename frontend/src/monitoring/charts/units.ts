// Values in words people read: `213 ms`, `1.5 KiB`, `28.3%`, `1.4k req/s`. Three significant digits
// unless the panel asks for a number of decimals.

import type { Unit } from "../dashboards/schema";

export const NO_VALUE = "–";

/** `String(v)` without an exponent (1e-7 is 0.0000001, 1e22 is its digits). */
function plain(v: number): string {
  const t = String(v);
  if (!/e/i.test(t)) return t;
  if (Math.abs(v) >= 1) return BigInt(v).toString();
  const [mantissa, exponent] = v.toExponential().split("e");
  return v.toFixed(Math.min(100, (mantissa.split(".")[1]?.length ?? 0) - Number(exponent)));
}

/** Three significant digits (whole numbers from 100 up), or `decimals` places when given. */
function number(v: number, decimals: number | null): string {
  if (decimals !== null) {
    const t = v.toFixed(decimals);
    return /^-0(.0*)?$/.test(t) ? t.slice(1) : t; // a tiny negative reads 0, not -0
  }
  const a = Math.abs(v);
  if (a === 0) return "0";
  if (a >= 100) return plain(Math.round(v));
  return plain(Number(v.toPrecision(3)));
}

/**
 * The largest unit the value reaches, moved up one when rounding would print the next unit's size
 * (999.7 is "1k", not "1000").
 */
function pick(a: number, factors: number[], decimals: number | null): number {
  let i = 0;
  for (let j = factors.length - 1; j > 0; j--) {
    if (a >= factors[j]) {
      i = j;
      break;
    }
  }
  // Move up only when the next unit would also print as 1 or more (59.96 s stays "60 s", not "0.999 min").
  while (
    i < factors.length - 1 &&
    Math.abs(Number(number(a / factors[i], decimals))) * factors[i] >= factors[i + 1] * (1 - 1e-9) &&
    Math.abs(Number(number(a / factors[i + 1], decimals))) >= 1
  )
    i++;
  return i;
}

const SI_FACTORS = [1, 1e3, 1e6, 1e9, 1e12];
const SI_SUFFIX = ["", "k", "M", "G", "T"];
function si(v: number, decimals: number | null): string {
  const i = pick(Math.abs(v), SI_FACTORS, decimals);
  return number(v / SI_FACTORS[i], decimals) + SI_SUFFIX[i];
}

const TIME_FACTORS = [1e-6, 1e-3, 1, 60, 3600, 86400];
const TIME_UNITS = ["µs", "ms", "s", "min", "h", "d"];
function seconds(v: number, decimals: number | null): string {
  if (v === 0) return "0 ms";
  const i = pick(Math.abs(v), TIME_FACTORS, decimals);
  return `${number(v / TIME_FACTORS[i], decimals)} ${TIME_UNITS[i]}`;
}

const BYTE_FACTORS = [1, 1024, 1024 ** 2, 1024 ** 3, 1024 ** 4, 1024 ** 5];
const BYTE_UNITS = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
function bytes(v: number, decimals: number | null): string {
  const i = pick(Math.abs(v), BYTE_FACTORS, decimals);
  return `${number(v / BYTE_FACTORS[i], decimals)} ${BYTE_UNITS[i]}`;
}

/**
 * CPU in millicores while the largest value shown is under one core (`347 m`), else in cores.
 * `largest` is what the axis or tooltip shows, so one unit serves all of it; 0.9996 never prints
 * "1000 m" (it rounds up to cores).
 */
const inMillicores = (largest: number, decimals: number | null) =>
  Math.abs(largest) < 1 && Math.abs(Number(number(largest * 1000, decimals))) < 1000;

/**
 * `shared`: the largest magnitude among the values shown together (an axis, a tooltip), so they all
 * take one unit (only CPU cores has more than one way to read).
 */
export function formatValue(v: number | null, unit: Unit, decimals: number | null, shared?: number): string {
  if (v === null || !Number.isFinite(v)) return NO_VALUE;
  switch (unit) {
    case "none":
    case "short":
      return si(v, decimals);
    case "percent":
      return `${number(v, decimals)}%`;
    case "percentunit":
      return `${number(v * 100, decimals)}%`;
    case "s":
      return seconds(v, decimals);
    case "ms":
      return Math.abs(Number(number(v, decimals))) < 1000 ? `${number(v, decimals)} ms` : seconds(v / 1000, decimals);
    case "bytes":
      return bytes(v, decimals);
    case "Bps":
      return `${bytes(v, decimals)}/s`;
    case "reqps":
      return `${si(v, decimals)} req/s`;
    case "bps":
      return `${si(v, decimals)}b/s`;
    case "pps":
      return `${si(v, decimals)} pkt/s`;
    case "ops":
      return `${si(v, decimals)} ops/s`;
    case "iops":
      return `${si(v, decimals)} IOPS`;
    case "opm":
      return `${si(v, decimals)} ops/min`;
    case "rds":
      return `${si(v, decimals)} reads/s`;
    case "cores": {
      if (inMillicores(Math.max(Math.abs(v), shared ?? 0), decimals)) return `${number(v * 1000, decimals)} m`;
      const text = number(v, decimals);
      return `${text} ${text === "1" ? "core" : "cores"}`;
    }
  }
}
