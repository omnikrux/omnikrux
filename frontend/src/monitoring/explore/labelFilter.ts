// Narrow a LogQL query by one label of an opened line (X124): "only this value" or "not this value".
// A stream label goes into the selector ({a="b"}); any other label (detected_level, a pod uid) goes
// behind it as a label filter (| a="b"), because Loki refuses it inside the braces. A matcher for
// the same label that is already there is replaced, never doubled.

export type LabelMode = "only" | "not";

const KEY = /^[A-Za-z_][A-Za-z0-9_]*$/;

export const quoteValue = (v: string) =>
  `"${v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n").replace(/\r/g, "\\r").replace(/\t/g, "\\t")}"`;

/** Index of the `}` that closes the `{` at `open`, skipping quoted text; -1 when it never closes. */
function closeOf(q: string, open: number): number {
  let quote = "";
  for (let i = open + 1; i < q.length; i++) {
    const c = q[i];
    if (quote) {
      if (c === "\\" && quote !== "`") i++;
      else if (c === quote) quote = "";
    } else if (c === '"' || c === "`") quote = c;
    else if (c === "}") return i;
  }
  return -1;
}

/** The matchers between the braces, split at the commas outside quotes. */
function matchers(body: string): string[] {
  const out: string[] = [];
  let quote = "";
  let from = 0;
  for (let i = 0; i < body.length; i++) {
    const c = body[i];
    if (quote) {
      if (c === "\\" && quote !== "`") i++;
      else if (c === quote) quote = "";
    } else if (c === '"' || c === "`") quote = c;
    else if (c === ",") { out.push(body.slice(from, i)); from = i + 1; }
  }
  out.push(body.slice(from));
  return out.map((m) => m.trim()).filter((m) => m !== "");
}

const nameOf = (m: string) => /^\s*([A-Za-z_][A-Za-z0-9_]*)/.exec(m)?.[1];

/**
 * The query with `key` limited to (`only`) or kept away from (`not`) `value`; `null` when the label
 * cannot be written or the query has no selector for a filter to follow.
 */
export function withLabel(query: string, key: string, value: string, mode: LabelMode, inStream: boolean): string | null {
  if (!KEY.test(key)) return null;
  const op = mode === "only" ? "=" : "!=";
  const matcher = `${key}${op}${quoteValue(value)}`;
  const text = query.trim();
  const open = text.indexOf("{");
  const close = open < 0 ? -1 : closeOf(text, open);
  if (open < 0 || close < 0) return inStream && text === "" ? `{${matcher}}` : null;

  const head = text.slice(0, open);
  const kept = matchers(text.slice(open + 1, close)).filter((m) => nameOf(m) !== key);
  const rest = text.slice(close + 1);
  // Loki wants one positive matcher in a selector: a lone "not" goes behind it instead.
  const inside = inStream && (mode === "only" || kept.some((m) => /^\s*\w+\s*=~?\s*["`]/.test(m)));
  if (inside) return `${head}{${[...kept, matcher].join(", ")}}${rest}`;

  // A selector with nothing left in it is no query: Loki refuses `{}`.
  if (kept.length === 0) return null;
  const selector = `${head}{${kept.join(", ")}}`;
  // Replace this label's earlier filter, then add ours at the end of the pipeline.
  const filter = new RegExp(`\\s*\\|\\s*${key}\\s*(?:=~|!~|!=|=)\\s*(?:"(?:[^"\\\\]|\\\\.)*"|\`[^\`]*\`)`, "g");
  const tail = rest.replace(filter, "");
  return `${selector}${tail} | ${matcher}`;
}
