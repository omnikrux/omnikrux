import type { Decision } from "../drift/api";

// shortcut: finds blocks by braces, skipping strings, comments and heredocs; the server rewrites and checks the code, so a wrong range only shows in the plan.
const bare = (line: string) => line.replace(/"(?:\\.|[^"\\])*"/g, '""').replace(/(#|\/\/).*$/, "").replace(/\/\*.*?\*\//g, "");
const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** First and last line (from 0) of `resource "type" "name"`, or null. A RegExp name matches the label by pattern. */
export function blockRange(text: string, type: string, name: string | RegExp): [number, number] | null {
  const lines = text.split("\n");
  const head = new RegExp(`^\\s*resource\\s+"${escape(type)}"\\s+"${typeof name === "string" ? escape(name) : name.source}"\\s*\\{`);
  const start = lines.findIndex(l => head.test(l));
  if (start < 0) return null;
  let depth = 0, tag: string | null = null;
  for (let i = start; i < lines.length; i++) {
    if (tag !== null) { if (lines[i].trim() === tag) tag = null; continue; }
    tag = /<<-?\s*([A-Za-z_]\w*)\s*$/.exec(lines[i])?.[1] ?? null;
    const code = bare(lines[i]);
    depth += (code.match(/\{/g)?.length ?? 0) - (code.match(/\}/g)?.length ?? 0);
    if (depth <= 0) return [start, i];
  }
  return null;
}

/** `aws_db_instance.orders` or `module.a.aws_s3_bucket.logs[0]` as the block's type and name. */
export function splitAddress(address: string): [string, string] {
  const parts = address.replace(/\[[^\]]*\]/g, "").split(".");
  return [parts[parts.length - 2] ?? "", parts[parts.length - 1]];
}

/** The line a decision's attribute is on, or its block's first line; null when this text has no such block. */
export function conflictLine(text: string, d: Pick<Decision, "key" | "resource_type" | "field">): number | null {
  // With several blocks of one key the server starts the field with the block's address.
  const own = new RegExp(`^(${escape(d.resource_type)}\\.[\\w-]+)(?:\\[[^\\]]*\\])?\\.(.*)$`).exec(d.field ?? "");
  const [type, name] = own ? splitAddress(own[1]) : d.key.includes(".") ? splitAddress(d.key) : [d.resource_type, d.key];
  // A key is the label as the server shortens it: `_` shown as `-`, and anything from `__` dropped.
  const range = blockRange(text, type, name) ?? blockRange(text, type, new RegExp(`${escape(name).replace(/-/g, "[-_]")}(?:__\\w*)?`));
  if (!range) return null;
  const lines = text.split("\n").slice(range[0], range[1] + 1);
  const path = (own?.[2] ?? d.field ?? "").replace(/^(core|extras)\./, "").replace(/\[[^\]]*\]/g, "").split(".").filter(Boolean).reverse();
  for (const part of path) {
    const at = lines.findIndex(l => new RegExp(`^\\s*"?${escape(part)}"?\\s*(=|\\{)`).test(l));
    if (at >= 0) return range[0] + at;
  }
  return range[0];
}
