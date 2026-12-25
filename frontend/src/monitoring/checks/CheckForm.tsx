// Add or change a website check: a name and an address, the rest under More with its defaults.

import { useState } from "react";
import { useAddCheck, useChangeCheck, type Check, type CheckInput } from "./api";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";

const EVERY = [1, 5, 15, 60] as const;

export function CheckForm({ check, done }: { check?: Check; done(): void }) {
  const add = useAddCheck();
  const change = useChangeCheck();
  const [name, setName] = useState(check?.name ?? "");
  const [url, setUrl] = useState(check && !check.url_hidden ? check.url : "");
  const [every, setEvery] = useState(check?.every_minutes ?? 5);
  const [status, setStatus] = useState(check?.expect_status?.toString() ?? "");
  const [text, setText] = useState(check?.expect_text ?? "");
  const [cert, setCert] = useState((check?.cert_days ?? 14).toString());
  const [severity, setSeverity] = useState<"critical" | "warning">(check?.severity ?? "critical");
  const [paused, setPaused] = useState(check?.paused ?? false);
  const [problem, setProblem] = useState<string | null>(null);
  const busy = add.isPending || change.isPending;

  const submit = () => {
    const certDays = Number(cert);
    const code = status.trim() === "" ? null : Number(status);
    if (!name.trim() || !url.trim()) return setProblem("Give it a name and an address.");
    if (!/^https?:\/\//i.test(url.trim())) return setProblem("The address starts with http:// or https://.");
    if (!Number.isInteger(certDays) || certDays < 0 || certDays > 90) return setProblem("Warn about the certificate 0 to 90 days before it ends.");
    if (code !== null && (!Number.isInteger(code) || code < 100 || code > 599)) return setProblem("The answer code is a number from 100 to 599.");
    setProblem(null);
    const body: CheckInput = { name: name.trim(), url: url.trim(), every_minutes: every, expect_status: code, expect_text: text.trim() || null, cert_days: certDays, severity, paused };
    const opts = { onSuccess: done, onError: (e: Error) => setProblem(e.message) };
    if (check) change.mutate({ id: check.id, body }, opts); else add.mutate(body, opts);
  };

  return (
    <form className={v.form} aria-label={check ? "Change website" : "Add website"} onSubmit={(e) => { e.preventDefault(); if (!busy) submit(); }}>
      <h3 className={v.formTitle}>{check ? "Change website" : "Add website"}</h3>
      <label className={v.field}>
        <span className={v.label}>Name</span>
        <input className={v.input} maxLength={100} value={name} autoFocus onChange={(e) => setName(e.target.value)} />
      </label>
      <label className={v.field}>
        <span className={v.label}>Address</span>
        <input className={v.input} maxLength={2000} placeholder="https://omnikrux.com" value={url} onChange={(e) => setUrl(e.target.value)} />
      </label>
      <details className={v.fold}>
        <summary className={v.foldTitle}>More</summary>
        <label className={v.field}>
          <span className={v.label}>Check every</span>
          <select className={v.input} value={every} onChange={(e) => setEvery(Number(e.target.value))}>
            {EVERY.map((m) => <option key={m} value={m}>{m === 60 ? "hour" : m === 1 ? "minute" : `${m} minutes`}</option>)}
          </select>
        </label>
        <label className={v.field}>
          <span className={v.label}>Answer code it must give (empty: any below 400)</span>
          <input className={v.input} inputMode="numeric" value={status} onChange={(e) => setStatus(e.target.value)} />
        </label>
        <label className={v.field}>
          <span className={v.label}>Text the page must contain (empty: none)</span>
          <input className={v.input} maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <label className={v.field}>
          <span className={v.label}>Warn this many days before the certificate ends</span>
          <input className={v.input} inputMode="numeric" value={cert} onChange={(e) => setCert(e.target.value)} />
        </label>
        <label className={v.field}>
          <span className={v.label}>How bad when it stops answering</span>
          <select className={v.input} value={severity} onChange={(e) => setSeverity(e.target.value as "critical" | "warning")}>
            <option value="critical">Critical</option>
            <option value="warning">Warning</option>
          </select>
        </label>
        <label className={s.check}>
          <input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} />
          <span>Paused</span>
        </label>
      </details>
      {problem && <p className={v.formError} role="alert">{problem}</p>}
      <div className={v.actions}>
        <button type="button" className={v.secondary} onClick={done}>Cancel</button>
        <button type="submit" className={v.primary} aria-disabled={busy || undefined}>{busy ? "Saving…" : check ? "Save" : "Add website"}</button>
      </div>
    </form>
  );
}
