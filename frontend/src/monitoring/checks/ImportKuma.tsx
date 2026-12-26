// Import from Uptime Kuma: pick the file, see what becomes a check, tick, save. Nothing leaves the
// browser but the fields of a check; passwords and tokens in the file are not read into the request.

import { useState } from "react";
import { useChecks, useImportChecks, type ImportAnswer } from "./api";
import { KUMA2_COMMAND, MAX_BYTES, MOST, readKuma, type KumaRow } from "./kuma";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";

export function ImportKuma({ done }: { done(): void }) {
  const existing = useChecks().data ?? [];
  const save = useImportChecks();
  const [rows, setRows] = useState<KumaRow[] | null>(null);
  const [off, setOff] = useState<Set<string>>(new Set());
  const [problem, setProblem] = useState<string | null>(null);
  const [result, setResult] = useState<{ answer: ImportAnswer; jobs: string[] } | null>(null);

  const pick = async (file: File | undefined) => {
    setProblem(null);
    if (!file) return;
    if (file.size > MAX_BYTES) return setProblem("This file is larger than 5 MB.");
    try {
      const list = readKuma(await file.text(), existing);
      setRows(list);
      setOff(new Set(list.filter((r) => r.already || !r.input).map((r) => r.key)));
    } catch (e) { setRows(null); setProblem(e instanceof Error ? e.message : "The file could not be read."); }
  };
  const chosen = (rows ?? []).filter((r) => r.input && !off.has(r.key));
  const submit = () => {
    if (chosen.length === 0) return setProblem("Tick at least one row.");
    if (chosen.length > MOST) return setProblem(`Import at most ${MOST} at a time.`);
    setProblem(null);
    save.mutate(chosen.map((r) => r.input!), {
      onSuccess: (answer) => setResult({ answer, jobs: chosen.filter((r) => r.kind === "job").map((r) => r.name) }),
      onError: (e) => setProblem(e.message),
    });
  };

  if (result) {
    const jobs = result.answer.added.filter((a) => a.ping_url);
    return (
      <section className={v.note} aria-label="Import result">
        <h3 className={v.formTitle}>Imported {result.answer.added.length} {result.answer.added.length === 1 ? "check" : "checks"}</h3>
        {result.answer.skipped > 0 && <p>{result.answer.skipped} already there, left as they are.</p>}
        {jobs.length > 0 && <>
          <p>Each job has a new address, shown only now. Point the job at it instead of the old Kuma address.</p>
          <ul className={s.rows} aria-label="New job addresses">
            {jobs.map((a) => <li key={a.id} className={s.row}><span>{a.name}</span><p className={s.meta} style={{ overflowWrap: "anywhere" }}><code>{a.ping_url}</code></p></li>)}
          </ul>
        </>}
        <div className={v.actions}><button type="button" className={v.primary} onClick={done}>{jobs.length ? "I have saved them" : "Done"}</button></div>
      </section>
    );
  }
  return (
    <section className={v.note} aria-label="Import from Uptime Kuma">
      <h3 className={v.formTitle}>Import from Uptime Kuma</h3>
      <p>Uptime Kuma 1: Settings, Backup, Export, then pick the file. Websites and push monitors are taken over. Passwords and tokens in the file stay in this browser.</p>
      <details>
        <summary>Uptime Kuma 2 has no export file</summary>
        <p>Run this on the Kuma host. It only reads, and prints the list as JSON; save the output as a .json file and pick it here.</p>
        <pre style={{ overflowX: "auto", margin: 0 }}><code>{KUMA2_COMMAND}</code></pre>
      </details>
      <p><input type="file" className={v.input} accept=".json,application/json" aria-label="Kuma file" onChange={(e) => void pick(e.target.files?.[0])} /></p>
      {problem && <p className={v.formError} role="alert">{problem}</p>}
      {rows && (
        <ul className={s.rows} aria-label="What would be imported">
          {rows.map((r) => (
            <li key={r.key} className={s.row}>
              <label>
                <input type="checkbox" disabled={!r.input} checked={!off.has(r.key)} onChange={() => setOff((o) => { const n = new Set(o); if (n.has(r.key)) n.delete(r.key); else n.add(r.key); return n; })} />{" "}
                {r.name}
              </label>
              <p className={s.meta} style={{ overflowWrap: "anywhere" }}>
                {r.input ? <>{r.kind === "job" ? "Job" : r.input.url}{r.input.paused && ", paused"}{r.note && `, ${r.note}`}</> : <>Not taken over</>}
                {r.reason && `: ${r.reason}`}
              </p>
            </li>
          ))}
        </ul>
      )}
      <div className={v.actions}>
        {rows && <button type="button" className={v.primary} aria-disabled={save.isPending || undefined} onClick={() => { if (!save.isPending) submit(); }}>{save.isPending ? "Importing…" : `Import ${chosen.length}`}</button>}
        <button type="button" className={v.secondary} onClick={done}>Cancel</button>
      </div>
    </section>
  );
}
