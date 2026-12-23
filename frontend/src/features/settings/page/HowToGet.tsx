import { useState, type ReactNode } from "react";
import s from "./howto.module.css";

export type HowStep = { text: ReactNode; command?: string; link?: [label: string, url: string] };

const KEY = "okx-howto-";
const seen = (id: string) => { try { return localStorage.getItem(KEY + id) !== null; } catch { return false; } };
const mark = (id: string, open: boolean) => { try { localStorage.setItem(KEY + id, open ? "open" : "folded"); } catch { /* private mode: it stays open each visit */ } };

/** "How to get this": short numbered steps for someone who has never done it, commands to copy and the maker's own pages.
 *  Open the first time, then it stays as the person left it. `docs` is the page of omnikrux.com/docs that covers the form. */
export function HowToGet({ id, steps, docs, title = "How to get this" }: { id: string; steps: HowStep[]; docs?: string; title?: string }) {
  const [open, setOpen] = useState(() => !seen(id) || localStorage.getItem(KEY + id) === "open");
  const [copied, setCopied] = useState<number | null>(null);
  async function copy(i: number, text: string) {
    try { await navigator.clipboard.writeText(text); setCopied(i); } catch { setCopied(null); }
  }
  return <details className={s.box} open={open} onToggle={e => { const now = e.currentTarget.open; setOpen(now); mark(id, now); }} aria-label={title}>
    <summary>{title}</summary>
    <ol>
      {steps.map((st, i) => <li key={i}>
        <span>{st.text}{st.link && <> <a href={st.link[1]} target="_blank" rel="noreferrer">{st.link[0]}</a></>}</span>
        {st.command && <div className={s.cmd}><code>{st.command}</code><button type="button" onClick={() => void copy(i, st.command!)} aria-label={`Copy command ${i + 1}`}>{copied === i ? "Copied" : "Copy"}</button></div>}
      </li>)}
    </ol>
    {docs && <p className={s.more}><a href={docs} target="_blank" rel="noreferrer">More in the OmniKrux guide</a></p>}
  </details>;
}

/** One line under a field that asks for something from another product. */
export function FieldHint({ children }: { children: ReactNode }) {
  return <small className={s.hint}>{children}</small>;
}
