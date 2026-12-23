import { useState } from "react";
import { ago } from "../features/shell/NoticeBell";
import { appName } from "../features/shell/apps";
import type { Draft } from "./api";
import { canReview, type Applied } from "./review";
import s from "./Card.module.css";

const where = (t: Draft["target"], d: Draft) => t ? Object.values(t).filter(v => typeof v === "string" && v).join(" / ") : d.ref?.name ?? "";
const cut = (t: string) => t.split("\n").slice(0, 8).join("\n");
/** Before and after show the lines that differ, not the shared top of the file where nothing changes. */
export const differing = (before: string, after: string): [string, string] => {
  const a = before.split("\n"), b = after.split("\n"), inA = new Set(a), inB = new Set(b);
  const x = a.filter(l => !inB.has(l)), y = b.filter(l => !inA.has(l));
  return a.length === b.length && x.length + y.length ? [cut(x.join("\n")), cut(y.join("\n"))] : [cut(before), cut(after)];
};

/** A prepared change, summary only (D24 level 1): what, where, what it would change, and what the assistant read first. */
export function Card({ draft, canApply, onReview, onDismiss }: { draft: Draft; canApply: boolean; onReview: (d: Draft) => Promise<void>; onDismiss: (d: Draft) => void }) {
  const [problem, setProblem] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const run = async () => { setBusy(true); setProblem(null); try { await onReview(draft); } catch (e) { setProblem(e instanceof Error ? e.message : "The change could not be planned again."); } setBusy(false); };
  const at = where(draft.target, draft);
  const lines = draft.changes?.length ? draft.changes.map(c => `${c.path}: ${c.before == null ? "(none)" : JSON.stringify(c.before)} to ${JSON.stringify(c.after)}`).join("\n") : null;
  return (
    <article className={s.card} aria-label={draft.title}>
      <header><strong>{draft.title}</strong>
        {draft.production && <span className={s.prod}>Production</span>}{draft.destructive && <span className={s.bad}>Deletes or removes</span>}</header>
      <p className={s.sub}>{appName(draft.app)}{at && <> on <span className={s.mono}>{at}</span></>}</p>
      {typeof draft.diff === "string" ? <pre className={s.new} aria-label="Changes">{cut(draft.diff)}</pre>
        : draft.diff ? <div className={s.diff}>{(([x, y]) => <><pre className={s.old} aria-label="Before">{x}</pre><pre className={s.new} aria-label="After">{y}</pre></>)(differing(draft.diff.before, draft.diff.after))}</div>
        : lines ? <pre className={s.new} aria-label="Changes">{cut(lines)}</pre> : null}
      {draft.warnings?.map(w => <p key={w} className={s.warn}>{w}</p>)}
      {draft.prepared_after.length > 0 && <p className={s.sub}>Prepared after reading {draft.prepared_after.map((p, i) => <span key={i}>{i > 0 && ", "}{p.source} <time dateTime={p.at}>{ago(p.at, Date.now())}</time></span>)}</p>}
      {problem && <p role="alert" className={s.warn}>{problem}</p>}
      <footer>
        {canReview(draft) && <button type="button" className={s.go} disabled={!canApply || busy} onClick={() => void run()}>{busy ? "Planning again…" : "Review and apply"}</button>}
        <button type="button" onClick={() => onDismiss(draft)}>Dismiss</button>
        {!canApply && <span className={s.sub}>You can view only.</span>}
      </footer>
    </article>
  );
}

/** What it did, from the app, with the way back. */
export function Done({ title, result, onReverse }: { title: string; result: Applied; onReverse: () => void }) {
  return (
    <article className={s.card} data-done aria-label={`${title}, applied`}>
      <header><strong>{title}</strong></header>
      <p role="status">{result.message}</p>
      <p className={s.sub}><time dateTime={result.at}>{ago(result.at, Date.now())}</time></p>
      <footer><button type="button" onClick={onReverse}>Prepare the reverse change</button></footer>
    </article>
  );
}
