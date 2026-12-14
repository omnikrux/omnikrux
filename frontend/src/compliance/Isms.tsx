/** The ISMS core: policies, the company's records, the Statement of Applicability, uploaded
 * evidence, audit periods with their coverage and export, and each person's own tasks. */
import { type FormEvent, useState } from "react";
import { useCan } from "../api/useCan";
import {
  acceptItem, addEvidence, deleteRecord, publishPolicy, savePolicy, saveRecord, useCoverage, useEvidenceFiles,
  useIsmsChange, useMine, useMyReviews, usePolicies, useRecordKinds, useRecords, type CountedOver, type Library, type Policy, type Rec, type RecordKind,
} from "./api";
import s from "./Compliance.module.css";
import { MyReviews } from "./Access";
import { ControlLinks, day, Failed, field, inDays, Load, when } from "./Process";

const fields = (form: HTMLFormElement) => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, String(v)]));
const shown = (type: string, value: string) => type === "date" ? day(value) : value;

// Records

function RecordForm({ kind, record, fixed = {}, done }: { kind: RecordKind; record?: Rec; fixed?: Record<string, string>; done?: () => void }) {
  const save = useIsmsChange(saveRecord);
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    save.mutate({ kind: kind.id, id: record?.id, fields: { ...fields(form), ...fixed } }, { onSuccess: () => { if (!record) form.reset(); done?.(); } });
  };
  return (
    <form className={s.form} aria-label={record ? `Change ${record.fields.title}` : `Add to ${kind.title}`} onSubmit={submit}>
      {kind.fields.filter(f => !(f.name in fixed)).map(f => {
        const common = { name: f.name, required: f.required, defaultValue: record?.fields[f.name] ?? "" };
        return (
          <label key={f.name} className={f.type === "long" ? s.wide : undefined}>{f.label}
            {f.type === "long" ? <textarea {...common} rows={2} maxLength={10000} />
              : f.type === "choice" ? <select {...common}><option value="">Choose</option>{f.choices.map(c => <option key={c}>{c}</option>)}</select>
              : <input {...common} type={f.type === "date" ? "date" : "text"} maxLength={500} />}
          </label>
        );
      })}
      <button className={s.btn} disabled={save.isPending}>{record ? "Save" : "Add"}</button>
      <Failed error={save.error} />
    </form>
  );
}

function Delete({ kind, record }: { kind: string; record: Rec }) {
  const admin = useCan("compliance", "admin");
  const del = useIsmsChange(deleteRecord);
  const [asked, setAsked] = useState(false);
  if (!admin) return null;
  return (
    <div className={s.act}>
      {!asked ? <button type="button" className={s.btn} onClick={() => setAsked(true)}>Delete</button> : <>
        <span className={s.hint}>Delete “{record.fields.title}”? The audit trail keeps what it said.</span>
        <button type="button" className={s.btn} autoFocus disabled={del.isPending} onClick={() => del.mutate({ kind, id: record.id })}>Delete it</button>
        <button type="button" className={s.btn} onClick={() => setAsked(false)}>Keep it</button>
      </>}
      <Failed error={del.error} />
    </div>
  );
}

function RecordList({ kind }: { kind: RecordKind }) {
  const q = useRecords(kind.id);
  // changing an audit period can lift the retention hold, so it takes Admin
  const operator = useCan("compliance", kind.id === "audit-period" ? "admin" : "operator");
  return (
    <>
      <p className={s.lede}>{kind.hint}</p>
      <Load q={q} what={kind.title}>{() => q.data!.length === 0 ? <p className={s.empty}>Nothing here yet.{operator && " Add the first one below."}</p> : (
        <ul className={s.list}>{q.data!.map(r => (
          <li key={r.id}>
            <details className={s.issue}>
              <summary><span className={s.badge}>{r.fields.status ?? r.fields.result ?? "Record"}</span><b>{r.fields.title}</b><span className={s.r}>Changed {when(r.updated_at)}</span></summary>
              <div className={s.fix}>
                <dl className={s.facts}>{kind.fields.filter(f => f.name !== "title" && r.fields[f.name]).map(f => <div key={f.name}><dt>{f.label}</dt><dd>{shown(f.type, r.fields[f.name])}</dd></div>)}</dl>
                {operator && <RecordForm key={r.updated_at} kind={kind} record={r} />}
                <Delete kind={kind.id} record={r} />
              </div>
            </details>
          </li>
        ))}</ul>
      )}</Load>
      {operator && <RecordForm kind={kind} />}
    </>
  );
}

/** One island per kind asked for; `only` picks them. */
export function Records({ title, only }: { title: string; only: (id: string) => boolean }) {
  const q = useRecordKinds();
  const [picked, setPicked] = useState<string>();
  return (
    <section className={s.island} aria-label={title}>
      <Load q={q} what={title}>{() => {
        const kinds = q.data!.filter(k => only(k.id));
        const kind = kinds.find(k => k.id === picked) ?? kinds[0];
        return <>
          <div className={s.head}><h2>{kinds.length === 1 ? kind.title : title}</h2></div>
          {kinds.length > 1 && <div className={`${s.chips} ${s.wrap}`} role="group" aria-label="Kind of record">{kinds.map(k => <button key={k.id} type="button" className={s.chip} aria-pressed={k.id === kind.id} onClick={() => setPicked(k.id)}>{k.title}</button>)}</div>}
          <RecordList key={kind.id} kind={kind} />
        </>;
      }}</Load>
    </section>
  );
}

// Statement of Applicability

export function Soa({ library }: { library: Library }) {
  const kinds = useRecordKinds();
  const q = useRecords("soa");
  const operator = useCan("compliance", "operator");
  const items = Object.entries(library.frameworks.iso27001.items);
  const answers = new Map(q.data?.map(r => [r.fields.title, r]));
  return (
    <section className={s.island} aria-labelledby="cmp-soa">
      <h2 id="cmp-soa" className={s.h2}>Statement of Applicability</h2>
      <p className={s.lede}>For each Annex A control: does it apply to the company, and why. An auditor asks for this first.{q.data && <span className={s.count}>{answers.size} of {items.length} answered</span>}</p>
      <Load q={q} what="The statement">{() => <Load q={kinds} what="The statement">{() => {
        const kind = kinds.data!.find(k => k.id === "soa")!;
        return (
          <ul className={s.list}>{items.map(([id, title]) => {
            const a = answers.get(id);
            return (
              <li key={id}>
                <details className={s.issue}>
                  <summary><span className={s.badge} data-g={a ? a.fields.applicable === "yes" ? "done" : "risk" : "warn"}>{a ? a.fields.applicable === "yes" ? "Applies" : "Excluded" : "Open"}</span><b>A.{id} {title}</b></summary>
                  <div className={s.fix}>
                    {a && <p>{a.fields.reason}</p>}
                    {operator ? <RecordForm key={a?.updated_at ?? id} kind={kind} record={a} fixed={{ title: id }} /> : !a && <p className={s.hint}>Not answered yet.</p>}
                  </div>
                </details>
              </li>
            );
          })}</ul>
        );
      }}</Load>}</Load>
    </section>
  );
}

// Policies

/** Which list acceptance is counted over, always with its read time; an old or failed read says so. */
export function countedOver(o: CountedOver | null): string {
  if (!o) return "Who has signed in can't be read just now, so acceptance is not counted.";
  const failed = o.error && o.failed_at ? ` The directory read at ${when(o.failed_at)} failed: ${o.error}` : "";
  if (o.list === "signed_in") return `Acceptance is counted over the people who have signed in.${failed}`;
  const who = o.group ? `the active members of ${o.group}` : "everyone active";
  const old = o.stale ? " That read is more than two days old." : "";
  return `Acceptance is counted over ${who} in the sign-in directory, as read ${when(o.read_at!)}.${old}${failed}`;
}

export function Policies() {
  const q = usePolicies();
  return (
    <section className={s.island} aria-labelledby="cmp-policies">
      <h2 id="cmp-policies" className={s.h2}>Policies</h2>
      <p className={s.lede}>Each starts as a template in OmniKrux’s own words. Make it the company’s, save it, then publish it: people accept the published version.
        {q.data && <span className={s.count}>{countedOver(q.data.counted_over)}</span>}</p>
      <Load q={q} what="The policies">{() => <ul className={s.list}>{q.data!.policies.map(p => <PolicyRow key={p.id} policy={p} people={q.data!.people} />)}</ul>}</Load>
    </section>
  );
}

function PolicyRow({ policy: p, people }: { policy: Policy; people: number | null }) {
  const operator = useCan("compliance", "operator");
  const admin = useCan("compliance", "admin");
  const save = useIsmsChange(savePolicy);
  const publish = useIsmsChange(publishPolicy);
  const [dirty, setDirty] = useState(false);
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    publish.reset();
    save.mutate({ id: p.id, draft: field(e, "draft"), owner: field(e, "owner") || null, review_due: field(e, "review_due") || null }, { onSuccess: () => setDirty(false) });
  };
  return (
    <li>
      <details className={s.issue}>
        <summary>
          <span className={s.badge} data-g={p.version ? p.unpublished ? "warn" : "done" : undefined}>{p.version ? p.unpublished ? "Edited" : "Published" : "Template"}</span>
          <b>{p.title}</b>
          <span className={s.r}>{p.version && p.accepted_by_people && p.accepted !== null ? `Accepted by ${p.accepted} of ${people} ${people === 1 ? "person" : "people"}` : ""}</span>
        </summary>
        <div className={s.fix}>
          <ControlLinks ids={p.controls} />
          {p.version > 0 && <p className={s.hint}>Version {p.version}, published {when(p.published_at!)} by {p.published_by}.</p>}
          {operator ? (
            <form className={s.form} aria-label={p.title} onSubmit={submit} onChange={() => setDirty(true)}>
              <label className={s.wide}>Text<textarea name="draft" required rows={14} maxLength={100000} defaultValue={p.draft} /></label>
              <label>Owner<input name="owner" maxLength={200} defaultValue={p.owner ?? ""} /></label>
              <label>Review by<input name="review_due" type="date" defaultValue={p.review_due ?? ""} /></label>
              <button className={s.btn} disabled={save.isPending}>Save</button>
              {admin && p.unpublished && <button type="button" className={`${s.btn} ${s.primary}`} disabled={dirty || publish.isPending} onClick={() => { save.reset(); publish.mutate(p.id); }}>Publish</button>}
              {admin && dirty && <span className={s.hint}>Save before publishing.</span>}
              <Failed error={save.error ?? publish.error} />
            </form>
          ) : <p className={s.text}>{p.draft}</p>}
        </div>
      </details>
    </li>
  );
}

// Uploaded evidence

const size = (n: number) => n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;

export function Evidence({ library }: { library: Library }) {
  const q = useEvidenceFiles();
  const operator = useCan("compliance", "operator");
  const add = useIsmsChange(addEvidence);
  return (
    <section className={s.island} aria-labelledby="cmp-files">
      <h2 id="cmp-files" className={s.h2}>Evidence</h2>
      <p className={s.lede}>Files that show a control was at work: a signed review, a screenshot, a report. Stored encrypted and kept; 25 MB each at most.</p>
      {operator && (
        <form className={s.form} aria-label="Upload evidence" onSubmit={e => { e.preventDefault(); const form = e.currentTarget; const data = new FormData(form); data.set("controls", data.getAll("controls").join(" ")); add.mutate(data, { onSuccess: () => form.reset() }); }}>
          <label>File<input name="file" type="file" required /></label>
          <label>Date of the evidence<input name="evidence_date" type="date" required defaultValue={inDays(0)} /></label>
          <label className={s.wide}>Controls it is evidence for<select name="controls" multiple required size={6}>{library.controls.map(c => <option key={c.id} value={c.id}>{c.id} {c.title}</option>)}</select></label>
          <label className={s.wide}>Note<input name="note" maxLength={2000} /></label>
          <button className={s.btn} disabled={add.isPending}>{add.isPending ? "Uploading…" : "Upload"}</button>
          <Failed error={add.error} />
        </form>
      )}
      <Load q={q} what="The evidence">{() => q.data!.length === 0 ? <p className={s.empty}>No file has been uploaded.</p> : (
        <ul className={s.list}>{q.data!.map(f => (
          <li key={f.id} className={s.risk}>
            <div><a href={`/api/compliance/evidence/${encodeURIComponent(f.id)}/file`} download><b>{f.name}</b></a>{f.note && <p>{f.note}</p>}<div className={s.hint}>Dated {day(f.evidence_date)}, {size(f.size)}, added by {f.added_by}.</div></div>
            <ControlLinks ids={f.controls} />
          </li>
        ))}</ul>
      )}</Load>
    </section>
  );
}

// Audit periods: coverage and export

export function Audits({ library }: { library: Library }) {
  const q = useRecords("audit-period");
  const [picked, setPicked] = useState<string>();
  const period = q.data?.find(r => r.id === picked) ?? q.data?.[0];
  return (
    <>
      <Records title="Audit periods" only={id => id === "audit-period"} />
      {period && (
        <section className={s.island} aria-labelledby="cmp-coverage">
          <div className={s.head}>
            <h2 id="cmp-coverage">What this period holds</h2>
            <label className={s.pick}><span className={s.sr}>Audit period</span><select value={period.id} onChange={e => setPicked(e.target.value)}>{q.data!.map(r => <option key={r.id} value={r.id}>{r.fields.title}</option>)}</select></label>
          </div>
          <Coverage id={period.id} library={library} />
        </section>
      )}
    </>
  );
}

function Coverage({ id, library }: { id: string; library: Library }) {
  const q = useCoverage(id);
  const auditor = useCan("compliance", "auditor");
  const zip = (layout: string) => `/api/compliance/export?period=${encodeURIComponent(id)}&layout=${layout}`;
  return (
    <Load q={q} what="The coverage">{() => {
      const rows = library.controls.map(c => ({ ...c, n: q.data!.controls[c.id] })).filter(r => r.n);
      const total = (n: Record<string, number>) => Object.values(n).reduce((a, b) => a + b, 0);
      const gaps = rows.filter(r => total(r.n) === 0);
      return <>
        <p className={s.lede}>{gaps.length === 0 ? "Every control has something for this period." : `${gaps.length} of ${rows.length} controls have nothing for this period.`} Something on file is not the same as enough: the auditor decides that.</p>
        {auditor ? (
          <div className={s.act}>
            <a className={`${s.btn} ${s.primary}`} href={zip("iso")} download>Export for ISO 27001</a>
            <a className={s.btn} href={zip("soc2")} download>Export for SOC 2</a>
            <span className={s.hint}>A zip with the files, records, policies, scans and audit records of the period.</span>
          </div>
        ) : <p className={s.hint}>An auditor or admin of Compliance can export this period.</p>}
        <ul className={s.list}>{[...gaps, ...rows.filter(r => total(r.n) > 0)].map(r => (
          <li key={r.id} className={s.pass}>
            <b>{r.id} {r.title}</b>
            <span className={s.hint}>{Object.entries(r.n).filter(([, v]) => v > 0).map(([k, v]) => `${v} ${v === 1 ? k.replace(/ies$/, "y").replace(/s$/, "") : k}`).join(", ") || "Nothing yet"}</span>
            <ControlLinks ids={[r.id]} />
          </li>
        ))}</ul>
      </>;
    }}</Load>
  );
}

// My tasks

export function Mine() {
  const q = useMine();
  const reviews = useMyReviews();
  const accept = useIsmsChange(acceptItem);
  return (
    <section className={s.island} aria-labelledby="cmp-mine">
      <h2 id="cmp-mine" className={s.h2}>My tasks</h2>
      <Load q={q} what="Your tasks">{() => {
        const { policies, training, tasks } = q.data!;
        const open = policies.filter(p => !p.accepted).length + training.filter(t => !t.done).length + tasks.length
          + (reviews.data ?? []).reduce((n, r) => n + r.rows.filter(i => !i.decision).length, 0);
        return <>
          <p className={s.lede}>{open === 0 ? "Nothing is waiting for you." : `${open} ${open === 1 ? "thing is" : "things are"} waiting for you.`}</p>
          <Failed error={accept.error} />
          {policies.length > 0 && <div className={s.group}><h3>Policies to accept</h3><ul className={s.list}>{policies.map(p => (
            <li key={p.id}><details className={s.issue}>
              <summary><span className={s.badge} data-g={p.accepted ? "done" : "warn"}>{p.accepted ? "Accepted" : "To read"}</span><b>{p.title}</b><span className={s.r}>Version {p.version}</span></summary>
              <div className={s.fix}><p className={s.text}>{p.body}</p>
                {!p.accepted && <div className={s.act}><button type="button" className={`${s.btn} ${s.primary}`} disabled={accept.isPending} onClick={() => accept.mutate({ item: p.id, version: p.version })}>I have read this and accept it</button></div>}
              </div>
            </details></li>
          ))}</ul></div>}
          {training.length > 0 && <div className={s.group}><h3>Training</h3><ul className={s.list}>{training.map(t => (
            <li key={t.id} className={s.risk}>
              <div><b>{t.title}</b><p>{/^https?:\/\//.test(t.link ?? "") ? <a href={t.link} target="_blank" rel="noreferrer">{t.link}</a> : t.link}</p>{t.due && <span className={s.hint}>Due {day(t.due)}.</span>}</div>
              {t.done ? <span className={s.badge} data-g="done">Done</span> : <button type="button" className={s.btn} disabled={accept.isPending} onClick={() => accept.mutate({ item: `training:${t.id}`, version: 1 })}>I did this training</button>}
            </li>
          ))}</ul></div>}
          {tasks.length > 0 && <div className={s.group}><h3>Tasks with your name</h3><ul className={s.list}>{tasks.map(t => <li key={t.id} className={s.scan}><b>{t.title}</b><span>{t.due ? `Due ${day(t.due)}` : ""}</span></li>)}</ul></div>}
          <Failed error={reviews.error} />
          <MyReviews />
        </>;
      }}</Load>
    </section>
  );
}
