import { useState, type FormEvent } from "react";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import { useCan } from "../api/useCan";
import { failure } from "../api/http";
import { ChangedNotice, isChanged } from "../api/Changed";
import { deleteFramework, mapFwItem, previewFramework, saveFramework, useFramework, useFrameworks, useFwChange, useLibrary, useProcess, type FwItem, type FwPreview, type Process } from "./api";
import s from "./Compliance.module.css";
import { controlHash, Denied, Failed, field, Load } from "./Process";
import { controlState } from "./Readiness";

export const EXAMPLE = "ref;title;text;controls\nR1;Passwords are strong;Every account uses a strong password.;ACC-1, ACC-2\nR2;Backups are tested;We restore a backup each quarter.;";

/** A file from Excel is Windows-1252 unless it is valid UTF-8; the server takes text only. */
export function decode(bytes: ArrayBuffer): string {
  try { return new TextDecoder("utf-8", { fatal: true }).decode(bytes); } catch { return new TextDecoder("windows-1252").decode(bytes); }
}

export type ItemState = "covered" | "open" | "unchecked" | "unmapped";
/** Covered only when every mapped control is met; an item with no controls is never covered. */
export function itemState(controls: string[], view: Process): ItemState {
  if (controls.length === 0) return "unmapped";
  const kinds = controls.map(c => controlState(view, c).kind);
  return kinds.includes("open") ? "open" : kinds.every(k => k === "met") ? "covered" : "unchecked";
}
const WORD: Record<ItemState, string> = { covered: "Covered", open: "Open issue", unchecked: "Not checked", unmapped: "Not mapped" };

export function summary(items: FwItem[], view: Process): string {
  const n = (st: ItemState) => items.filter(i => itemState(i.controls, view) === st).length;
  return `${n("covered")} of ${items.length} covered, ${n("unmapped")} not mapped`;
}

export function Frameworks() {
  const q = useFrameworks();
  const operator = useCan("compliance", "operator");
  return (
    <section className={s.island} aria-labelledby="cmp-fw">
      <div className={s.head}><h2 id="cmp-fw">Own frameworks</h2></div>
      <p className={s.lede}>Your own list of rules, such as a customer's security questionnaire. Each item is mapped to the controls that meet it, and counts as covered only when all of them are met.</p>
      <Load q={q} what="The frameworks">{() => <>
        {q.data!.length === 0 && <p className={s.empty}>No own framework yet.</p>}
        <ul className={s.list}>{q.data!.map(f => <li key={f.id}><a className={`${s.row} ${s.fwrow}`} href={`#/compliance/frameworks/${f.id}`}><span><b>{f.title}</b>{f.version && <span className={s.hint}> {f.version}</span>}</span><span className={s.count}>{f.items} items, {(f.items ?? 0) - (f.mapped ?? 0)} not mapped</span></a></li>)}</ul>
      </>}</Load>
      {operator ? <Import /> : <div className={s.act}><Denied label="Import a framework" need="operator" primary /></div>}
    </section>
  );
}

function Import() {
  const [text, setText] = useState("");
  const [seen, setSeen] = useState<FwPreview>();
  const [copied, setCopied] = useState(false);
  const [saved, setSaved] = useState(false);
  const check = useFwChange(previewFramework);
  const save = useFwChange(saveFramework);
  const run = (t: string) => { setSaved(false); setText(t); setSeen(undefined); if (t.trim()) check.mutate(t, { onSuccess: setSeen }); };
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget, version = field(e, "version");
    save.mutate({ title: field(e, "title"), text, ...(version && { version }) }, { onSuccess: () => { form.reset(); setText(""); setSeen(undefined); setSaved(true); } });
  };
  const bad = !!seen && seen.problems.length > 0;
  return (
    <form className={s.form} onSubmit={submit} aria-label="Import a framework">
      <p className={s.hint}>Paste the cells from Excel, or choose a CSV. The first row names the columns: <b>ref</b>, <b>title</b>, <b>text</b> and <b>controls</b> (control ids such as ACC-1, or ISO 27001 numbers such as 5.1, separated by commas). Nothing is saved until the preview shows no problem.</p>
      <label>Title<input name="title" required maxLength={200} /></label>
      <label>Version (optional)<input name="version" maxLength={40} /></label>
      <label>Cells<textarea value={text} onChange={e => run(e.target.value)} rows={6} aria-label="Cells" placeholder={EXAMPLE} /></label>
      <label>Or a CSV file<input type="file" accept=".csv,.tsv,.txt" onChange={e => { const box = e.target; void box.files?.[0]?.arrayBuffer().then(b => { run(decode(b)); box.value = ""; }); }} /></label>
      <div className={s.act}><button type="button" className={s.btn} onClick={() => void navigator.clipboard?.writeText(EXAMPLE).then(() => setCopied(true))}>Copy an example</button>{copied && <span className={s.hint} role="status">Copied.</span>}</div>
      {check.isError && <Failed error={check.error} />}
      {bad && <ul className={s.list} role="alert" aria-label="Problems">{seen!.problems.map((p, i) => <li key={i} className={s.err}>Row {p.row}: {p.reason}</li>)}</ul>}
      {seen && !bad && <p className={s.hint} role="status">{seen.rows.length} items, {seen.rows.filter(r => r.controls.length === 0).length} not mapped.</p>}
      <Failed error={save.error} />
      <div className={s.act}><button type="submit" className={`${s.btn} ${s.primary}`} disabled={!seen || bad || seen.rows.length === 0 || save.isPending}>Save framework</button>{saved && <span className={s.hint} role="status">Saved.</span>}</div>
    </form>
  );
}

export function FrameworkPage({ id }: { id: string }) {
  const q = useFramework(id);
  const process = useProcess();
  const library = useLibrary();
  const admin = useCan("compliance", "admin");
  const remove = useFwChange(deleteFramework);
  const [asked, setAsked] = useState(false);
  const view = process.data?.scan ? process.data : undefined;
  return (
    <section className={s.island} aria-labelledby="cmp-fwp">
      <div className={s.crumb}><a href="#/compliance/frameworks">Own frameworks</a></div>
      <Load q={q} what="The framework">{() => {
        const f = q.data!;
        return <>
          <div className={s.head}><h2 id="cmp-fwp">{f.title}</h2></div>
          <p className={s.lede}>{f.version && `${f.version}. `}{view ? summary(f.items, view) : `${f.items.length} items. Run a scan to see which are covered.`}</p>
          <ul className={s.list}>{f.items.map(i => <ItemRow key={i.id} fw={id} item={i} view={view} ids={library.data?.controls.map(c => c.id) ?? []} />)}</ul>
          {admin && <div className={s.act}><button type="button" className={s.btn} onClick={() => { remove.reset(); setAsked(true); }}>Remove framework</button>
            {asked && <ReviewSheet title={`Remove “${f.title}”?`} busy={remove.isPending} confirmLabel="Remove it" cancelLabel="Keep it" danger
              onConfirm={() => remove.mutate(id, { onSuccess: () => { setAsked(false); location.hash = "#/compliance/frameworks"; } })} onCancel={() => setAsked(false)} error={remove.error && failure(remove.error)}
              facts={[["What changes", "The framework and its mapping are removed."], ["What stays", "Controls, answers and evidence."]]} />}</div>}
        </>;
      }}</Load>
    </section>
  );
}

function ItemRow({ fw, item, view, ids }: { fw: string; item: FwItem; view?: Process; ids: string[] }) {
  const operator = useCan("compliance", "operator");
  const [value, setValue] = useState(item.controls.join(", "));
  const change = useFwChange(mapFwItem);
  const st = view ? itemState(item.controls, view) : item.controls.length ? "unchecked" : "unmapped";
  const submit = (e: FormEvent) => { e.preventDefault(); change.mutate({ id: fw, item: item.id, version: item.version, controls: value.split(/[,;\s]+/).filter(Boolean) }); };
  return (
    <li>
      <details className={s.issue}>
        <summary><span className={s.badge} title={st === "unmapped" ? "Not mapped to any control, so not checked" : undefined} data-g={st === "covered" ? "done" : st === "open" || st === "unmapped" ? "warn" : undefined}>{WORD[st]}</span><span className={s.cut}><b>{item.ref} {item.title}</b></span></summary>
        <div className={s.fix}>
          {item.text && <p>{item.text}</p>}
          <p className={s.maps}>{item.controls.length ? item.controls.map(c => <a key={c} href={controlHash(c)}>{c}{view && ` (${controlState(view, c).kind})`}</a>) : "No control is mapped to this item."}</p>
          {operator && <form onSubmit={submit} className={s.act}>
            <label>Controls<input list="cmp-fw-controls" value={value} onChange={e => setValue(e.target.value)} /></label>
            <datalist id="cmp-fw-controls">{ids.map(c => <option key={c} value={c} />)}</datalist>
            <button type="submit" className={s.btn} disabled={change.isPending}>Save mapping</button>
            {isChanged(change.error) ? <ChangedNotice error={change.error} onLoad={() => { setValue(item.controls.join(", ")); change.reset(); }} /> : change.isError && <p className={s.err} role="alert">{failure(change.error)}</p>}
          </form>}
        </div>
      </details>
    </li>
  );
}
