import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { failure } from "../../api/http";
import { decidePto, listTeam, setTimeOff } from "../api/client";
import { useReread } from "../api/reread";
import type { AwayOut, PersonOut, PtoOut } from "../api/types";
import styles from "../Calendar.module.css";
import Panel from "../Panel";
import { Avatar, PTO_NAMES, ROLE_NAMES, dayText, ptoTone } from "./bits";
import css from "./OnCall.module.css";
import { daysBetween } from "../views/items";
import { balance, isFull, workdays, workdaysByYear } from "./oncall";

export const daysText = (n: number) => `${n} ${n === 1 ? "day" : "days"}`;
/** "Thu 24 Dec" or "Thu 24 Dec to Fri 25 Dec" */
export const spanText = (p: { start_date: string; end_date: string }) => (p.start_date === p.end_date ? dayText(p.start_date) : `${dayText(p.start_date)} to ${dayText(p.end_date)}`);

interface RequestsProps {
  people: PersonOut[];
  pto: (AwayOut | PtoOut)[];
  today: string;
  /** The request a link from Today points at. */
  item?: string;
  onRota(): void;
  onChanged(): void;
}

/** The requests this person can answer. Nothing at all for everyone else. */
export function Requests({ people, pto, today, item, onRota, onChanged }: RequestsProps) {
  const [rejecting, setRejecting] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  // Kept above the cards: a card that was answered goes away, and what happened to it must not.
  const [said, setSaid] = useState<{ text: string; rota?: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const head = useRef<HTMLHeadingElement>(null);
  const waiting = pto.filter(isFull).filter(p => p.on_call).sort((a, b) => a.start_date.localeCompare(b.start_date));
  const nameOf = (p: PtoOut) => people.find(x => x.id === p.person_id)?.name ?? "Someone";

  const answer = async (p: PtoOut, approve: boolean) => {
    if (sending.current) return;
    setError(null); setSaid(null);
    if (!approve && !reason.trim()) { setError(`Say why, so ${nameOf(p)} knows what to change.`); document.getElementById("pp-reason")?.focus(); return; }
    sending.current = true; setBusy(true);
    try {
      await decidePto(p.id, { approve, reason: approve ? "" : reason.trim(), version: p.version });
      setSaid({ text: `You ${approve ? "approved" : "rejected"} ${nameOf(p)}'s days off, ${spanText(p)}.${approve && p.on_call?.length ? ` Nobody is on call for ${nameOf(p)}'s shift then unless someone takes it.` : ""}`, rota: approve && !!p.on_call?.length });
      setRejecting(null); setReason("");
    } catch (err) { setError(failure(err)); } finally {
      sending.current = false; setBusy(false);
      onChanged(); // also after a refusal: someone else may have answered first
      head.current?.focus({ preventScroll: true });
    }
  };

  if (!waiting.length && !said && !error) return null;
  return (
    <section className={css.panel} aria-labelledby="pp-asks">
      <div className={css.sec}>
        <h3 id="pp-asks" ref={head} tabIndex={-1}>Waiting for your answer</h3>
        {error && <div className={styles.alert} data-tone="bad" role="alert"><div>{error}</div></div>}
        {said && (
          <div className={styles.alert} data-tone={said.rota ? "warn" : "ok"} role="status">
            <div>{said.text}</div>
            {said.rota && <button type="button" className={styles.btn} onClick={onRota}>Open the rota</button>}
          </div>
        )}
        {!waiting.length && <span className={styles.hint}>No requests are waiting.</span>}
      </div>
      {waiting.map(p => {
        const who = people.find(x => x.id === p.person_id);
        const name = nameOf(p);
        const allowed = p.kind === "national" ? who?.national_days : p.kind === "vacation" ? who?.pto_days : null;
        const counted = pto.filter(isFull).filter(x => x.person_id === p.person_id && (x.state === "approved" || x.id === p.id)).map(x => ({ ...x, state: "approved" as const }));
        const after = allowed == null ? [] : Object.keys(workdaysByYear(p.start_date, p.end_date)).map(y => ({ y, left: balance(counted, Number(y), allowed, today, p.kind).left }));
        const over = after.some(a => a.left < 0);
        return (
          <article key={p.id} data-off={p.id} className={css.ask} aria-current={item === p.id} aria-label={`${name}, ${spanText(p)}`}>
            <Avatar id={p.person_id} name={name} size={36} />
            <div className={css.askBody}>
              <b>{name} asks for {daysText(workdays(p.start_date, p.end_date) || daysBetween(p.start_date, p.end_date) + 1)}</b>
              <span className={css.askDates}>{spanText(p)}</span>
              <span className={css.small}><span className={ptoTone(p.kind)}><i className={css.kindDot} />{PTO_NAMES[p.kind]}</span>{p.note && `: ${p.note}`}</span>
              {after.length > 0 && <span className={css.small}>{after.map(a => (a.left < 0 ? `${daysText(-a.left)} more than ${name} has in ${a.y}` : `Leaves ${daysText(a.left)} in ${a.y}`)).join(". ")}.{over && " You can still approve."}</span>}
              {!!p.also_away?.length && <span className={css.small}>Also away: {p.also_away.join(", ")}.</span>}
              {!!p.on_call?.length && (
                <div className={styles.alert} data-tone="warn">
                  <div><b>On call then: {p.on_call.map(r => ROLE_NAMES[r]).join(" and ")}.</b>Approving does not change the rota.</div>
                  <button type="button" className={styles.btn} onClick={onRota}>Open the rota</button>
                </div>
              )}
              {rejecting === p.id ? (
                <form className={css.askReason} onSubmit={e => { e.preventDefault(); void answer(p, false); }}>
                  <div className={styles.field}><label htmlFor="pp-reason">Why not?</label><input id="pp-reason" autoFocus maxLength={300} value={reason} onChange={e => { setReason(e.target.value); setError(null); }} /></div>
                  <div className={styles.row}>
                    <button type="submit" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy}>Reject days off</button>
                    <button type="button" className={styles.btn} disabled={busy} onClick={() => { setRejecting(null); setReason(""); setError(null); }}>Cancel</button>
                  </div>
                </form>
              ) : (
                <div className={styles.row}>
                  <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy} aria-label={`Approve ${name}, ${spanText(p)}`} onClick={() => void answer(p, true)}>Approve</button>
                  <button type="button" className={styles.btn} disabled={busy} aria-label={`Reject ${name}, ${spanText(p)}`} onClick={() => { setSaid(null); setError(null); setReason(""); setRejecting(p.id); }}>Reject</button>
                </div>
              )}
            </div>
          </article>
        );
      })}
    </section>
  );
}

const NUMBERS = [["pto", "Vacation days per year"], ["national", "National days per year"]] as const;
const start = (p: PersonOut) => ({ account: p.account_id ?? "", approver: p.approver_id === p.account_id ? "" : p.approver_id ?? "", pto: String(p.pto_days ?? ""), national: String(p.national_days ?? ""), version: p.time_off_version });

/** Whose record this is, who answers their requests and how many days they have. Calendar admins only. */
export function TimeOffPanel({ person, people, rows, onClose, onSaved }: { person: PersonOut | undefined; people: PersonOut[]; /** How many days off the record already holds. */ rows: number; onClose(): void; onSaved(): void }) {
  const reread = useReread();
  const team = useQuery({ queryKey: ["calendar", "team"], queryFn: listTeam });
  const [form, setForm] = useState(() => (person ? start(person) : null));
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const [error, setError] = useState<{ field?: string; text: string } | null>(null);
  const [refused, setRefused] = useState<unknown>(null);
  if (!form) return null;
  const set = (patch: Partial<typeof form>) => setForm({ ...form, ...patch });

  const save = async (version = form.version) => {
    if (sending.current || !person) return;
    for (const [k, label] of NUMBERS) if (form[k] && !(/^\d+$/.test(form[k]) && Number(form[k]) <= 366)) return setError({ field: `to-${k}`, text: `${label}: type a whole number from 0 to 366, or leave it empty.` });
    const days = (v: string) => (v ? Number(v) : null);
    sending.current = true; setBusy(true); setRefused(null);
    try {
      await setTimeOff(person.id, { account_id: form.account || null, approver_id: form.approver || null, pto_days: days(form.pto), national_days: days(form.national), version });
      onSaved(); onClose();
    } catch (err) { if (isChanged(err) || isGone(err)) setRefused(err); else setError({ text: failure(err) }); } finally { sending.current = false; setBusy(false); }
  };
  // The server never moves days off to another account: they are private to whoever asked for them.
  const kept = !!person?.account_id && rows > 0;
  const taken = (id: string) => people.find(p => p.id !== person?.id && p.account_id === id)?.name;
  const nameOf = (id: string) => team.data?.find(a => a.id === id)?.name;
  const missing = (id: string) => id && team.data && !nameOf(id) ? <option value={id}>An account that was removed</option> : null;

  return (
    <Panel label={`Time off for ${person?.name ?? "a removed person"}`} title={`Time off for ${person?.name ?? "a removed person"}`} onClose={onClose} onSubmit={() => void save()} onEdit={() => setError(null)} busy={busy} error={team.isError ? { text: `The accounts could not be loaded. ${failure(team.error)}` } : error}
      footer={<>
        <button type="button" className={`${styles.btn} ${styles.push}`} data-keep onClick={onClose}>Cancel</button>
        <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || !person || !team.data}>Save time off</button>
      </>}>
      <ChangedNotice error={refused} busy={busy} reread={reread} ready={!!person}
        onLoad={() => { if (person) { setForm(start(person)); setRefused(null); } }}
        onKeep={() => { if (person) void save(person.time_off_version); }} />
      <GoneNotice on={!person || isGone(refused)} onClose={onClose} />
      <div className={styles.field}>
        <label htmlFor="to-account">Account</label>
        <select id="to-account" value={form.account} disabled={!team.data || kept} onChange={e => set({ account: e.target.value, approver: form.approver === e.target.value ? "" : form.approver })}>
          <option value="">No account</option>
          {missing(form.account)}
          {team.data?.map(a => <option key={a.id} value={a.id} disabled={!!taken(a.id)}>{a.name}{taken(a.id) ? ` (is ${taken(a.id)} here)` : ""}</option>)}
        </select>
        <span className={styles.hint}>Who signs in as this person. They see and change this person's days off.{kept && " It stays the same while days off are kept here."}</span>
      </div>
      {form.account && form.account !== (person?.account_id ?? "") && rows > 0 && (
        <div className={styles.alert} data-tone="warn" role="status"><div>{nameOf(form.account)} will see the days off already kept here, with their types and notes. You can't change the account again while they are kept.</div></div>
      )}
      <div className={styles.field}>
        <label htmlFor="to-approver">Approver</label>
        <select id="to-approver" value={form.approver} disabled={!team.data} onChange={e => set({ approver: e.target.value })}>
          <option value="">Any Calendar admin</option>
          {missing(form.approver)}
          {team.data?.filter(a => a.id !== form.account).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <span className={styles.hint}>Answers the requests and sees their types and notes. Calendar admins always can too.</span>
      </div>
      <div className={css.grid2}>
        {NUMBERS.map(([k, label]) => (
          <div key={k} className={styles.field}><label htmlFor={`to-${k}`}>{label}</label><input id={`to-${k}`} inputMode="numeric" maxLength={3} placeholder="Not set" value={form[k]} aria-invalid={error?.field === `to-${k}` || undefined} onChange={e => set({ [k]: e.target.value.trim() })} /></div>
        ))}
      </div>
    </Panel>
  );
}

/** Where a link from Today leads when there is no card or row of one's own to show: who answered, or that it is gone. */
export function Elsewhere({ item, people, pto, loading }: { item: string | undefined; people: PersonOut[]; pto: (AwayOut | PtoOut)[]; loading: boolean }) {
  const row = pto.find(p => p.id === item);
  // Bring what the link names into view once it is on the page.
  const there = !!row;
  useEffect(() => { if (item && there) document.querySelector(`[data-off="${item}"]`)?.scrollIntoView?.({ block: "center" }); }, [item, there]);
  // Once shown as a card or a row, what the person did with it is said there.
  const shown = useRef<string>(undefined);
  if (row && isFull(row) && (row.mine || row.on_call)) shown.current = item;
  if (!item || loading || shown.current === item) return null;
  const name = people.find(p => p.id === row?.person_id)?.name ?? "This person";
  return (
    <p className={styles.note} role="status" style={{ margin: "0 18px 12px" }}>
      {!row ? "These days off are no longer here. The request may have been taken back or rejected."
        : isFull(row) && row.state === "rejected" ? `${name}'s request for ${spanText(row)} was rejected${row.decided_by ? ` by ${row.decided_by}` : ""}.`
        : `${name} is away ${spanText(row)}${isFull(row) && row.decided_by ? `, approved by ${row.decided_by}` : ""}.`}
    </p>
  );
}
