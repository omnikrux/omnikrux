// Narrow a LogQL query by one label of an opened line (X124): "only this value" or "not this value".
// A stream label goes into the selector ({a="b"}); any other label (detected_level, a pod uid) goes
// behind it as a label filter (| a="b"), because Loki refuses it inside the braces. "Only" replaces
// every matcher of the label; "not" replaces only an = one. A matcher already there is never doubled,
// and one that is exactly the wanted one leaves the query as it is, in its own order.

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

const MATCHER = /^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(=~|!~|!=|=)\s*([\s\S]*?)\s*$/;
/** A matcher or label filter as parts: its label, operator and quoted text. */
function parts(m: string) {
  const hit = MATCHER.exec(m);
  return hit ? { name: hit[1], op: hit[2], text: hit[3] } : null;
}

/** The pipeline split into its stages: what comes before the first `|`, then each stage from its `|` (outside quotes). */
function stages(tail: string): string[] {
  const out: string[] = [];
  let quote = "";
  let from = 0;
  for (let i = 0; i < tail.length; i++) {
    const c = tail[i];
    if (quote) {
      if (c === "\\" && quote !== "`") i++;
      else if (c === quote) quote = "";
    } else if (c === '"' || c === "`") quote = c;
    else if (c === "|") { out.push(tail.slice(from, i)); from = i; }
  }
  out.push(tail.slice(from));
  return out;
}

/**
 * The query with `key` limited to (`only`) or kept away from (`not`) `value`; `null` when the label
 * cannot be written or the query has no selector for a filter to follow. "Only" replaces every
 * matcher of the label; "not" replaces only an `=` one and keeps `!=`, `=~` and `!~` (a regex
 * stays, so the result never gets wider). A matcher that is already there is not added twice.
 * A label that already stands in the selector counts as a stream label.
 */
export function withLabel(query: string, key: string, value: string, mode: LabelMode, inStream: boolean): string | null {
  if (!KEY.test(key)) return null;
  const op = mode === "only" ? "=" : "!=";
  const quoted = quoteValue(value);
  const matcher = `${key}${op}${quoted}`;
  const text = query.trim();
  const open = text.indexOf("{");
  const close = open < 0 ? -1 : closeOf(text, open);
  if (open < 0 || close < 0) return inStream && text === "" ? `{${matcher}}` : null;

  const head = text.slice(0, open);
  const all = matchers(text.slice(open + 1, close));
  const replaced = (p: ReturnType<typeof parts>) => p?.name === key && (mode === "only" || p.op === "=");
  const kept = all.filter((m) => !replaced(parts(m)));
  const same = (p: ReturnType<typeof parts>) => p?.name === key && p.op === op && p.text === quoted;
  const rest = text.slice(close + 1);
  const standsInSelector = all.some((m) => parts(m)?.name === key);
  // Already exactly this: the query comes back as it was (same order), so the caller can tell nothing changed.
  const wholeStage = (st: string) => { const p = parts(st.replace(/^\|\s*/, "")); return p && p.name === key && /^(?:"(?:[^"\\]|\\.)*"|`[^`]*`)$/.test(p.text) ? p : null; };
  const mine = [
    ...all.map(parts).filter((p) => p?.name === key),
    ...stages(rest).slice(1).map(wholeStage).filter((p) => p !== null),
  ];
  if (mine.length > 0 && (mode === "only" ? mine.length === 1 && same(mine[0]) : mine.some(same) && !mine.some(replaced))) return text;
  // Loki wants one positive matcher in a selector (and refuses `{}`): without one the query cannot be written.
  const positive = kept.some((m) => { const p = parts(m); return p !== null && (p.op === "=" || p.op === "=~"); });
  if (inStream || standsInSelector) {
    if (mode === "only" || positive) {
      const there = kept.some((m) => same(parts(m)));
      return `${head}{${(there ? kept : [...kept, matcher]).join(", ")}}${rest}`;
    }
  }
  if (!positive) return null;
  const selector = `${head}{${kept.join(", ")}}`;
  // Cut this label's earlier filter only where it is a whole stage of its own (an "or" or a comma keeps it).
  const [lead, ...later] = stages(rest);
  const stay = later.filter((st) => {
    const p = parts(st.replace(/^\|\s*/, ""));
    return !(p && p.name === key && /^(?:"(?:[^"\\]|\\.)*"|`[^`]*`)$/.test(p.text) && replaced(p));
  });
  const there = later.some((st) => same(parts(st.replace(/^\|\s*/, ""))));
  const tail = (lead + stay.join("")).trimEnd();
  return there && stay.length === later.length ? `${selector}${tail}` : `${selector}${tail} | ${matcher}`;
}
