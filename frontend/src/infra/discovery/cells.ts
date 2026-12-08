import type { CellValue, Column, Row } from "./api";

export const cellText = (v: CellValue | undefined): string =>
  v === null || v === undefined || v === "" || (Array.isArray(v) && v.length === 0) ? "none"
    : typeof v === "boolean" ? (v ? "Yes" : "No") : Array.isArray(v) ? v.join(", ") : typeof v === "number" ? v.toLocaleString() : v;

/** The columns of a type with no view of its own, used when the answer names none. */
export const GENERIC: Column[] = [
  { key: "native_id", label: "Id or ARN" }, { key: "region", label: "Region" }, { key: "account_id", label: "Account" },
  { key: "state", label: "State" }, { key: "tags", label: "Tags" }, { key: "created_at", label: "Created" },
];

/** What a column shows: the typed cell when there is one, else the row's own field of that name. */
export function valueOf(row: Row, key: string, accounts: Map<string, string>): CellValue {
  if (key in row.cells) return row.cells[key];
  if (key === "account_id" || key === "account") return accounts.get(row.account_id) ?? row.account_id;
  if (key === "tags") return Object.entries(row.tags).map(([k, v]) => `${k}=${v}`);
  if (key === "region") return row.region ?? "global";
  if (key === "created_at" || key === "created") return row.created_at ? new Date(row.created_at).toLocaleDateString() : null;
  if (key === "native_id") return row.native_id;
  if (key === "state") return row.state;
  return null;
}
