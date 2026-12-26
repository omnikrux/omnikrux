/** The ISMS core: policies, the company's records, the Statement of Applicability, uploaded
 * evidence, audit periods with their coverage and export, and each person's own tasks. */
import { taskHash } from "./TaskPage";
import { OwnerPicker, ownerChange } from "../features/people/OwnerPicker";
import { Fragment, type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { ChangedNotice, GoneNotice, isChanged, isGone, useKept } from "../api/Changed";
import { failure } from "../api/http";
import { useCan } from "../api/useCan";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import {
  acceptItem, addEvidence, deleteEvidence, deletePolicy, publishPolicy, savePolicy, saveRecord, useChannel, useCoverage, useDeleteRecord, useEvidenceFiles,
  useIsmsChange, useLibrary, useMine, useMyReviews, usePolicies, useRecordKinds, useRecords, type CountedOver, type EvidenceFile, type Library, type MyTasks, type Policy, type Rec, type RecordKind,
  useProcess,
} from "./api";
import s from "./Compliance.module.css";
import { MyReviews } from "./Access";
import { ControlLinks, Denied, day, dueGroup, Failed, field, inDays, Load, since, when } from "./Process";
import { issueLink } from "./Readiness";

const fields = (form: HTMLFormElement) => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, String(v)]));
// Values are stored lowercase; only what is shown is capitalised.
const cap = (v: string) => v.charAt(0).toUpperCase() + v.slice(1);
const shown = (type: string, value: string) => type === "date" ? day(value) : type === "choice" ? cap(value) : value;
/** Annex A's four themes, by the first digit of the id. */
export const ISO_THEMES: Record<string, string> = { "5": "Organisation", "6": "People", "7": "Physical", "8": "Technology" };

// Records

export function RecordForm({ kind, record, fixed = {}, done, extra, gone, onClose }: { kind: RecordKind; record?: Rec; fixed?: Record<string, string>; done?: () => void; extra?: ReactNode; gone?: boolean; onClose?: () => void }) {
  const save = useIsmsChange(saveRecord);
  // The fields start again when the record changes, unless someone has typed. The stamp sent is
  // the one the form was opened from, so a refresh behind a typed form can not move it forward.
  const [shownAt, setShownAt] = useState(record?.version);
  const [stamp, setStamp] = useState(record?.version);
  const [epoch, setEpoch] = useState(0); // the fields start again from the saved ones when this changes
  const edits = useRef(0); // typed since the form started
  const clean = useRef(0); // the edits already saved
  const form = useRef<HTMLFormElement>(null);
  const [soon, setSoon] = useState(false); // next review set before the last review
  const show = (v?: string) => { setShownAt(v); setStamp(v); setEpoch(n => n + 1); };
  useEffect(() => { if (record?.version !== shownAt && edits.current === clean.current) show(record?.version); }, [record?.version, shownAt]);
  const send = (f: HTMLFormElement, version?: string) => {
    const at = edits.current;
    save.mutate({ kind: kind.id, id: record?.id, fields: { ...fields(f), ...fixed }, version }, { onSuccess: r => { clean.current = at; setStamp(r.version); if (!record) f.reset(); done?.(); } });
  };
  // A form opened before its record existed must not write over one a colleague made since: "" never matches.
  const submit = (e: FormEvent<HTMLFormElement>) => { e.preventDefault(); const f = fields(e.currentTarget); if (kind.id === "supplier" && f.reviewed && f.review_due && f.review_due < f.reviewed) { setSoon(true); return; } setSoon(false); send(e.currentTarget, record || stamp ? stamp ?? "" : undefined); };
  return (
    <form ref={form} className={s.form} aria-label={record ? `Change ${record.fields.title}` : `Add to ${kind.title}`} onSubmit={submit} onChange={() => { edits.current++; }}>
      {!record && <p className={s.formhead}>Add to {kind.title}</p>}
      <Fragment key={epoch}>{kind.fields.filter(f => !(f.name in fixed)).map(f => {
        const common = { name: f.name, required: f.required, defaultValue: record?.fields[f.name] ?? "" };
        return (
          <label key={f.name} className={f.type === "long" || f.name === "title" ? s.wide : undefined}>{f.label}
            {f.type === "long" ? <textarea {...common} rows={2} maxLength={10000} />
              : f.type === "choice" ? <select {...common}><option value="">Choose</option>{f.choices.map(c => <option key={c} value={c}>{cap(c)}</option>)}</select>
              : <input {...common} type={f.type === "date" ? "date" : "text"} maxLength={500} />}
          </label>
        );
      })}</Fragment>
      <ChangedNotice error={save.error} busy={save.isPending}
        onLoad={() => { clean.current = edits.current; show(record?.version); save.reset(); }}
        onKeep={() => { if (form.current?.reportValidity()) send(form.current, record?.version); }} />
      <GoneNotice on={!!gone || isGone(save.error)} onClose={onClose} />
      <div className={s.actions}>
        <button className={`${s.btn} ${s.primary}`} disabled={save.isPending || !!gone || isGone(save.error)}>{record ? "Save" : "Add"}</button>
        {record && save.isSuccess && <span className={`${s.hint} okx-saved`} role="status">Saved.</span>}
        {extra}
      </div>
      {soon && <p className={s.err} role="alert">Next review can't be before the last review.</p>}
      <Failed error={isChanged(save.error) || isGone(save.error) ? null : save.error} />
    </form>
  );
}

function Delete({ kind, record, label = "Delete", ask, yes = "Delete it", title = `Delete “${record.fields.title}”?`, done, quiet }: { kind: string; record: Rec; label?: string; ask?: string; yes?: string; title?: string; done?: () => void; quiet?: boolean }) {
  const admin = useCan("compliance", "admin");
  const del = useDeleteRecord();
  const [asked, setAsked] = useState(false);
  if (!admin) return null;
  return (
    <div className={quiet ? s.inline : s.act}>
      <button type="button" className={`${s.btn}${quiet ? ` ${s.quiet}` : ""}`} onClick={() => { del.reset(); setAsked(true); }}>{label}</button>
      {asked && <ReviewSheet title={title} busy={del.isPending} confirmLabel={yes} cancelLabel="Keep it" danger
        onConfirm={() => del.mutate({ kind, id: record.id }, { onSuccess: () => { setAsked(false); done?.(); } })} onCancel={() => setAsked(false)} error={del.error && failure(del.error)}
        facts={[["What changes", ask ?? "The audit trail keeps what it said."]]} />}
    </div>
  );
}

// What a row says about a record before it is opened.
const AT_A_GLANCE = ["likelihood", "impact", "severity", "risk", "owner", "reviewed", "review_due"];
/** Vendors: the soonest review first, those without a date last. */
export const byReview = (a: Rec, b: Rec) => (a.fields.review_due || "9999").localeCompare(b.fields.review_due || "9999");

/** A risk's rating is likelihood times impact, as the lede promises. */
const LEVEL = ["low", "medium", "high"];
const score = (r: Rec) => (LEVEL.indexOf(r.fields.likelihood) + 1) * (LEVEL.indexOf(r.fields.impact) + 1);
const RATING = (n: number) => n >= 6 ? ["High", "blocks"] as const : n >= 3 ? ["Medium", "warn"] as const : ["Low", "done"] as const;
/** High first, closed last, then the most recently changed. */
const byRating = (a: Rec, b: Rec) => Number(a.fields.status === "closed") - Number(b.fields.status === "closed") || score(b) - score(a) || b.updated_at.localeCompare(a.updated_at);

function RecordList({ kind }: { kind: RecordKind }) {
  const q = useRecords(kind.id);
  // changing an audit period can lift the retention hold, so it takes Admin
  const operator = useCan("compliance", kind.id === "audit-period" ? "admin" : "operator");
  const [adding, setAdding] = useState<boolean>();
  const [added, setAdded] = useState(false);
  const open = adding ?? q.data?.length === 0;
  const kept = useKept(q.data); // a record someone else deleted stays, with its typed text, until closed
  return (
    <>
      <p className={s.lede}>{kind.hint}</p>
      <Load q={q} what={kind.title}>{() => kept.rows.length === 0 ? <p className={s.empty}>Nothing here yet.{operator && " Add the first one below."}</p> : (
        <ul className={s.list}>{(kind.id === "risk" ? [...kept.rows].sort(byRating) : kind.id === "supplier" ? [...kept.rows].sort(byReview) : kept.rows).map(r => {
          const status = r.fields.status ?? r.fields.result;
          const risk = kind.id === "risk";
          const glance = risk ? [status && cap(status), r.fields.owner && `Owner: ${r.fields.owner}`, r.fields.treatment && `Treatment: ${cap(r.fields.treatment)}`, r.fields.due && `Due ${day(r.fields.due)}`].filter(Boolean).join(", ")
            : kind.fields.filter(f => AT_A_GLANCE.includes(f.name) && r.fields[f.name]).map(f => `${f.label}: ${shown(f.type, r.fields[f.name])}`).join(", ");
          const late = (risk && status !== "closed" && !!r.fields.due && r.fields.due < inDays(0)) || (kind.id === "supplier" && !!r.fields.review_due && r.fields.review_due < inDays(0));
          const [word, tone] = RATING(score(r));
          return (
            <li key={r.id} onChange={() => kept.typed(r.id)}>
              <details className={s.issue}>
                <summary>{risk ? (score(r) ? <span className={s.badge} data-g={tone} title="Likelihood times impact">{word}</span> : <span className={s.badge}>Not rated</span>) : <span className={s.badge}>{status ? cap(status) : "Record"}</span>}<span><b>{r.fields.title}</b>{(glance || late) && <span className={s.count}>{glance}{late && <> <span data-late className={s.late}>(overdue)</span></>}</span>}</span><span className={s.r}>Changed {when(r.updated_at)}</span></summary>
                <div className={s.fix}>
                  {operator ? <RecordForm kind={kind} record={r} gone={r.gone} onClose={() => kept.release(r.id)} extra={r.gone ? null : <Delete kind={kind.id} record={r} done={() => kept.release(r.id)} />} />
                    : <dl className={s.facts}>{kind.fields.filter(f => f.name !== "title" && r.fields[f.name]).map(f => <div key={f.name}><dt>{f.label}</dt><dd>{shown(f.type, r.fields[f.name])}</dd></div>)}</dl>}
                  {!operator && !r.gone && <Delete kind={kind.id} record={r} done={() => kept.release(r.id)} />}
                </div>
              </details>
            </li>
          );
        })}</ul>
      )}</Load>
      {operator && q.data && (open
        // once typed in, it stays open even if someone else's first record arrives
        ? <div onChange={() => setAdding(true)}><RecordForm kind={kind} done={() => { setAdding(false); setAdded(true); }} /></div>
        : <div className={s.act}><button type="button" className={s.btn} onClick={() => { setAdding(true); setAdded(false); }}>Add</button>{added && <span className={s.hint} role="status">Added.</span>}</div>)}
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
  const [only, setOnly] = useState<(typeof ANSWERS)[number]>("All");
  const items = Object.entries(library.frameworks.iso27001.items);
  const answers = new Map(q.data?.map(r => [r.fields.title, r]));
  const answer = (id: string) => { const a = answers.get(id); return !a ? "Not answered" : a.fields.applicable === "yes" ? "Applies" : "Excluded"; };
  const listed = items.filter(([id]) => only === "All" || answer(id) === only);
  const themes = [...new Set(listed.map(([id]) => id.split(".")[0]))];
  return (
    <section className={s.island} aria-labelledby="cmp-soa">
      <div className={s.head}>
        <h2 id="cmp-soa">Statement of Applicability</h2>
        <div className={s.chips} role="group" aria-label="Answer">{ANSWERS.map(a => <button key={a} type="button" className={s.chip} aria-pressed={only === a} onClick={() => setOnly(a)}>{a}</button>)}</div>
      </div>
      <p className={s.lede}>For each Annex A control: does it apply to the company, and why. An auditor asks for this first.{q.data && <span className={s.count}>{answers.size} of {items.length} answered</span>}</p>
      <Load q={q} what="The statement">{() => <Load q={kinds} what="The statement">{() => {
        const kind = kinds.data!.find(k => k.id === "soa")!;
        return <>
          {listed.length === 0 && <p className={s.empty}>No control is in this list.</p>}
          {themes.map(t => (
            <div key={t} className={s.group}>
              <h3>{ISO_THEMES[t] ?? t}</h3>
              <ul className={s.list}>{listed.filter(([id]) => id.split(".")[0] === t).map(([id, title]) => <SoaRow key={id} id={id} title={title} kind={kind} record={answers.get(id)} state={answer(id)} />)}</ul>
            </div>
          ))}
        </>;
      }}</Load>}</Load>
    </section>
  );
}

const ANSWERS = ["All", "Not answered", "Applies", "Excluded"] as const;

function SoaRow({ id, title, kind, record: a, state }: { id: string; title: string; kind: RecordKind; record?: Rec; state: string }) {
  const operator = useCan("compliance", "operator");
  return (
    <li>
      <details className={s.issue}>
        <summary><span className={s.badge} data-g={state === "Applies" ? "done" : state === "Excluded" ? "risk" : "warn"}>{state}</span><span className={s.cut}><b>A.{id} {title}</b>{a?.fields.reason && <span className={s.reasonline}> {a.fields.reason}</span>}</span></summary>
        <div className={s.fix}>
          {!operator && (a ? <p>{a.fields.reason}</p> : <p className={s.hint}>Not answered yet.</p>)}
          {!operator && <div className={s.act}><Denied label="Save" need="operator" primary /></div>}
          {operator && <RecordForm kind={kind} record={a} fixed={{ title: id }} extra={a && <Delete kind="soa" record={a} label="Reopen" title={`Clear the answer for A.${id}?`} ask="The audit trail keeps what it said." yes="Clear it" quiet />} />}
        </div>
      </details>
    </li>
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

/** Where reminders go, so nobody expects mail that won't come. */
function Reminders() {
  const q = useChannel();
  if (!q.data?.known) return null;
  return <p className={s.hint}>A policy to accept or a task past due brings a reminder, then one a week, to the bell of everyone who can view Compliance. {q.data.channel
    ? `It also goes to ${q.data.channel}, not to each person’s own mailbox.` : "No delivery channel is set up, so nobody gets mail."}</p>;
}

/** Tick the controls, found by id or words. The ticked ones are form fields named "controls". */
function ControlPicker({ library, label, value = [] }: { library: Library; label: string; value?: string[] }) {
  const [picked, setPicked] = useState(() => new Set(value));
  const [find, setFind] = useState("");
  const box = useRef<HTMLFieldSetElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const initial = useRef(value);
  useEffect(() => { search.current?.setCustomValidity(picked.size ? "" : "Tick at least one control."); }, [picked]);
  useEffect(() => {
    const form = box.current?.closest("form");
    const clear = () => { setPicked(new Set(initial.current)); setFind(""); };
    form?.addEventListener("reset", clear);
    return () => form?.removeEventListener("reset", clear);
  }, []);
  const q = find.trim().toLowerCase();
  const tick = (id: string, on: boolean) => setPicked(was => { const next = new Set(was); if (on) next.add(id); else next.delete(id); return next; });
  return (
    <fieldset ref={box} className={`${s.picker} ${s.wide}`}>
      <legend>{label}</legend>
      <div className={s.picked}>
        {picked.size === 0 ? <span className={s.hint}>None ticked yet.</span> : [...picked].map(id => <button key={id} type="button" className={s.chip} aria-label={`Remove ${id}`} onClick={() => { box.current?.querySelector<HTMLInputElement>(`input[value="${id}"]`)?.click(); search.current?.focus(); }}>{id} ×</button>)}
      </div>
      {/* Typing here is a search, not a change to the form. */}
      <input ref={search} type="search" aria-label="Find a control" placeholder="Find by id or words" value={find} onChange={e => { e.stopPropagation(); setFind(e.target.value); }} onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }} />
      <ul>{library.controls.map(c => (
        <li key={c.id} hidden={!!q && !`${c.id} ${c.title}`.toLowerCase().includes(q)}>
          <label><input type="checkbox" name="controls" value={c.id} checked={picked.has(c.id)} onChange={e => tick(c.id, e.target.checked)} /><span className={s.id}>{c.id}</span><span>{c.title}</span></label>
        </li>
      ))}</ul>
    </fieldset>
  );
}

const picked = (e: FormEvent<HTMLFormElement>) => new FormData(e.currentTarget).getAll("controls").map(String);

function NewPolicy() {
  const admin = useCan("compliance", "admin");
  const library = useLibrary();
  const save = useIsmsChange(savePolicy);
  const row = useRef<HTMLDetailsElement>(null);
  if (!admin || !library.data) return null;
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    save.mutate({ title: field(e, "title"), draft: field(e, "draft"), controls: picked(e), owner_id: field(e, "owner") || null, review_due: field(e, "review_due") || null }, { onSuccess: () => { form.reset(); if (row.current) row.current.open = false; } });
  };
  return (
    <>
      <details ref={row} className={s.issue}>
        <summary><span className={s.badge}>New</span><b>Add a company policy</b></summary>
        <div className={s.fix}>
          <form className={s.form} aria-label="Add a company policy" onSubmit={submit}>
            <label className={s.wide}>Title<input name="title" required maxLength={200} /></label>
            <label className={s.wide}>Text<textarea name="draft" required rows={10} maxLength={100000} /></label>
            <ControlPicker library={library.data} label="Controls it covers" />
            <OwnerPicker name="owner" optional />
            <label>Review by<input name="review_due" type="date" /></label>
            <button className={`${s.btn} ${s.primary}`} disabled={save.isPending}>Add the policy</button>
            <Failed error={save.error} />
          </form>
        </div>
      </details>
      {save.isSuccess && <p className={s.hint} role="status">Policy added. It is in the list above as a draft.</p>}
    </>
  );
}

export function Policies({ open }: { open?: string }) {
  const q = usePolicies();
  const kept = useKept(q.data?.policies);
  return (
    <section className={s.island} aria-labelledby="cmp-policies">
      <h2 id="cmp-policies" className={s.h2}>Policies</h2>
      <p className={s.lede}>Each starts as a template in OmniKrux’s own words. Make it the company’s, save it, then publish it: people accept the published version. A company policy of your own works the same way.
        {q.data && <span className={s.count}>{countedOver(q.data.counted_over)}</span>}</p>
      <Reminders />
      <Load q={q} what="The policies">{() => <ul className={s.list}>{kept.rows.map(p => <PolicyRow key={p.id} policy={p} people={q.data!.people} open={p.id === open} gone={p.gone} typed={() => kept.typed(p.id)} onClose={() => kept.release(p.id)} />)}</ul>}</Load>
      {q.data && <NewPolicy />}
    </section>
  );
}

function PolicyRow({ policy: p, people, open, gone, typed, onClose }: { policy: Policy; people: number | null; open: boolean; gone?: boolean; typed?: () => void; onClose?: () => void }) {
  const operator = useCan("compliance", "operator");
  const admin = useCan("compliance", "admin");
  const library = useLibrary();
  const save = useIsmsChange(savePolicy);
  const publish = useIsmsChange(publishPolicy);
  const del = useIsmsChange(deletePolicy);
  const [asked, setAsked] = useState<"publish" | "delete">();
  const own = p.custom && admin ? library.data : undefined;
  const row = useRef<HTMLDetailsElement>(null);
  useEffect(() => { if (open) row.current?.scrollIntoView?.(); }, [open]);
  const [dirty, setDirty] = useState(false);
  const edits = useRef(0); // typed since the form started, so text typed while a save runs stays unsaved
  const formEl = useRef<HTMLFormElement>(null);
  const [frozen, setFrozen] = useState<{ draft: string; stamp: string }>(); // the draft the publish sheet shows
  // The stamp the form was opened from: a refresh behind typed text does not move it.
  const [seen, setSeen] = useState(p.stamp);
  const [epoch, setEpoch] = useState(0); // the form starts again from the saved text when this changes
  const [shownAt, setShownAt] = useState(p.stamp); // the list's stamp the form last started from, apart from the one sent
  const show = () => { setSeen(p.stamp); setShownAt(p.stamp); setEpoch(n => n + 1); };
  useEffect(() => { if (!dirty && p.stamp !== shownAt) show(); }, [dirty, p.stamp, shownAt]);
  const send = (f: HTMLFormElement, stamp: string) => {
    const at = edits.current;
    const d = new FormData(f);
    const get = (k: string) => String(d.get(k) ?? "").trim();
    const named = own ? { title: get("title"), controls: d.getAll("controls").map(String) } : {};
    save.mutate({ id: p.id, stamp, ...named, draft: get("draft"), ...ownerChange(f, "owner", p.owner_id), review_due: get("review_due") || null }, { onSuccess: r => { setDirty(edits.current !== at); setSeen(r.stamp); } });
  };
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    publish.reset();
    setAsked(undefined);
    send(e.currentTarget, seen);
  };
  const changed = save.error ?? publish.error;
  return (
    <li>
      <details ref={row} className={s.issue} open={open}>
        <summary>
          <span className={s.badge} data-g={p.version ? p.unpublished ? "warn" : "done" : undefined}>{p.version ? p.unpublished ? "Edited" : "Published" : p.custom ? "Draft" : "Template"}</span>
          <b>{p.title}</b>
          <span className={s.r}>{p.version && p.accepted_by_people && p.accepted !== null ? `Accepted by ${p.accepted} of ${people} ${people === 1 ? "person" : "people"}` : ""}</span>
        </summary>
        <div className={s.fix}>
          <ControlLinks ids={p.controls} />
          {p.version > 0 && <p className={s.hint}>Version {p.version}, published {when(p.published_at!)} by {p.published_by}.</p>}
          {operator ? (
            <form key={epoch} ref={formEl} className={s.form} aria-label={p.title} onSubmit={submit} onChange={() => { edits.current++; setDirty(true); typed?.(); }}>
              {own && <label className={s.wide}>Title<input name="title" required maxLength={200} defaultValue={p.title} /></label>}
              {own && <ControlPicker library={own} label="Controls it covers" value={p.controls} />}
              <label className={s.wide}>Text<textarea name="draft" required rows={14} maxLength={100000} defaultValue={p.draft} /></label>
              <OwnerPicker name="owner" optional id={p.owner_id} current={p.owner} />
              <label>Review by<input name="review_due" type="date" defaultValue={p.review_due ?? ""} /></label>
              <button className={s.btn} disabled={save.isPending || gone || isGone(changed)}>Save</button>
              {admin && p.unpublished && <button type="button" className={`${s.btn} ${s.primary}`} disabled={dirty || !!p.placeholder || publish.isPending || gone} onClick={() => { save.reset(); publish.reset(); setFrozen({ draft: p.draft, stamp: seen }); setAsked("publish"); }}>Publish…</button>}
              {admin && dirty && <span className={s.hint}>Save before publishing.</span>}
              {admin && !dirty && p.placeholder && <span className={s.hint}>Replace {p.placeholder} with your own words before publishing.</span>}
              {save.isSuccess && !dirty && <span className={`${s.hint} okx-saved`} role="status">Saved.</span>}
              <ChangedNotice error={changed} busy={save.isPending}
                onLoad={() => { save.reset(); publish.reset(); edits.current = 0; setDirty(false); show(); }}
                onKeep={save.error ? () => { if (formEl.current?.reportValidity()) send(formEl.current, p.stamp); } : undefined} />
              <GoneNotice on={!!gone || isGone(changed)} onClose={onClose} />
              <Failed error={isChanged(changed) || isGone(changed) ? null : changed} />
            </form>
          ) : <p className={s.text}>{p.draft}</p>}
          {asked === "publish" && frozen && !dirty && p.unpublished && (
            <ReviewSheet title={`Publish version ${p.version + 1} of ${p.title}?`} busy={publish.isPending} wide confirmLabel="Publish it"
              onConfirm={() => publish.mutate({ id: p.id, stamp: frozen.stamp }, { onSuccess: () => setAsked(undefined), onError: e => { if (isChanged(e)) setAsked(undefined); } })} onCancel={() => setAsked(undefined)} error={publish.error && failure(publish.error)}
              facts={[
                ["What changes", p.version ? `Version ${p.version + 1} replaces version ${p.version}. This is its text.` : "The first published version. This is its text."],
                ...(p.accepted_by_people ? [["Who it reaches", !people ? "Everyone who signs in is asked to read and accept it." : `${people} ${people === 1 ? "person is" : "people are"} asked to read and accept it.`] as const] : []),
                ["Can it be undone", "No. A published version can’t be withdrawn."],
              ]}>
              <p className={`${s.text} ${s.draft}`} tabIndex={0}>{frozen.draft}</p>
            </ReviewSheet>
          )}
          {admin && !gone && p.custom && !p.version && asked !== "publish" && (
            <div className={s.act}>
              <button type="button" className={s.btn} onClick={() => { del.reset(); setAsked("delete"); }}>Delete draft</button>
              {asked === "delete" && <ReviewSheet title={`Delete “${p.title}”?`} busy={del.isPending} confirmLabel="Delete it" cancelLabel="Keep it" danger
                onConfirm={() => del.mutate(p.id, { onSuccess: () => { setAsked(undefined); onClose?.(); } })} onCancel={() => setAsked(undefined)} error={del.error && failure(del.error)}
                facts={[["What changes", "The draft is deleted. It was never published."], ["Can it be undone", "No. The audit trail keeps that it was deleted."]]} />}
            </div>
          )}
        </div>
      </details>
    </li>
  );
}

// Uploaded evidence

const size = (n: number) => n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;

function DeleteFile({ file }: { file: EvidenceFile }) {
  const del = useIsmsChange(deleteEvidence);
  const [asked, setAsked] = useState(false);
  const [reason, setReason] = useState("");
  const close = () => { setAsked(false); setReason(""); };
  const run = () => { if (reason.trim()) del.mutate({ id: file.id, reason: reason.trim() }, { onSuccess: close }); };
  return (
    <div className={s.act}>
      <button type="button" className={s.btn} aria-label={`Delete ${file.name}`} onClick={() => { del.reset(); setAsked(true); }}>Delete</button>
      {asked && <ReviewSheet title={`Delete ${file.name}?`} busy={del.isPending} disabled={!reason.trim()} confirmLabel="Delete it" cancelLabel="Keep it" danger
        onConfirm={run} onCancel={close} error={del.error && failure(del.error)}
        facts={[["What changes", "The file is deleted."], ["Can it be undone", "No. The audit trail keeps the name, the fingerprint and your reason."]]}>
        <label className={s.sheetField}>Why delete it?<input value={reason} maxLength={2000} disabled={del.isPending} onChange={e => setReason(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && !e.ctrlKey && !e.metaKey && !e.repeat) run(); }} /></label>
      </ReviewSheet>}
    </div>
  );
}

const fileLink = (id: string) => `/api/compliance/evidence/${encodeURIComponent(id)}/file`;

/** The uploaded files and the policies mapped to one control, for its page. */
export function ControlDocuments({ id }: { id: string }) {
  const files = useEvidenceFiles();
  const policies = usePolicies();
  return (
    <div className={s.split}>
      <section className={`${s.island} ${s.card}`}><h3>Uploaded files</h3>
        <Load q={files} what="The files">{() => { const rows = files.data!.filter(f => f.controls.includes(id)); return rows.length === 0
          ? <p className={s.hint}>No file has been uploaded for this control. <a href="#/compliance/evidence">Upload one</a></p>
          : <ul className={s.plain}>{rows.map(f => <li key={f.id} className={s.li}><a href={fileLink(f.id)} download>{f.name}</a><span className={s.r}>Dated {day(f.evidence_date)}</span></li>)}</ul>; }}</Load>
      </section>
      <section className={`${s.island} ${s.card}`}><h3>Policies</h3>
        <Load q={policies} what="The policies">{() => { const rows = policies.data!.policies.filter(p => p.controls.includes(id)); return rows.length === 0
          ? <p className={s.hint}>No policy covers this control. <a href="#/compliance/policies">See the policies</a></p>
          : <ul className={s.plain}>{rows.map(p => <li key={p.id} className={s.li}><a href={`#/compliance/policies/${p.id}`}>{p.title}</a><span className={s.r}>{p.version ? `Version ${p.version}, published ${when(p.published_at!)}` : "Not published"}</span></li>)}</ul>; }}</Load>
      </section>
    </div>
  );
}

export function Evidence({ library }: { library: Library }) {
  const q = useEvidenceFiles();
  const operator = useCan("compliance", "operator");
  const admin = useCan("compliance", "admin");
  const add = useIsmsChange(addEvidence);
  return (
    <section className={s.island} aria-labelledby="cmp-files">
      <h2 id="cmp-files" className={s.h2}>Evidence</h2>
      <p className={s.lede}>Files that show a control was at work: a signed review, a screenshot, a report. Stored encrypted; 25 MB each at most. A file can be deleted only once neither the audit trail retention nor an audit period that isn’t closed covers its date.</p>
      {operator && <p className={s.hint}>Check a file before uploading it: once it is in, it stays for as long as its date is covered, so leave out passwords and keys.</p>}
      {operator && (
        <form className={s.form} aria-label="Upload evidence" onSubmit={e => { e.preventDefault(); const form = e.currentTarget; const data = new FormData(form); data.set("controls", data.getAll("controls").join(" ")); add.mutate(data, { onSuccess: () => form.reset() }); }}>
          <label>File<input name="file" type="file" required /></label>
          <label>Date of the evidence<input name="evidence_date" type="date" required defaultValue={inDays(0)} /></label>
          <ControlPicker library={library} label="Controls it is evidence for" />
          <label className={s.wide}>Note<input name="note" maxLength={2000} /></label>
          <button className={`${s.btn} ${s.primary}`} disabled={add.isPending}>{add.isPending ? "Uploading…" : "Upload"}</button>
          <Failed error={add.error} />
        </form>
      )}
      <Load q={q} what="The evidence">{() => q.data!.length === 0 ? <p className={s.empty}>No file has been uploaded.</p> : (
        <ul className={s.list}>{q.data!.map(f => (
          <li key={f.id} className={s.risk}>
            <div><a href={fileLink(f.id)} download><b>{f.name}</b></a>{f.note && <p>{f.note}</p>}<div className={s.hint}>Dated {day(f.evidence_date)}, {size(f.size)}, added by {f.added_by}.</div>{admin && <DeleteFile file={f} />}</div>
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
          <Coverage id={period.id} framework={period.fields.framework} library={library} />
        </section>
      )}
    </>
  );
}

function Coverage({ id, framework, library }: { id: string; framework: string; library: Library }) {
  const q = useCoverage(id);
  const [show, setShow] = useState<"all" | "held" | "empty">("all");
  const auditor = useCan("compliance", "auditor");
  const zip = (layout: string) => `/api/compliance/export?period=${encodeURIComponent(id)}&layout=${layout}`;
  return (
    <Load q={q} what="The coverage">{() => {
      const rows = library.controls.map(c => ({ ...c, n: q.data!.controls[c.id] })).filter(r => r.n);
      const total = (n: Record<string, number>) => Object.values(n).reduce((a, b) => a + b, 0);
      const gaps = rows.filter(r => total(r.n) === 0);
      const held = rows.filter(r => total(r.n) > 0);
      return <>
        <p className={s.lede}>{gaps.length === 0 ? "Every control has something for this period." : `${gaps.length} of ${rows.length} controls have nothing for this period.`} Something on file is not the same as enough: the auditor decides that.</p>
        {auditor ? (
          <div className={`${s.act} ${s.exp}`}>
            {framework !== "SOC 2" && <a className={`${s.btn} ${s.primary}`} href={zip("iso")} download>Export for ISO 27001</a>}
            {framework !== "ISO 27001" && <a className={framework === "SOC 2" ? `${s.btn} ${s.primary}` : s.btn} href={zip("soc2")} download>Export for SOC 2</a>}
            <span className={s.hint}>A zip with the files, records, policies, scans and audit records of the period.</span>
          </div>
        ) : <p className={s.hint}>An auditor or admin of Compliance can export this period.</p>}
        <div className={`${s.chips} ${s.wrap}`} role="group" aria-label="Show controls">{([["all", "All", rows.length], ["held", "With something", held.length], ["empty", "Nothing yet", gaps.length]] as const).map(([k, name, n]) => <button key={k} type="button" className={s.chip} aria-pressed={show === k} onClick={() => setShow(k)}>{name} {n}</button>)}</div>
        <ul className={s.list}>{(show === "held" ? held : show === "empty" ? gaps : [...held, ...gaps]).map(r => (
          <li key={r.id} className={s.cover}>
            <ControlLinks ids={[r.id]} />
            <b>{r.title}</b>
            <span className={s.hint}>{Object.entries(r.n).filter(([, v]) => v > 0).map(([k, v]) => `${v} ${v === 1 ? k.replace(/ies$/, "y").replace(/s$/, "") : k}`).join(", ") || "Nothing yet"}</span>
          </li>
        ))}</ul>
      </>;
    }}</Load>
  );
}

// My tasks

const DUE_GROUPS = [["overdue", "Overdue"], ["soon", "Due soon"], ["later", "Later"], ["none", "No date"]] as const;

/** Training and the tasks with this person's name, grouped by how near the date is. Each says what kind it is. */
function Work({ training, tasks, late, busy, done }: { training: MyTasks["training"]; tasks: MyTasks["tasks"]; late: NonNullable<MyTasks["late"]>; busy: boolean; done: (id: string) => void }) {
  const viewer = useCan("compliance", "viewer");
  const rows = [
    ...training.filter(t => !t.done).map(t => ({ key: `t${t.id}`, kind: "Training" as const, title: t.title, due: t.due ?? null, note: t.link, id: t.id, check: null as string | null, target: null as string | null })),
    ...late.map(t => ({ key: t.id, kind: "Review" as const, title: t.title, due: t.due, note: undefined, id: t.id, check: null as string | null, target: t.link as string | null })),
    ...tasks.map(t => ({ key: `k${t.id}`, kind: "Task" as const, title: t.title, due: t.due, note: undefined, id: t.id, check: t.check, target: t.target })),
  ];
  const finished = training.filter(t => t.done);
  return <>
    {DUE_GROUPS.map(([g, name]) => { const list = rows.filter(x => dueGroup(x.due) === g).sort((a, b) => (a.due ?? "").localeCompare(b.due ?? "")); return list.length > 0 && (
      <div key={g} className={s.group}><h3>{name}<span>{list.length}</span></h3><ul className={s.list}>{list.map(x => (
        <li key={x.key} className={s.risk}>
          <div><span className={s.kind}>{x.kind}</span> {x.kind === "Task" ? <a href={taskHash(x.id)}><b>{x.title}</b></a> : x.kind === "Review" ? <a href={x.target!}><b>{x.title}</b></a> : <b>{x.title}</b>}
            {x.note && <p>{/^https?:\/\//.test(x.note) ? <a href={x.note} target="_blank" rel="noreferrer">{x.note}</a> : x.note}</p>}
            <div className={s.hint} data-late={g === "overdue" || undefined}>{!x.due ? "No date." : g === "overdue" ? `${since(x.due)}.` : `Due ${day(x.due)}.`}</div></div>
          {x.kind === "Training" ? <button type="button" className={s.btn} disabled={busy} onClick={() => done(x.id)}>I did this training</button>
            : x.check && viewer && !x.check.includes("-") ? <a className={s.btn} href={issueLink(x.check, x.target)}>Open the check</a> : <span />}
        </li>
      ))}</ul></div>
    ); })}
    {finished.length > 0 && <div className={s.group}><h3>Done<span>{finished.length}</span></h3><ul className={s.list}>{finished.map(t => (
      <li key={t.id} className={s.risk}><div><span className={s.kind}>Training</span> <b>{t.title}</b></div><span className={s.badge} data-g="done">Done</span></li>
    ))}</ul></div>}
  </>;
}

/** Every open task with its owner, for those who manage tasks (X158). */
function Everyones() {
  const q = useProcess();
  return <Load q={q} what="The tasks">{() => {
    const open = q.data!.tasks.filter(t => !t.done_at).sort((a, b) => (a.due ?? "9999").localeCompare(b.due ?? "9999"));
    return open.length === 0 ? <p className={s.empty}>No task is open.</p> : <ul className={s.list}>{open.map(t => (
      <li key={t.id} className={s.risk}>
        <div><a href={taskHash(t.id)}><b>{t.title}</b></a>
          <div className={s.hint} data-late={(t.due && dueGroup(t.due) === "overdue") || undefined}>{t.owner ? `Owner ${t.owner}.` : "No owner."} {!t.due ? "No date." : dueGroup(t.due) === "overdue" ? `${since(t.due)}.` : `Due ${day(t.due)}.`}</div></div>
        <span />
      </li>
    ))}</ul>;
  }}</Load>;
}

export function Mine() {
  const manage = useCan("compliance", "operator");
  const [everyone, setEveryone] = useState(false);
  const q = useMine();
  const reviews = useMyReviews();
  const accept = useIsmsChange(acceptItem);
  return (
    <section className={s.island} aria-labelledby="cmp-mine">
      <h2 id="cmp-mine" className={s.h2}>My tasks</h2>
      {manage && <div role="group" aria-label="Whose tasks" className={s.act}>
        <button type="button" className={s.btn} aria-pressed={!everyone} onClick={() => setEveryone(false)}>Mine</button>
        <button type="button" className={s.btn} aria-pressed={everyone} onClick={() => setEveryone(true)}>Everyone's</button>
      </div>}
      {everyone && manage ? <Everyones /> : <>
      <Load q={q} what="Your tasks">{() => {
        const { policies, training, tasks } = q.data!;
        const late = q.data!.late ?? [];
        const open = policies.filter(p => !p.accepted).length + training.filter(t => !t.done).length + tasks.length + late.length
          + (reviews.data ?? []).reduce((n, r) => n + r.rows.filter(i => !i.decision && i.mine !== false).length, 0);
        return <>
          <p className={s.lede}>{open === 0 ? "Nothing is waiting for you." : `${open} ${open === 1 ? "thing is" : "things are"} waiting for you.`}</p>
          <Reminders />
          <Failed error={accept.error} />
          {policies.length > 0 && <div className={s.group}><h3>Policies to accept</h3><ul className={s.list}>{policies.map(p => (
            <li key={p.id}><details className={s.issue}>
              <summary><span className={s.badge} data-g={p.accepted ? "done" : "warn"}>{p.accepted ? "Accepted" : "To read"}</span><b>{p.title}</b><span className={s.r}>Version {p.version}</span></summary>
              <div className={s.fix}><p className={s.text}>{p.body}</p>
                {!p.accepted && <div className={s.act}><button type="button" className={`${s.btn} ${s.primary}`} disabled={accept.isPending} onClick={() => accept.mutate({ item: p.id, version: p.version })}>I have read this and accept it</button></div>}
              </div>
            </details></li>
          ))}</ul></div>}
          <Work training={training} tasks={tasks} late={late} busy={accept.isPending} done={id => accept.mutate({ item: `training:${id}`, version: 1 })} />
          <Failed error={reviews.error} />
          <MyReviews />
        </>;
      }}</Load></>}
    </section>
  );
}
