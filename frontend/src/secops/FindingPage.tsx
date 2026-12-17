import { useState } from "react";
import type { FindingDetail } from "./model";
import { Score, Sev, where } from "./parts";
import { Across, type Related } from "../design/Across";
import s from "./Secops.module.css";

type Props = {
  f: FindingDetail; across?: Related | null; canFix: boolean; canAccept: boolean; today: string; // today: YYYY-MM-DD, the clock stays outside
  busy: boolean; error: string | null;
  onBack: () => void; onOpenFix: () => void; onReopen: () => void; onAccept: (a: { reason: string; until: string; owner: string }) => void;
};

const addDays = (iso: string, n: number) => new Date(Date.parse(iso) + n * 864e5).toISOString().slice(0, 10);

/** One finding on its own page: what, why, the ready fix (or steps), and the action column. */
export function FindingPage({ f, across = null, canFix, canAccept, today, busy, error, onBack, onOpenFix, onReopen, onAccept }: Props) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState(addDays(today, 90));
  const [owner, setOwner] = useState("");
  const max = addDays(today, 365);
  const valid = reason.trim() !== "" && until > today && until <= max;
  const isOpen = f.status === "open";
  const fixable = f.edits.length > 0;
  return (
    <>
      <nav className={s.crumb} aria-label="Breadcrumb">
        <button onClick={onBack}>&lsaquo; Overview</button><span>/</span><span>{f.repo}</span>
      </nav>
      <div className={s.pg}>
        <div>
          <Sev v={f.severity} />
          <h2>{f.title}</h2>
          <div className={s.where}>{f.platform && <span className={s.plat}>{f.platform[0]}</span>}<b>{f.repo}</b><span className={s.file} style={{ margin: 0 }}>{where(f.path, f.line)}</span></div>
          <section><h3>What was found</h3><pre className={s.evi}>{f.evidence}</pre></section>
          <section><h3>Why this matters</h3><p>{f.why}</p></section>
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
            <section><h3>Steps to fix it</h3><div className={s.steps}>{f.steps.replaceAll("`", "")}</div></section>
          )}
        </div>
        <aside className={s.rail2} aria-label="Actions">
          <div className={s.box}>
            <h3>Status</h3>
            <div className={s.kv}><span>State</span><span className={`okx-badge okx-badge--${f.status === "open" ? "warning" : "plain"}`}>{f.status[0].toUpperCase() + f.status.slice(1)}</span></div>
            <div className={s.kv}><span>Open for</span><span>{f.openFor}</span></div>
            {f.repoScore !== null && <div className={s.kv}><span>Repo score</span><Score n={f.repoScore} /></div>}
          </div>
          <div className={s.box}>
            {!isOpen ? (
              <>
                <p className={s.tiny}>{f.status === "accepted" ? "This risk is accepted. It comes back as open when the date passes." : f.status === "fixed" ? "A later scan no longer finds this." : "The repo is no longer scanned or listed."}</p>
                {f.accepted && <>
                  <div className={s.kv}><span>Reason</span><span>{f.accepted.reason || "None recorded"}</span></div>
                  <div className={s.kv}><span>Accepted by</span><span>{f.accepted.by || "Not recorded"}</span></div>
                  <div className={s.kv}><span>Until</span><span>{f.accepted.until.slice(0, 10) || "No end date"}</span></div>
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
              <button className="okx-btn" disabled={!canAccept} aria-expanded={open} onClick={() => setOpen(!open)}>Accept risk</button>
              {open && (
                <form className={s.accept} onSubmit={e => { e.preventDefault(); if (valid) onAccept({ reason: reason.trim(), until, owner: owner.trim() }); }}>
                  <label>Reason<textarea className="okx-field" rows={3} value={reason} onChange={e => setReason(e.target.value)} /></label>
                  <label>Accept until this date<input type="date" className="okx-field" min={addDays(today, 1)} max={max} value={until} onChange={e => setUntil(e.target.value)} /></label>
                  <span className={s.tiny} style={{ margin: 0 }}>At most one year. The finding comes back after this date.</span>
                  <label>Owner<input className="okx-field" value={owner} onChange={e => setOwner(e.target.value)} /></label>
                  <button className="okx-btn okx-btn--sm okx-btn--primary" type="submit" disabled={!valid || busy}>Accept until this date</button>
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
