import { useState } from "react";
import { useCanChange } from "../roles";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson } from "../../api/http";
import { CopyButton } from "../../features/inspector/CopyButton";
import { useNow } from "../../hooks/useNow";
import { ago } from "../api";
import { useEnvironments, type Environment, type Plan } from "../build/api";
import { Failed, plural, Skeleton } from "../discovery/parts";
import { DECISIONS_KEY, useDecisions, type Decision } from "../drift/api";
import { headline } from "../drift/Drift";
import shared from "../Infra.module.css";
import { CODE_KEY, openPlan, planCode, refusalOf, saveKey, useCode, type Code, type CodeFile } from "./api";
import styles from "./Code.module.css";
import CodeText from "./CodeText";
import Conflict from "./Conflict";
import { setMode } from "./mode";
import { conflictLine } from "./text";

/** Unplanned edits per environment, so looking at another page does not lose them. */
// `base` is the saved text the edits started from: a file is edited only when the user changed it.
const drafts = new Map<string, { version: string; files: CodeFile[]; base: Record<string, string>; plan?: string }>();
export const forgetDrafts = () => drafts.clear();
// Here and not in the editor, so closing the tab warns from any page.
window.addEventListener("beforeunload", e => { if (drafts.size) e.preventDefault(); });

function Tree({ env, files, file, perFile, dirty, onFile }: { env: Environment; files: CodeFile[]; file: string; perFile: Map<string, number>; dirty: Set<string>; onFile(name: string): void }) {
  const list = useEnvironments().data?.environments ?? [env];
  const counts = new Map(useDecisions().data?.environments.map(e => [e.id, e.count]));
  return (
    <nav className={`${shared.island} ${styles.tree}`} aria-label="Environments and their files">
      <ul>
        {list.map(e => (
          <li key={e.id}>
            <a href={`#/infra/build/${encodeURIComponent(e.id)}`} aria-current={e.id === env.id ? "true" : undefined}>
              <b>{e.service}/{e.name}</b>{!!counts.get(e.id) && <span className={styles.drift}>{counts.get(e.id)} drift</span>}
            </a>
            {e.id === env.id && (
              <ul>
                {files.map(f => (
                  <li key={f.name}>
                    <button type="button" aria-pressed={f.name === file} onClick={() => onFile(f.name)}>
                      {f.name}
                      {dirty.has(f.name) && <span className={styles.edited}>edited</span>}
                      {!!perFile.get(f.name) && <span className={styles.drift}>{perFile.get(f.name)} drift</span>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </nav>
  );
}

function Files({ env, code, reload }: { env: Environment; code: Code; reload(): void }) {
  const can = useCanChange(env);
  const now = useNow(30_000);
  const client = useQueryClient();
  const [held, setDraft] = useState(() => drafts.get(env.id) ?? null);
  const saved = new Map(code.files.map(f => [f.name, f.text]));
  // A draft outlives its plan (it can fail or be left). It ends once that plan is applied (the server
  // formats the code, so the saved text can differ) or the saved code says the same.
  // shortcut: seen when Code is next opened, so a close warning can linger after an apply until then.
  const planned = useQuery({
    queryKey: ["infra", "draft-plan", held?.plan], gcTime: 0, enabled: !!held?.plan && held.version !== code.version,
    queryFn: () => getJson<Plan>(`/api/infra/plans/${encodeURIComponent(held!.plan!)}`),
  });
  const draft = held && planned.data?.status !== "applied" && held.files.some(f => saved.get(f.name) !== f.text) ? held : null;
  if (!draft) drafts.delete(env.id);
  const [chosen, setChosen] = useState("main.tf");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const decisions = useDecisions(env.id).data?.items ?? [];
  const keep = (next: typeof held) => { if (next) drafts.set(env.id, next); else drafts.delete(env.id); setDraft(next); };
  const stale = !!draft && draft.version !== code.version && !planned.isLoading;
  const files = draft?.files ?? code.files;
  const file = files.find(f => f.name === chosen) ?? files[0];
  const base = draft?.base ?? Object.fromEntries(saved);
  const dirty = new Set(files.filter(f => base[f.name] !== f.text).map(f => f.name));
  const unsaved = dirty.size > 0;

  const placed = new Map<string, { d: Decision; line: number }[]>();
  const elsewhere: Decision[] = [];
  for (const d of decisions) {
    const found = files.map(f => ({ name: f.name, line: conflictLine(f.text, d) })).find(x => x.line !== null);
    if (found) placed.set(found.name, [...(placed.get(found.name) ?? []), { d, line: found.line! }]);
    else elsewhere.push(d);
  }
  const decided = () => {
    void client.invalidateQueries({ queryKey: DECISIONS_KEY });
    void client.invalidateQueries({ queryKey: ["infra", "environments"] });
    void client.invalidateQueries({ queryKey: [...CODE_KEY, env.id] });
  };
  const edit = (text: string) => {
    setError(null);
    const next = files.map(f => (f.name === file.name ? { ...f, text } : f));
    keep(next.every(f => base[f.name] === f.text) ? null : { version: draft?.version ?? code.version, files: next, base });
  };
  const plan = () => {
    if (busy || !draft || !unsaved || stale || !code.editable) return;
    setBusy(true);
    setError(null);
    planCode(env.id, files, draft.version).then(p => { keep({ ...draft, plan: p.id }); openPlan(env.id, p.id); }, err => {
      setError(err);
      const why = refusalOf(err).code;
      if (why === "changed") reload();
      if (why === "run_going") void client.invalidateQueries({ queryKey: ["infra", "environment", env.id] });
    }).finally(() => setBusy(false));
  };
  const discard = () => { keep(null); setError(null); reload(); };
  const refusal = refusalOf(error);
  const changed = stale || refusal.code === "changed";
  const bad = refusal.file && refusal.line ? refusal : null;
  // The edits can move onto the newer code only if nobody else touched the files they are in.
  const movable = stale && unsaved && [...dirty].every(n => saved.get(n) === base[n]);
  const move = () => {
    keep({ version: code.version, base: Object.fromEntries(saved), files: code.files.map(f => (dirty.has(f.name) ? files.find(x => x.name === f.name)! : f)) });
    setError(null);
  };

  return (
    <div className={styles.space} onKeyDown={saveKey(plan)}>
      <Tree env={env} files={files} file={file?.name ?? ""} dirty={dirty} perFile={new Map([...placed].map(([k, v]) => [k, v.length]))} onFile={setChosen} />
      <section className={`${shared.island} ${styles.editor}`} aria-label="Code">
        <div className={styles.head}>
          <b>{file?.name ?? "No files"}</b>
          <span className={shared.hint}>{[code.updated_at && `Code saved ${ago(code.updated_at, now)}`, unsaved && `${plural(dirty.size, "file")} edited here, not saved yet`].filter(Boolean).join(", ") || (code.editable ? "Not edited yet" : "Read only")}</span>
          <span className={shared.push} />
          {file && <CopyButton text={file.text} label="Copy this file" className={`${shared.btn} ${shared.btnSm}`} />}
          {unsaved && <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnGhost}`} onClick={discard}>Discard edits</button>}
          {code.editable
            ? can && <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnPrimary}`} disabled={busy || !unsaved || stale} aria-keyshortcuts="Control+S" onClick={plan}>{busy ? "Planning…" : "Make plan"}</button>
            : <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => setMode("interactive")}>Edit it in the form</button>}
        </div>
        {!code.editable && code.why_not && <p className={shared.alert}>{code.why_not}</p>}
        {changed && (
          <p className={shared.alert} data-tone="warn" role="alert">
            <span><b>Someone else changed this code.</b> {movable ? "They did not touch the files you edited." : unsaved ? "Copy your edits before you reload: reloading drops them." : "Reload to see it."}</span>
            {[...dirty].map(n => <CopyButton key={n} text={files.find(f => f.name === n)!.text} label={`Copy my ${n}`} className={`${shared.btn} ${shared.btnSm}`} />)}
            {movable && <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={move}>Keep my edits</button>}
            <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={discard}>Reload</button>
          </p>
        )}
        {error !== null && !changed && (
          <p className={shared.alert} data-tone="bad" role="alert">
            <span>{bad && <><b>{bad.file}, line {bad.line}.</b> </>}{failure(error)}</span>
            {refusal.code === "run_going" && env.plan_id && <button type="button" className={shared.btn} onClick={() => openPlan(env.id, env.plan_id!)}>Open the plan</button>}
            {bad && bad.file !== file?.name && <button type="button" className={shared.btn} onClick={() => setChosen(bad.file!)}>Open {bad.file}</button>}
          </p>
        )}
        {elsewhere.length > 0 && <p className={shared.alert} data-tone="warn"><span>{plural(elsewhere.length, "drift decision")} with no matching block here: {elsewhere.map(d => `${d.key} (${headline(d).toLowerCase()})`).join(", ")}. <a href={`#/infra/drift?environment=${encodeURIComponent(env.id)}`}>Decide on the Drift page</a></span></p>}
        {file
          ? <CodeText key={file.name} label={file.name} text={file.text} readOnly={!code.editable || !can || busy} marked={bad?.file === file.name ? bad.line : undefined} onChange={edit}
              notes={(placed.get(file.name) ?? []).map(({ d, line }) => ({ key: d.id, line, node: <Conflict d={d} siblings={decisions.filter(o => o.id !== d.id && o.key === d.key)} blocked={unsaved} can={can} onDone={decided} /> }))} />
          : <p className={`${shared.hint} ${styles.pad}`}>No code yet. Add a resource in the form.</p>}
      </section>
    </div>
  );
}

/** Code mode of one environment: its files as a folder, and the editor. */
export default function CodeSpace({ env }: { env: Environment }) {
  const q = useCode(env.id);
  return (
    <>
      {q.isPending && <Skeleton what="the code" />}
      {q.isError && <Failed error={q.error} kept={!!q.data} retry={() => void q.refetch()} />}
      {q.data && <Files env={env} code={q.data} reload={() => void q.refetch()} />}
    </>
  );
}
