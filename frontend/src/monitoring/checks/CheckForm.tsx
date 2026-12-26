// Add or change a website or a job: a name and an address (a website), or how often it runs (a job).

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getAddress } from "../../features/settings/api/hubAccounts";
import { useAddCheck, useChangeCheck, useChecks, type Check, type CheckInput, type CheckKind } from "./api";
import { OwnerPicker } from "../../features/people/OwnerPicker";
import { useInstalled } from "../../features/shell/installedApps";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";

const EVERY = [1, 5, 15, 60] as const;
const JOB_EVERY = [{ label: "hour", m: 60 }, { label: "day", m: 1440 }, { label: "week", m: 10080 }] as const;
const OWN = "own";

/** `done` gets the address when a job was just made: it is told only once. */
export function CheckForm({ check, kind = check?.kind ?? "web", done }: { check?: Check; kind?: CheckKind; done(address?: string, name?: string): void }) {
  const job = kind === "job";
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
  const first = check?.every_minutes ?? 1440;
  const [often, setOften] = useState(JOB_EVERY.some((o) => o.m === first) ? String(first) : OWN);
  const [own, setOwn] = useState(String(first));
  const [grace, setGrace] = useState(String(check?.grace_minutes ?? 30));
  const [guide, setGuide] = useState(check?.instructions_url ?? "");
  const [through, setThrough] = useState(check?.through_id ?? "");
  const [certOwner, setCertOwner] = useState<string | null>(check?.cert_owner_id ?? null);
  const calendar = useInstalled().has("calendar");
  const secure = /^https:\/\//i.test(url.trim());
  const others = (useChecks().data ?? []).filter((c) => c.kind === "web" && c.id !== check?.id);
  const [problem, setProblem] = useState<string | null>(null);
  // A job is called at the saved public address and OmniKrux never guesses one. Not readable (no hub role): the server still answers.
  const addr = useQuery({ queryKey: ["hub", "address"], queryFn: getAddress, retry: false, enabled: job && !check });
  const noAddress = job && !check && addr.data !== undefined && !addr.data.address;
  const busy = add.isPending || change.isPending;

  const submit = () => {
    if (noAddress) return;
    if (job) return submitJob();
    const certDays = Number(cert);
    const code = status.trim() === "" ? null : Number(status);
    if (!name.trim() || !url.trim()) return setProblem("Give it a name and an address.");
    if (!/^https?:\/\//i.test(url.trim())) return setProblem("The address starts with http:// or https://.");
    if (guide.trim() && !/^https?:\/\//i.test(guide.trim())) return setProblem("The instructions link starts with http:// or https://.");
    if (!Number.isInteger(certDays) || certDays < 0 || certDays > 90) return setProblem("Warn about the certificate 0 to 90 days before it ends.");
    if (code !== null && (!Number.isInteger(code) || code < 100 || code > 599)) return setProblem("The answer code is a number from 100 to 599.");
    setProblem(null);
    const body: CheckInput = { kind: "web", name: name.trim(), url: url.trim(), every_minutes: every, expect_status: code, expect_text: text.trim() || null, cert_days: certDays, severity, paused, instructions_url: guide.trim() || null, through_id: through || null, cert_owner_id: secure ? certOwner : null };
    const opts = { onSuccess: () => done(), onError: (e: Error) => setProblem(e.message) };
    if (check) change.mutate({ id: check.id, body }, opts); else add.mutate(body, opts);
  };

  const submitJob = () => {
    const minutes = often === OWN ? Number(own) : Number(often);
    const wait = Number(grace);
    if (!name.trim()) return setProblem("Give it a name.");
    if (guide.trim() && !/^https?:\/\//i.test(guide.trim())) return setProblem("The instructions link starts with http:// or https://.");
    if (!Number.isInteger(minutes) || minutes < 5 || minutes > 50400) return setProblem("A job runs every 5 minutes to 5 weeks.");
    if (!Number.isInteger(wait) || wait < 1 || wait > 1440) return setProblem("Wait 1 minute to 24 hours before telling.");
    setProblem(null);
    const body: CheckInput = { kind: "job", name: name.trim(), every_minutes: minutes, grace_minutes: wait, severity, paused, instructions_url: guide.trim() || null, through_id: through || null };
    const onError = (e: Error) => setProblem(e.message);
    if (check) change.mutate({ id: check.id, body }, { onSuccess: () => done(), onError });
    else add.mutate(body, { onSuccess: (made) => done(made.ping_url ?? undefined, made.name), onError });
  };

  const title = `${check ? "Change" : "Add"} ${job ? "job" : "website"}`;

  const instructionsField = (
    <label className={v.field}>
      <span className={v.label}>Instructions link (optional)</span>
      <input className={v.input} type="url" maxLength={500} placeholder="https://wiki.example.com/runbooks/site-down" value={guide} onChange={(e) => setGuide(e.target.value)} />
    </label>
  );

  const throughField = (
    <label className={v.field}>
      <span className={v.label}>Reached through (optional)</span>
      <select className={v.input} value={through} onChange={(e) => setThrough(e.target.value)}>
        <option value="">Nothing: it stands alone</option>
        {others.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      <span className={s.reason}>When that website is down, a failure here goes on its incident and nobody gets a second one.</span>
    </label>
  );

  return (
    <form className={v.form} aria-label={title} onSubmit={(e) => { e.preventDefault(); if (!busy) submit(); }}>
      <h3 className={v.formTitle}>{title}</h3>
      <label className={v.field}>
        <span className={v.label}>Name</span>
        <input className={v.input} maxLength={100} value={name} autoFocus onChange={(e) => setName(e.target.value)} />
      </label>
      {noAddress && <p className={v.problem} role="status">A job calls an address saved in Settings, and none is saved yet. <a href="#/settings/address">Save the public address in Settings</a> first.</p>}
      {job ? (
        <>
          <label className={v.field}>
            <span className={v.label}>It runs every</span>
            <select className={v.input} value={often} onChange={(e) => setOften(e.target.value)}>
              {JOB_EVERY.map((o) => <option key={o.m} value={o.m}>{o.label}</option>)}
              <option value={OWN}>Another number of minutes</option>
            </select>
          </label>
          {often === OWN && (
            <label className={v.field}>
              <span className={v.label}>Minutes between two runs</span>
              <input className={v.input} inputMode="numeric" value={own} onChange={(e) => setOwn(e.target.value)} />
            </label>
          )}
          <label className={v.field}>
            <span className={v.label}>Wait this long before telling (minutes)</span>
            <input className={v.input} inputMode="numeric" value={grace} onChange={(e) => setGrace(e.target.value)} />
          </label>
          <label className={v.field}>
            <span className={v.label}>How bad when the call does not come</span>
            <select className={v.input} value={severity} onChange={(e) => setSeverity(e.target.value as "critical" | "warning")}>
              <option value="critical">Critical</option>
              <option value="warning">Warning</option>
            </select>
          </label>
          {throughField}
          {instructionsField}
          <label className={s.check}>
            <input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} />
            <span>Paused</span>
          </label>
        </>
      ) : (<>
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
        {secure && calendar && (
          <>
            <OwnerPicker name="cert_owner_id" optional className={v.field} label="Put the certificate's end date in Calendar, owned by" id={certOwner} onPick={setCertOwner} selectClass={v.input} />
            <span className={s.reason}>A task is made 14 days before it ends. When the certificate is renewed the date moves by itself. Nobody: the date is not put in Calendar.</span>
          </>
        )}
        {throughField}
        {instructionsField}
        <label className={s.check}>
          <input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} />
          <span>Paused</span>
        </label>
      </details>
      </>)}
      {problem && <p className={v.formError} role="alert">{problem}</p>}
      <div className={v.actions}>
        <button type="button" className={v.secondary} onClick={() => done()}>Cancel</button>
        <button type="submit" className={v.primary} aria-disabled={busy || noAddress || undefined} title={noAddress ? "Save the public address in Settings first" : undefined}>{busy ? "Saving…" : check ? "Save" : title}</button>
      </div>
    </form>
  );
}
