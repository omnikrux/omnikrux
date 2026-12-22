import type { ReactNode } from "react";
import { parseHash } from "../route";

// Only bold, code, lists and links are drawn; everything else stays text, and React escapes it, so no HTML gets in.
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

export function Md({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let items: string[] = [], ordered = false, para: string[] = [];
  const flush = () => {
    if (para.length) blocks.push(<p key={blocks.length}>{inline(para.join("\n"))}</p>);
    if (items.length) { const li = items.map((t, i) => <li key={i}>{inline(t)}</li>); blocks.push(ordered ? <ol key={blocks.length}>{li}</ol> : <ul key={blocks.length}>{li}</ul>); }
    para = []; items = [];
  };
  for (const line of text.split("\n")) {
    const b = /^\s*(?:([-*])|(\d+)\.)\s+(.*)$/.exec(line);
    if (b) { if (items.length && ordered !== !!b[2]) flush(); else if (para.length) flush(); ordered = !!b[2]; items.push(b[3]); }
    else if (!line.trim()) flush();
    else { if (items.length) flush(); para.push(line); }
  }
  flush();
  return <>{blocks}</>;
}
