import { cloneElement, type ReactElement, type ReactNode } from "react";
import { CopyButton } from "../features/inspector/CopyButton";
import { parseHash } from "../route";
import { Ic } from "./page/ic";

const COPY = { idle: <Ic n="copy" size={15} />, copied: <Ic n="check" size={15} /> };

// Only headings, bold, code (inline and fenced, with Copy), lists, quotes, tables and links are drawn; everything else stays text, and React escapes it, so no HTML gets in.
const INLINE = /\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\(([^)\s]*)\)|\*([^*\s][^*]*)\*/g;
/** A link is kept only when the app's own route parser knows the address; anything else is plain text. */
export const inside = (href: string) => href.startsWith("#") && parseHash(href) !== null;

function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    out.push(text.slice(at, m.index));
    if (m[1] !== undefined) out.push(<strong key={m.index}>{m[1]}</strong>);
    else if (m[2] !== undefined) out.push(<code key={m.index}>{m[2]}</code>);
    else if (m[5] !== undefined) out.push(<em key={m.index}>{m[5]}</em>);
    else out.push(inside(m[4]) ? <a key={m.index} href={m[4]}>{m[3]}</a> : m[3]);
    at = m.index + m[0].length;
  }
  out.push(text.slice(at));
  return out;
}

/** A cell that is only a known state word gets a dot beside the word; any other word gets none, never a guess. */
const STATES: Record<string, "ok" | "warn" | "bad"> = {
  running: "ok", ready: "ok", healthy: "ok", succeeded: "ok", completed: "ok", active: "ok", bound: "ok", good: "ok", passing: "ok",
  pending: "warn", warning: "warn", degraded: "warn", progressing: "warn",
  failed: "bad", error: "bad", crashloopbackoff: "bad", oomkilled: "bad", imagepullbackoff: "bad", errimagepull: "bad", evicted: "bad", critical: "bad", bad: "bad",
};
export const stateOf = (cell: string) => STATES[cell.trim().replace(/^(\*\*|`)+|(\*\*|`)+$/g, "").toLowerCase()];
const NUMBER = /^[-+]?\d[\d.,]*\s*(%|[a-zA-Zµ]{1,3})?$/;
/** A column of only numbers is right aligned; a column with any other word is not. */
export const numeric = (col: string[]) => col.length > 0 && col.every(c => NUMBER.test(c.trim()));
/** The first paragraph leads (large) when it is short and more follows; one answer line stays normal. */
export const LEAD_MAX = 200;
// An escaped pipe stays inside its cell.
const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, "|"));
// A table needs a rule line with pipes and as many columns as the line above it, so "a | b" over "---" stays text.
const isRule = (line: string, head: string) => /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(line) && line.includes("|") && cells(line).length === cells(head).length;

type Item = { indent: number; ordered: boolean; n: number; text: string; extra: ReactNode[] };
/** Items nest by indent; a code box or table between two steps stays inside its step, so the numbers carry on. */
function list(items: Item[], at: number, key: number): [ReactNode, number] {
  const base = items[at].indent, ordered = items[at].ordered, start = items[at].n, lis: ReactNode[] = [];
  let i = at;
  while (i < items.length && items[i].indent >= base) {
    if (items[i].indent > base && lis.length) { const [kid, next] = list(items, i, i); lis[lis.length - 1] = <li key={lis.length - 1}>{(lis[lis.length - 1] as { props: { children: ReactNode } }).props.children}{kid}</li>; i = next; continue; }
    if (items[i].ordered !== ordered) break;
    lis.push(<li key={lis.length}>{inline(items[i].text)}{items[i].extra}</li>);
    i++;
  }
  return [ordered ? <ol key={key} start={start}>{lis}</ol> : <ul key={key}>{lis}</ul>, i];
}

/** `live`: the answer is still arriving, so a short first paragraph already leads and does not change size when the next block comes. */
export function Md({ text, live }: { text: string; live?: boolean }) {
  const blocks: ReactNode[] = [];
  let items: Item[] = [], para: string[] = [], quote: string[] = [];
  const raw = new Map<number, string>(); // the plain text of each paragraph, by block, for the lead and the source line
  const flush = () => {
    if (para.length) { raw.set(blocks.length, para.join("\n")); blocks.push(<p key={blocks.length}>{inline(para.join("\n"))}</p>); }
    if (quote.length) blocks.push(<blockquote key={blocks.length}>{inline(quote.join("\n"))}</blockquote>);
    for (let i = 0; i < items.length;) { const [node, next] = list(items, i, blocks.length); blocks.push(node); i = next; }
    para = []; items = []; quote = [];
  };
  const lines = text.split("\n");
  for (let n = 0; n < lines.length; n++) {
    const line = lines[n];
    const fence = /^\s*```(?!.*```)/.exec(line);
    if (fence) {
      const inList = items.length > 0 && !para.length && !quote.length;
      if (!inList) flush();
      const code: string[] = [];
      while (++n < lines.length && !/^\s*```/.test(lines[n])) code.push(lines[n]);
      const body = code.join("\n");
      const box = <div key={`c${n}`} className="md-code"><pre tabIndex={0}><code>{body}</code></pre><CopyButton text={body} label="Copy code" icons={COPY} /></div>;
      if (inList) items[items.length - 1].extra.push(box); else blocks.push(box);
      continue;
    }
    if (line.includes("|") && n + 1 < lines.length && isRule(lines[n + 1], line)) {
      flush();
      const head = cells(line), rows: string[][] = [];
      n++;
      while (n + 1 < lines.length && lines[n + 1].includes("|") && lines[n + 1].trim()) rows.push(cells(lines[++n]));
      const num = head.map((_, j) => numeric(rows.map(r => r[j] ?? "")));
      const cell = (t: string, j: number) => { const st = stateOf(t); return <td key={j} className={num[j] ? "n" : undefined}>{st ? <span className="st" data-s={st}>{inline(t)}</span> : inline(t)}</td>; };
      blocks.push(<div key={blocks.length} className="md-table" tabIndex={0} role="region" aria-label="Table"><table><thead><tr>{head.map((h, i) => <th key={i} className={num[i] ? "n" : undefined}>{inline(h)}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{head.map((_, j) => cell(r[j] ?? "", j))}</tr>)}</tbody></table></div>);
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(line), q = /^\s*>\s?(.*)$/.exec(line);
    const b = /^(\s*)(?:([-*])|(\d+)\.)\s+(.*)$/.exec(line);
    const next = lines.slice(n + 1).find(l => l.trim()), again = !line.trim() && items.length > 0 && next !== undefined && /^\s*(?:(?:[-*]|\d+\.)\s+|```)/.test(next);
    if (h) { flush(); blocks.push(<h4 key={blocks.length}>{inline(h[2])}</h4>); }
    else if (q) { if (!quote.length) flush(); quote.push(q[1]); }
    else if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) { flush(); blocks.push(<hr key={blocks.length} />); }
    else if (b) { if (para.length || quote.length) flush(); items.push({ indent: b[1].length, ordered: !!b[3], n: b[3] ? Number(b[3]) : 1, text: b[4], extra: [] }); }
    else if (!line.trim()) { if (!again) flush(); }
    else { if (items.length || quote.length) flush(); para.push(line); }
  }
  flush();
  const mark = (at: number, className: string) => { blocks[at] = cloneElement(blocks[at] as ReactElement<{ className?: string }>, { className }); };
  const first = raw.get(0);
  if (first !== undefined && (blocks.length > 1 || live) && first.length <= LEAD_MAX) mark(0, "lead");
  const end = blocks.length - 1, last = raw.get(end);
  if (last?.startsWith("Read from ") && end > 0) mark(end, "src");
  return <>{blocks}</>;
}
