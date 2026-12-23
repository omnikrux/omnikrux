import { useState } from "react";
import { ago } from "../features/shell/NoticeBell";
import { appName } from "../features/shell/apps";
import type { Draft } from "./api";
import { canReview, label, type Applied } from "./review";
import s from "./Card.module.css";

const SHOWN = 8;
const str = (v: unknown) => typeof v === "string" ? v : "";
/** Where a change lands, in words: a cluster by its name, the object by its kind and name. Other apps list their target fields. */
export const wherein = (d: Draft): { on: string; what: string } => {
  const t = d.target ?? {}, ns = str(t.namespace), name = str(t.name);
  if (d.cluster?.name) return { on: d.cluster.name, what: name ? `${d.object_kind || str(t.kind_key)} ${name}${ns ? `, namespace ${ns}` : ""}`.trim() : "" };
  return { on: d.target ? Object.values(d.target).filter(v => typeof v === "string" && v).join(" / ") : d.ref?.name ?? "", what: "" };
};
/** A tool's internal name, said in words. */
const READS: Record<string, string> = { list_clusters: "the cluster list", list_resources: "a list of objects", describe_resource: "an object", describe_pod: "a pod", resource_yaml: "an object's YAML", deployment_revisions: "the revision history" };
export const readWords = (source: string) => { const [app, tool = ""] = source.split(": "); return tool ? `${READS[tool] ?? tool.replace(/_/g, " ")} (${app})` : source; };
const indentOf = (l: string) => l.length - l.trimStart().length;
const keyOf = (l: string) => { const x = l.trim().replace(/^- /, ""), n = /^name:\s*(.+)$/.exec(x); return n ? n[1] : x.endsWith(":") ? x.slice(0, -1) : ""; };
/** The changed lines by position, not by content: the shared start and end go, then a line comparison of what is left. shortcut: the path above a change reads indentation, so it fits YAML and nested text, and a middle over 400 lines per side shows as all changed. */
export function differing(before: string, after: string): { removed: string[]; added: string[]; at: string } {
  const a = before ? before.split("\n") : [], b = after ? after.split("\n") : [];
  let s = 0; while (s < a.length && s < b.length && a[s] === b[s]) s++;
  let e = 0; while (e < a.length - s && e < b.length - s && a[a.length - 1 - e] === b[b.length - 1 - e]) e++;
  const ma = a.slice(s, a.length - e), mb = b.slice(s, b.length - e), n = ma.length, m = mb.length;
  const keepA = new Set<number>(), keepB = new Set<number>();
  if (n * m <= 160000) {
    const t = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) t[i][j] = ma[i] === mb[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1]);
    for (let i = 0, j = 0; i < n && j < m;) { if (ma[i] === mb[j]) { keepA.add(i++); keepB.add(j++); } else if (t[i + 1][j] >= t[i][j + 1]) i++; else j++; }
  }
  const gone = ma.map((l, i) => [l, i] as const).filter(([, i]) => !keepA.has(i)), came = mb.map((l, i) => [l, i] as const).filter(([, i]) => !keepB.has(i));
  const firstGone = gone.length ? gone[0][1] : Infinity, firstCame = came.length ? came[0][1] : Infinity;
  const src = firstGone <= firstCame ? a : b, pos = s + Math.min(firstGone, firstCame), path: string[] = [];
  // A list dash sits level with its parent key in Kubernetes YAML, so after one dash line the parent may share its indent, and sibling dashes are skipped.
  if (pos < src.length) for (let i = pos - 1, deep = indentOf(src[pos]), dash = -1; i >= 0 && deep > 0; i--) {
    const l = src[i], at = indentOf(l);
    if (!l.trim() || (l.trimStart().startsWith("- ") && at === dash) || at >= deep) continue;
    const k = keyOf(l); if (k) path.unshift(k);
    dash = l.trimStart().startsWith("- ") ? at : -1; deep = dash >= 0 ? at + 1 : at;
  }
  return { removed: gone.map(([l]) => l), added: came.map(([l]) => l), at: path.join(" › ") };
}
const more = (...parts: string[][]) => parts.reduce((k, p) => k + Math.max(0, p.length - SHOWN), 0);

/** A prepared change, summary only (D24 level 1): what, where, what it would change, and what the assistant read first. */
export function Card({ draft, canApply, onReview, onDismiss }: { draft: Draft; canApply: boolean; onReview: (d: Draft) => Promise<void>; onDismiss: (d: Draft) => void }) {
  const [problem, setProblem] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const run = async () => { setBusy(true); setProblem(null); try { await onReview(draft); } catch (e) { setProblem(e instanceof Error ? e.message : "The change could not be planned again."); } setBusy(false); };
  const { on: at, what } = wherein(draft);
  const changed = draft.diff && typeof draft.diff !== "string" ? differing(draft.diff.before, draft.diff.after) : null;
  const text = typeof draft.diff === "string" ? draft.diff.split("\n") : null;
  const lines = draft.changes?.length ? draft.changes.map(c => `${label(c.path)}: ${c.before == null ? "" : `${JSON.stringify(c.before)} to `}${JSON.stringify(c.after)}`) : null;
  const left = changed ? more(changed.removed, changed.added) : text ? more(text) : lines ? more(lines) : 0;
  return (
    <article className={s.card} aria-label={draft.title}>
      <header><strong>{draft.title}</strong>
        {draft.production && <span className={s.prod}>Production</span>}{draft.destructive && <span className={s.bad}>Deletes or removes</span>}</header>
      <p className={s.sub}>{appName(draft.app)}{at && <> on <span className={s.mono}>{at}</span></>}</p>
      {what && <p className={s.what}>{what}</p>}
      {changed ? <div className={s.diff}>
          {changed.at && <p className={s.sub}>At <span className={s.mono}>{changed.at}</span></p>}
          {changed.removed.length > 0 && <pre className={s.old} aria-label="Before">{changed.removed.slice(0, SHOWN).join("\n")}</pre>}
          {changed.added.length > 0 && <pre className={s.new} aria-label="After">{changed.added.slice(0, SHOWN).join("\n")}</pre>}
          {!changed.removed.length && !changed.added.length && <p className={s.sub}>The text is the same; only what the app adds on its own differs.</p>}</div>
        : text ? <pre className={s.new} aria-label="Changes">{text.slice(0, SHOWN).join("\n")}</pre>
        : lines ? <pre className={s.new} aria-label="Changes">{lines.slice(0, SHOWN).join("\n")}</pre> : null}
      {left > 0 && <p className={s.sub}>and {left} more changed {left === 1 ? "line" : "lines"}, see them all in Review</p>}
      {draft.warnings?.map(w => <p key={w} className={s.warn}>{w}</p>)}
      {draft.then && <p className={s.next}>Next: {draft.then}</p>}
      {draft.prepared_after.length > 0 && <p className={s.sub}>Prepared after reading {draft.prepared_after.map((p, i) => <span key={i}>{i > 0 && ", "}{readWords(p.source)} <time dateTime={p.at}>{ago(p.at, Date.now())}</time></span>)}</p>}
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
export function Done({ title, result, onReverse }: { title: string; result: Applied; onReverse?: () => void }) {
  return (
    <article className={s.card} data-done aria-label={`${title}, applied`}>
      <header><strong>{title}</strong></header>
      <p role="status">{result.message}</p>
      <p className={s.sub}><time dateTime={result.at}>{ago(result.at, Date.now())}</time></p>
      {onReverse && <footer><button type="button" onClick={onReverse}>Prepare the reverse change</button></footer>}
    </article>
  );
}
