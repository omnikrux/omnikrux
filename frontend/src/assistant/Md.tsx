import type { ReactNode } from "react";
import { CopyButton } from "../features/inspector/CopyButton";
import { parseHash } from "../route";

// Only headings, bold, code (inline and fenced, with Copy), lists, quotes, tables and links are drawn; everything else stays text, and React escapes it, so no HTML gets in.
const INLINE = /\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\(([^)\s]*)\)/g;
/** A link is kept only when the app's own route parser knows the address; anything else is plain text. */
export const inside = (href: string) => href.startsWith("#") && parseHash(href) !== null;

function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    out.push(text.slice(at, m.index));
    if (m[1] !== undefined) out.push(<strong key={m.index}>{m[1]}</strong>);
    else if (m[2] !== undefined) out.push(<code key={m.index}>{m[2]}</code>);
    else out.push(inside(m[4]) ? <a key={m.index} href={m[4]}>{m[3]}</a> : m[3]);
    at = m.index + m[0].length;
  }
  out.push(text.slice(at));
  return out;
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
const isRule = (line: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line) && line.includes("-");

export function Md({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let items: string[] = [], ordered = false, para: string[] = [], quote: string[] = [];
  const flush = () => {
    if (para.length) blocks.push(<p key={blocks.length}>{inline(para.join("\n"))}</p>);
    if (quote.length) blocks.push(<blockquote key={blocks.length}>{inline(quote.join("\n"))}</blockquote>);
    if (items.length) { const li = items.map((t, i) => <li key={i}>{inline(t)}</li>); blocks.push(ordered ? <ol key={blocks.length}>{li}</ol> : <ul key={blocks.length}>{li}</ul>); }
    para = []; items = []; quote = [];
  };
  const lines = text.split("\n");
  for (let n = 0; n < lines.length; n++) {
    const line = lines[n];
    const fence = /^\s*```[\w-]*\s*$/.exec(line);
    if (fence) {
      flush();
      const code: string[] = [];
      while (++n < lines.length && !/^\s*```/.test(lines[n])) code.push(lines[n]);
      const body = code.join("\n");
      blocks.push(<div key={blocks.length} className="md-code"><pre tabIndex={0}><code>{body}</code></pre><CopyButton text={body} label="Copy code" /></div>);
      continue;
    }
    if (line.includes("|") && n + 1 < lines.length && isRule(lines[n + 1])) {
      flush();
      const head = cells(line), rows: string[][] = [];
      n++;
      while (n + 1 < lines.length && lines[n + 1].includes("|") && lines[n + 1].trim()) rows.push(cells(lines[++n]));
      blocks.push(<div key={blocks.length} className="md-table" tabIndex={0} role="region" aria-label="Table"><table><thead><tr>{head.map((h, i) => <th key={i}>{inline(h)}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{head.map((_, j) => <td key={j}>{inline(r[j] ?? "")}</td>)}</tr>)}</tbody></table></div>);
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(line), q = /^\s*>\s?(.*)$/.exec(line);
    const b = /^\s*(?:([-*])|(\d+)\.)\s+(.*)$/.exec(line);
    if (h) { flush(); blocks.push(<h4 key={blocks.length}>{inline(h[2])}</h4>); }
    else if (q) { if (!quote.length) flush(); quote.push(q[1]); }
    else if (b) { if (items.length && ordered !== !!b[2]) flush(); else if (para.length || quote.length) flush(); ordered = !!b[2]; items.push(b[3]); }
    else if (!line.trim()) flush();
    else { if (items.length || quote.length) flush(); para.push(line); }
  }
  flush();
  return <>{blocks}</>;
}
