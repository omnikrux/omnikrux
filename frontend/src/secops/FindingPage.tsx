import { useEffect, useRef, useState } from "react";
import type { FindingDetail } from "./model";
import { Score, Sev, plain, where } from "./parts";
import { Across, type Related } from "../design/Across";
import s from "./Secops.module.css";

type Props = {
  f: FindingDetail; across?: Related | null; canFix: boolean; canAccept: boolean; today: string; // today: YYYY-MM-DD, the clock stays outside
  busy: boolean; error: string | null;
  back?: { label: string; href: string }; // the page you came from, with its filters
  onBack?: () => void; onOpenFix: () => void; onReopen: () => void; onAccept: (a: { reason: string; until: string }) => void;
  onOwner?: (owner: string) => void;
};

const addDays = (iso: string, n: number) => new Date(Date.parse(iso) + n * 864e5).toISOString().slice(0, 10);
const long = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");
const cap = (t: string) => t[0].toUpperCase() + t.slice(1);

/** One finding on its own page: what, why, the ready fix (or steps), and the action column. */
export function FindingPage({ f, across = null, canFix, canAccept, today, busy, error, back, onBack, onOpenFix, onReopen, onAccept, onOwner }: Props) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState(""); // kept when the form closes, so a mistaken Escape loses nothing
  const [until, setUntil] = useState(addDays(today, 90));
  const [owner, setOwner] = useState(f.owner ?? "");
  const why = useRef<HTMLTextAreaElement>(null), opener = useRef<HTMLButtonElement>(null), closing = useRef(false);
  useEffect(() => setOwner(f.owner ?? ""), [f.owner]);
  useEffect(() => { if (open) why.current?.focus(); else if (closing.current) { closing.current = false; opener.current?.focus(); } }, [open]);
  const max = addDays(today, 365);
  const valid = reason.trim() !== "" && until > today && until <= max;
  const isOpen = f.status === "open";
  const fixable = f.edits.length > 0;
  const close = () => { closing.current = true; setOpen(false); };
  const state = cap(f.status);
  return (
    <>
      <nav className={s.crumb} aria-label="Breadcrumb">
        {back ? <a href={back.href}>&lsaquo; {back.label}</a> : <button onClick={onBack}>&lsaquo; Overview</button>}<span>/</span><span>{f.repo}</span>
      </nav>
      <div className={s.pg}>
        <div>
          <Sev v={f.severity} />
          <h2>{plain(f.title)}</h2>
          {f.also && <p className={s.also}>Also found by {f.also.tool} ({f.also.rule}), rated {cap(f.also.severity)}. Counted once, here.</p>}
          <div className={s.where}>{f.platform && <span className={s.plat}>{f.platform[0]}</span>}<b>{f.repo}</b><span className={s.file} style={{ margin: 0 }}>{where(f.path, f.line)}</span>
            {f.sourceUrl && <a className={s.out} href={f.sourceUrl} target="_blank" rel="noreferrer">Open in {f.platform}</a>}</div>
          <section><h3>What was found</h3><pre className={s.evi}>{f.evidence}</pre></section>
          <section><h3>Why this matters</h3><p>{plain(f.why)}</p></section>
          <Across from="secops" object={across} />
          {fixable ? (
            <section>
              <h3>Fix, ready to review</h3>
              {f.edits.map((e, i) => (
                <div key={i}>
                  <p className={s.fpath}>{e.path}{e.old === "" ? " (new file)" : ""}</p>
                  <div className={s.ba}>
                    <div><h4>Now</h4><pre className={s.code} data-k="old">{e.old === "" ? "(does not exist)" : e.old}</pre></div>
                    <div><h4>After the fix</h4><pre className={s.code} data-k="new">{e.new}</pre></div>
                  </div>
                </div>
              ))}
            </section>
          ) : (
            <section><h3>Steps to fix it</h3><div className={s.steps}>{plain(f.steps)}</div></section>
          )}
        </div>
        <aside className={s.rail2} aria-label="Actions">
          <div className={s.box}>
            <h3>Status</h3>
            <div className={s.kv}><span>State</span><span className={`okx-badge okx-badge--${isOpen ? "warning" : "plain"}`}>{state}</span></div>
            {isOpen && <div className={s.kv}><span>Open for</span><span>{f.openFor}</span></div>}
            {isOpen && <div className={s.kv}><span>Due</span><span>{f.due ? long(f.due) : "No date set"}</span></div>}
            {f.status === "accepted" && <div className={s.kv}><span>Accepted until</span><span>{long(f.accepted?.until) || "No end date"}</span></div>}
            {(f.status === "fixed" || f.status === "gone") && <div className={s.kv}><span>{f.status === "fixed" ? "Fixed on" : "Closed on"}</span><span>{long(f.ends) || "-"}</span></div>}
            {f.namesHidden ? <div className={s.kv}><span>Owner</span><span className={s.faint}>Hidden for Viewers</span></div>
              : canAccept && onOwner && f.status !== "gone" ? (
                <form className={s.ownerf} onSubmit={e => { e.preventDefault(); if (owner.trim() !== (f.owner ?? "")) onOwner(owner.trim()); }}>
                  <label className="okx-field">Owner<input className="okx-input" value={owner} placeholder="No owner" onChange={e => setOwner(e.target.value)} /></label>
                  <button className="okx-btn okx-btn--sm" type="submit" disabled={busy || owner.trim() === (f.owner ?? "")}>Save owner</button>
                </form>
              ) : <div className={s.kv}><span>Owner</span><span>{f.owner ?? "No owner"}</span></div>}
            {f.repoScore !== null && <div className={s.kv}><span>Repo score</span><a href="#/secops/repos" aria-label={`Repo score of ${f.repo}, open the repositories`}><Score n={f.repoScore} /></a></div>}
          </div>
          <div className={s.box}>
            {!isOpen ? (
              <>
                <p className={s.tiny}>{f.status === "accepted" ? "This risk is accepted. It comes back as open when the date passes." : f.status === "fixed" ? "A later scan no longer finds this." : "The repo is no longer scanned or listed."}</p>
                {f.accepted && <>
                  <div className={s.kvs}><span>Reason</span><span>{f.accepted.reason || "None recorded"}</span></div>
                  <div className={s.kvs}><span>Accepted by</span><span className={f.namesHidden || !f.accepted.by ? s.faint : undefined}>{f.namesHidden ? "Hidden for Viewers" : f.accepted.by || "Not recorded"}</span></div>
                </>}
                {f.status === "accepted" && <button className="okx-btn" disabled={!canAccept || busy} onClick={onReopen}>End the acceptance</button>}
              </>
            ) : (
              <>
            {f.fixPr ? (
                <a className="okx-btn" href={/^https:\/\//.test(f.fixPr.url) ? f.fixPr.url : undefined} target="_blank" rel="noreferrer">Pull request {f.fixPr.number} is open</a>
              ) : fixable ? (
                <>
                  <button className="okx-btn okx-btn--primary" disabled={!canFix || busy} onClick={onOpenFix}>{busy ? "Opening pull request..." : "Open fix PR"}</button>
                  <p className={s.tiny}>{canFix ? `Creates a branch and a pull request in ${f.prRepo ?? f.repo} with only this change. Nothing is merged.` : "Operators can open fix pull requests."}</p>
                </>
              ) : (
                <p className={s.tiny}>This one needs a manual fix, so there is no pull request to open.</p>
              )}
              <button ref={opener} className="okx-btn" disabled={!canAccept || busy} aria-expanded={open} onClick={() => (open ? close() : setOpen(true))}>Accept risk</button>
              {open && (
                <form className={s.accept} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); close(); } }} onSubmit={e => { e.preventDefault(); if (valid && !busy) onAccept({ reason: reason.trim(), until }); }}>
                  <label className="okx-field">Reason<textarea ref={why} className="okx-input" rows={3} value={reason} onChange={e => setReason(e.target.value)} /></label>
                  <label className="okx-field">Accept until<input type="date" className="okx-input" min={addDays(today, 1)} max={max} value={until} onChange={e => setUntil(e.target.value)} /></label>
                  <span className={s.tiny} style={{ margin: 0 }}>At most one year. The finding comes back after this date.</span>
                  <div className={s.acts}>
                    <button className="okx-btn okx-btn--sm okx-btn--primary" type="submit" disabled={!valid || busy}>Accept risk</button>
                    {!valid && <span className={s.tiny} role="status">{reason.trim() === "" ? "Add a reason first" : "Pick a date within a year"}</span>}
                  </div>
                </form>
              )}
              </>
            )}
            {error && <p className={s.err} role="alert">{error}</p>}
          </div>
        </aside>
      </div>
    </>
  );
}
