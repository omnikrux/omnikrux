import type { CellValue } from "./api";

/** An unknown value stays blank: "none" or "off" would claim something that was not read. */
export const cellText = (v: CellValue | undefined): string =>
  v === null || v === undefined ? "" : typeof v === "boolean" ? (v ? "Yes" : "No") : Array.isArray(v) ? v.join(", ") : typeof v === "number" ? v.toLocaleString() : v;

/** The server's cell as the table shows it. A bucket with no region is not read; anything else without one is global. */
export function valueOf(type: string, key: string, v: CellValue | undefined): CellValue | undefined {
  if (key === "region" && v === null && type !== "s3:bucket") return "global";
  if (key === "created" && typeof v === "string") return new Date(v).toLocaleDateString();
  if (key === "age" && typeof v === "number") return `${v.toLocaleString()} ${v === 1 ? "day" : "days"}`;
  return v;
}
