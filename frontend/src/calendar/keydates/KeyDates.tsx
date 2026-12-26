import { useEffect, useRef, useState } from "react";
import { ChangedNotice, GoneNotice, isChanged, isGone, useLastSeen } from "../../api/Changed";
import { failure } from "../../api/http";
import { useNeeds } from "../../api/useNeeds";
import { OwnerPicker, usePeople } from "../../features/people/OwnerPicker";
import { createKeyDate, removeKeyDate, updateKeyDate } from "../api/client";
import { useReread } from "../api/reread";
import type { KeyDateIn, KeyDateOut, Repeats } from "../api/types";
import styles from "../Calendar.module.css";
import { focusField, invalidProps, orAsk, useDiscardGuard, type FormError } from "../Panel";
import { DateField } from "../picker/DateField";
import { longDay } from "../time";
import { daysBetween } from "../views/items";

const REPEATS: [Repeats, string][] = [["never", "Never"], ["monthly", "Every month"], ["yearly", "Every year"]];
const formOf = (k: KeyDateOut): KeyDateIn => ({ name: k.name, date: k.date, repeats: k.repeats, notice_days: k.notice_days, owner_id: k.owner.id, amount: k.amount, link: k.link, note: k.note });
const blank = (date: string): KeyDateIn => ({ name: "", date, repeats: "yearly", notice_days: 30, owner_id: null, amount: "", link: "", note: "" });
const days = (n: number) => `${n} ${n === 1 ? "day" : "days"}`;
/** What matters in the list: how long is left to act. */
const leftText = (k: KeyDateOut, today: string) => {
  if (k.state !== "active") return k.state === "done" ? "Done" : "Cancelled";
  const n = daysBetween(today, k.last_day);
  return `Last day to act ${longDay(k.last_day)}, ${n === 0 ? "today" : n > 0 ? `in ${days(n)}` : `${days(-n)} ago`}`;
};

interface Props { keyDates: KeyDateOut[] | undefined; /** A date to show opened, from the calendar. */ open?: string; zone: string; today: string; onChanged(): void }

export default function KeyDates({ keyDates, open, zone, today, onChanged }: Props) {
  const needs = useNeeds("calendar", "operator", "Calendar");
  const [selected, setSelected] = useState<string | null>(open ?? null);
  useEffect(() => { if (open) setSelected(open); }, [open]);
  const current = keyDates?.find(k => k.id === selected) ?? null;
  const { seen, gone } = useLastSeen(current, !!selected);
  const people = usePeople().data?.people;
  // An owner whose account is gone or turned off is shown as no owner, never as a stale name.
  const ownerName = (k: KeyDateOut) => (people && !people.some(p => p.id === k.owner.id) ? "No owner" : k.owner.name);
  return (
    <div className={styles.scroll} style={{ paddingTop: 18 }}>
      <div className={styles.row} style={{ marginBottom: 12 }}><h2 style={{ margin: 0, fontSize: 15, flex: 1 }}>Key dates</h2><button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={!!needs} title={needs ?? undefined} onClick={() => { if (selected !== "") orAsk(() => setSelected("")); }}>New</button></div>
      <div className={styles.split}>
        <div className={styles.stack}>
          {keyDates === undefined && <span className={styles.hint} role="status">Loading the key dates…</span>}
          {keyDates?.map(k => (
            <button key={k.id} type="button" className={styles.listCard} aria-current={selected === k.id} onClick={() => { if (selected !== k.id) orAsk(() => setSelected(k.id)); }}>
              <b>{k.name}</b>
              <span>{leftText(k, today)}</span>
              <span className={styles.hint}>Date {longDay(k.date)}, {days(k.notice_days)} notice, {ownerName(k)}{k.task ? ", task open" : ""}</span>
            </button>
          ))}
          {keyDates?.length === 0 && <span className={styles.hint}>No key dates yet. Write down something like "Accounting software renews 1 March, 60 days notice", and its owner gets a task to keep or cancel it before it is too late.</span>}
        </div>
        {selected !== null && (selected === "" || seen) && <Editor key={selected} existing={selected === "" ? null : seen} gone={gone} zone={zone} today={today} onChanged={onChanged} onDone={() => setSelected(null)} />}
      </div>
    </div>
  );
}

function Editor({ existing, gone, zone, today, onChanged, onDone }: { existing: KeyDateOut | null; gone: boolean; zone: string; today: string; onChanged(): void; onDone(): void }) {
  const needs = useNeeds("calendar", "operator", "Calendar");
  const [form, setForm] = useState<KeyDateIn>(existing ? formOf(existing) : blank(today));
  const [version, setVersion] = useState(existing?.version);
  const [error, setError] = useState<FormError | null>(null);
  const [refused, setRefused] = useState<unknown>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const kept = !!existing?.managed;
  const first = useRef(JSON.stringify(form));
  const guard = useDiscardGuard(JSON.stringify(form) !== first.current, onDone);
  const top = useRef<HTMLFormElement>(null);
  useEffect(() => { top.current?.scrollIntoView?.({ block: "nearest" }); }, []);
  const reread = useReread();
  const patch = (p: Partial<KeyDateIn>) => { setForm(f => ({ ...f, ...p })); setError(null); };

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    setRefused(null);
    try { await work(); onChanged(); onDone(); } catch (err) {
      setRefused(err);
      if (!isChanged(err) && !isGone(err)) setError({ text: failure(err) });
      setConfirm(false);
    } finally { setBusy(false); }
  };
  const save = (v = version) => {
    const problem = (field: string, text: string) => { setError({ field, text }); focusField(field); };
    if (!form.name.trim()) return problem("kd-name", "Give the date a name.");
    if (!form.date) return problem("kd-date", "Pick the date.");
    if (!Number.isInteger(form.notice_days) || form.notice_days < 0 || form.notice_days > 730) return problem("kd-notice", "Days of notice has to be a whole number from 0 to 730.");
    if (!form.owner_id) return problem("kd-owner", "Pick who owns this date.");
    if (!kept && form.link.trim() && !/^https?:\/\/[^/\s]/i.test(form.link.trim())) return problem("kd-link", "A link has to start with http:// or https://.");
    const body = { ...form, name: form.name.trim(), amount: form.amount.trim(), link: form.link.trim(), note: form.note.trim() };
    return run(() => (existing ? updateKeyDate(existing.id, { ...body, version: v }) : createKeyDate(body)));
  };

  return (
    <form ref={top} className={`${styles.dialog} ${styles.editor}`} aria-label="Key date" noValidate onSubmit={e => { e.preventDefault(); void save(); }}>
      <h3 className={styles.editorHead}>{existing ? "Edit key date" : "New key date"}</h3>
      <div className={styles.editorBody}>
        <fieldset disabled={!!needs} className={styles.bare}>
          {kept && <p className={styles.hint} style={{ margin: 0 }}>Monitoring keeps the name, date and link of this key date and moves it when the certificate is renewed. You can change the owner, the notice and the note.</p>}
          <div className={styles.field}><label htmlFor="kd-name">Name</label><input id="kd-name" maxLength={140} readOnly={kept} {...invalidProps(error, "kd-name")} value={form.name} onChange={e => patch({ name: e.target.value })} /></div>
          <div className={styles.field}><label htmlFor="kd-date">Date</label><DateField id="kd-date" mode="date" disabled={kept} zone={zone} value={form.date} onChange={date => patch({ date })} {...invalidProps(error, "kd-date")} /></div>
          <div className={styles.field}><label htmlFor="kd-repeats">Repeats</label><select id="kd-repeats" disabled={kept} value={form.repeats} onChange={e => patch({ repeats: e.target.value as Repeats })}>{REPEATS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}</select></div>
          <div className={styles.field}><label htmlFor="kd-notice">Days of notice</label><input id="kd-notice" type="number" min={0} max={730} {...invalidProps(error, "kd-notice")} value={Number.isNaN(form.notice_days) ? "" : form.notice_days} onChange={e => patch({ notice_days: e.target.value === "" ? NaN : +e.target.value })} /></div>
          <OwnerPicker name="owner_id" className={styles.field} id={form.owner_id} current={existing?.owner.name} onPick={owner_id => patch({ owner_id })} />
          <div className={styles.field}><label htmlFor="kd-amount">Amount (optional)</label><input id="kd-amount" maxLength={100} value={form.amount} onChange={e => patch({ amount: e.target.value })} /></div>
          <div className={styles.field}><label htmlFor="kd-link">Link (optional)</label><input id="kd-link" type="url" maxLength={2000} readOnly={kept} {...invalidProps(error, "kd-link")} value={form.link} onChange={e => patch({ link: e.target.value })} />{existing?.managed && existing.link.startsWith("#/") && <a href={existing.link}>Open the check</a>}{existing && /^https?:\/\//i.test(existing.link) && <a href={existing.link} target="_blank" rel="noreferrer">Open the saved link</a>}</div>
          <div className={styles.field}><label htmlFor="kd-note">Note (optional)</label><textarea id="kd-note" maxLength={2000} value={form.note} onChange={e => patch({ note: e.target.value })} /></div>
          <p className={styles.hint} style={{ margin: 0 }}>Everyone with Calendar can see the amount and the note. The owner gets a task 14 days before the last day to act.</p>
          <ChangedNotice error={refused} busy={busy} reread={reread} ready={!gone}
            onLoad={() => { const f = formOf(existing!); setForm(f); first.current = JSON.stringify(f); setVersion(existing!.version); setRefused(null); }}
            onKeep={() => void save(existing!.version)} />
          <GoneNotice on={gone || isGone(refused)} onClose={onDone} />
          {error && <p id="panel-error" className={styles.err} role="alert">{error.text}</p>}
          {confirm && (
            <div className={styles.dialog} role="alertdialog" aria-label="Delete key date">
              <span>Delete this key date? Its open task goes too. Finished tasks stay on the board.</span>
              <div className={styles.row}>
                <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void run(() => removeKeyDate(existing!.id))}>Yes, delete key date</button>
                <button type="button" className={styles.btn} autoFocus onClick={() => setConfirm(false)}>Cancel</button>
              </div>
            </div>
          )}
        </fieldset>
      </div>
      {guard.asking && (
        <div className={styles.dialog} role="alertdialog" aria-label="Unsaved changes">
          <span>Close without saving? Your changes will be lost.</span>
          <div className={styles.row}>
            <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={guard.discard}>Close without saving</button>
            <button type="button" className={styles.btn} autoFocus onClick={() => { guard.keep(); top.current?.querySelector<HTMLElement>("input")?.focus(); }}>Keep editing</button>
          </div>
        </div>
      )}
      <div className={`${styles.row} ${styles.wrap}`}>
        <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || !!needs || gone} title={needs ?? undefined}>Save key date</button>
        {existing && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={!!needs || gone} title={needs ?? undefined} onClick={() => setConfirm(true)}>Delete key date</button>}
        <button type="button" className={styles.btn} onClick={guard.close}>Close</button>
      </div>
    </form>
  );
}
