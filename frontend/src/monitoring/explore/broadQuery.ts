// Queries Explore runs only on request (M9 R1): a PromQL selector with no metric name, such as
// `{job="api"}` or `{__name__=~"a|b.*"}`, can match every series a Prometheus holds, and one such
// query was enough to make a small Prometheus run out of memory. Typing one never runs it.

/** Said beside such a query, with the button that runs it. */
export const BROAD_QUERY =
  "This query names no metric, so it can match a very large number of series and slow down or crash the tool. It runs only when you press Enter or Run it.";

/** The index after the string that opens at `i` (to the end when it never closes). */
function afterString(text: string, i: number): number {
  const quote = text[i];
  let j = i + 1;
  while (j < text.length && text[j] !== quote) j += quote !== "`" && text[j] === "\\" ? 2 : 1;
  return j + 1;
}

/** An exact metric name inside a selector's braces: `__name__="up"`, or Prometheus 3's `"up"`. */
const EXACT_NAME = /(?:^|,)\s*(?:__name__\s*=\s*["'`]|["'`][^"'`]*["'`]\s*(?:,|$))/;
/** Words that can stand right before a selector without naming it. */
const KEYWORDS = new Set(["and", "or", "unless", "bool", "offset", "by", "without", "on", "ignoring", "group_left", "group_right", "atan2"]);
/** The metric name (or keyword) the text ends with, spaces aside. */
const LAST_WORD = /([A-Za-z_:][A-Za-z0-9_:]*)\s*$/;

/** Whether a PromQL text has a selector without a metric name (a half-typed one counts). */
export function broadSelector(text: string): boolean {
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    if (c === '"' || c === "'" || c === "`") {
      i = afterString(text, i);
    } else if (c === "#") {
      while (i < text.length && text[i] !== "\n") i++;
    } else if (c === "$" && text[i + 1] === "{") {
      // `${var}`: a variable, not a selector.
      while (i < text.length && text[i] !== "}") i++;
      i++;
    } else if (c === "{") {
      // A metric name right before the brace, spaces aside, names the selector; a keyword doesn't.
      const word = LAST_WORD.exec(text.slice(0, i))?.[1];
      const named = word !== undefined && !KEYWORDS.has(word.toLowerCase());
      let j = i + 1;
      let body = "";
      while (j < text.length && text[j] !== "}") {
        if (text[j] === '"' || text[j] === "'" || text[j] === "`") {
          const end = afterString(text, j);
          body += text.slice(j, Math.min(end, text.length));
          j = end;
        } else {
          body += text[j];
          j++;
        }
      }
      if (!named && !EXACT_NAME.test(body)) return true;
      i = j + 1;
    } else {
      i++;
    }
  }
  return false;
}
