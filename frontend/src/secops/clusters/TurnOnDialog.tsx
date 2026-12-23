import { useEffect, useRef, useState } from "react";
import s from "../Secops.module.css";
import c from "./Clusters.module.css";
import type { KyvSuggestion, KyvView, TurnOnBody } from "./model";

type Props = { item: KyvSuggestion; view: KyvView; busy: boolean; error: string | null; onSave: (b: TurnOnBody) => void; onCancel: () => void };

/** Enforce when the dry run found nothing that would fail, Audit when it did (or was not run); the user can change it. */
export function TurnOnDialog({ item, view, busy, error, onSave, onCancel }: Props) {
  const [repo, setRepo] = useState(view.defaultRepo || view.repos[0] || "");
  const [folder, setFolder] = useState(view.defaultFolder || "kyverno");
  const [mode, setMode] = useState<TurnOnBody["mode"]>(item.failing && item.failing.length === 0 ? "enforce" : "audit");
  const [kind, setKind] = useState(view.defaultKind);
  const first = useRef<HTMLSelectElement>(null);
  // Focus moves in, Tab stays inside, and focus goes back to the button that opened it.
  useEffect(() => { const back = document.activeElement as HTMLElement | null; first.current?.focus(); return () => back?.focus(); }, []);
  const trap = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") return onCancel();
    if (e.key !== "Tab") return;
    const all = [...e.currentTarget.querySelectorAll<HTMLElement>("select, input, button:not(:disabled)")], at = all.indexOf(document.activeElement as HTMLElement);
    if (e.shiftKey && at <= 0) { e.preventDefault(); all[all.length - 1]?.focus(); } else if (!e.shiftKey && at === all.length - 1) { e.preventDefault(); all[0]?.focus(); }
  };
  const ok = repo !== "" && folder.trim() !== "" && !/(^|\/)\.\.(\/|$)|^\//.test(folder.trim());
  return (
    <div className={`okx-scrim ${c.scrim}`} onKeyDown={trap}>
      <form className={c.dlg} role="dialog" aria-modal="true" aria-labelledby="turnon-h" onSubmit={e => { e.preventDefault(); if (ok) onSave({ repo, folder: folder.trim().replace(/\/+$/, ""), mode, kind }); }}>
        <h3 id="turnon-h">Turn on: {item.name}</h3>
        <p className={s.tiny} style={{ margin: 0 }}>This opens a pull request that adds the policy file. Nothing changes until it is merged.</p>
        <label>Repo<select ref={first} className="okx-select" value={repo} onChange={e => setRepo(e.target.value)}>{view.repos.map(r => <option key={r}>{r}</option>)}</select></label>
        <label>Folder<input className="okx-input" value={folder} onChange={e => setFolder(e.target.value)} /></label>
        <label>Mode
          <select className="okx-select" value={mode} onChange={e => setMode(e.target.value as TurnOnBody["mode"])}>
            <option value="enforce">Enforce: block what breaks the rule</option><option value="audit">Audit: report only, block nothing</option>
          </select>
        </label>
        <label>Policy kind
          <select className="okx-select" value={kind} onChange={e => setKind(e.target.value as typeof kind)}>
            <option value="ValidatingPolicy">ValidatingPolicy (Kyverno 1.17 or later)</option><option value="ClusterPolicy">ClusterPolicy (older Kyverno)</option>
          </select>
        </label>
        {view.kindNote && <p className={s.tiny} style={{ margin: 0 }}>{view.kindNote}</p>}
        <p className={s.tiny} style={{ margin: 0 }}>{item.failing === null ? "The dry run did not happen, so Audit is the safe start." : item.failing.length ? `${item.failing.length} would fail today, so Audit is suggested.` : "Nothing would fail today, so Enforce is suggested."}</p>
        {view.clusterNote && <p className={s.tiny} style={{ margin: 0 }}>{view.clusterNote}</p>}
        {error && <p className={s.err} role="alert">{error}</p>}
        <div className={s.chips}>
          <button type="submit" className="okx-btn okx-btn--primary" disabled={!ok || busy}>{busy ? "Opening pull request..." : "Open pull request"}</button>
          <button type="button" className="okx-btn" onClick={onCancel}>Cancel</button>
        </div>
      </form>
    </div>
  );
}
