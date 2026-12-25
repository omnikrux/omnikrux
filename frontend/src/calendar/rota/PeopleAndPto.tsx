import { useEffect, useRef, useState } from "react";
import { failure } from "../../api/http";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { useCan } from "../../api/useCan";
import { useNeeds } from "../../api/useNeeds";
import { useReread } from "../api/reread";
import { addPerson, addPto, removePerson, removePto, updatePerson, updatePto } from "../api/client";
import type { AwayOut, OncallSettings, PersonIn, PersonOut, PtoKind, PtoOut, ShiftOut } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import { monthGrid, weekStart } from "../time";
import { weekdayIndex } from "../views/items";
import Panel from "../Panel";
import { Avatar, Copy, PTO_NAMES, ROLE_NAMES, dayText, intent, ptoTone, useLoading, when } from "./bits";
import { balance, isAway, isFull, ptoClashes, ptoStatus, workdays, workdaysByYear } from "./oncall";
import { Elsewhere, Requests, TimeOffPanel, daysText, spanText } from "./TimeOff";
import css from "./OnCall.module.css";

interface Props {
  people: PersonOut[];
  /** One's own in full; of others only the days, unless this person is their approver or an admin. */
  pto: (AwayOut | PtoOut)[];
  /** The days off a link from Today points at. */
  item?: string;
  settings: OncallSettings | undefined;
  rota: ShiftOut[];
  today: string;
  now: Date;
  zone: string;
  onBack(): void;
  onChanged(what: "people" | "pto"): void; // only that list is refetched (R20)
}

const EMPTY: PersonIn = { name: "", email: "", phone: "", pager: "", role: "" };
const ROLE_CHIPS = ["SRE", "DBA", "Platform", "Network", "Security"];
const STATUS_TONE = { Taken: "okx-badge--plain", Planned: "okx-badge--info", Now: "okx-badge--warning", Waiting: "okx-badge--warning", Rejected: "okx-badge--danger" } as const;
const PEN = <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M11 2.5l2.5 2.5L6 12.5 3 13l.5-3z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></svg>;
const SUN = <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><circle cx="8" cy="8" r="2.8" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M8 1.5v1.8M8 12.7v1.8M1.5 8h1.8M12.7 8h1.8M3.4 3.4l1.3 1.3M11.3 11.3l1.3 1.3M3.4 12.6l1.3-1.3M11.3 4.7l1.3-1.3" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></svg>;
const BIN = <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></svg>;

export default function PeopleAndPto({ people, pto, item, settings, rota, today, now, zone, onBack, onChanged }: Props) {
  const reread = useReread();
  const needs = useNeeds("calendar", "operator", "Calendar");
  const isAdmin = useCan("calendar", "admin");
  const me = people.find(p => p.is_me) ?? null;
  const byStart = (a: AwayOut, b: AwayOut) => a.start_date.localeCompare(b.start_date);
  const mine = pto.filter(isFull).filter(p => p.mine).sort(byStart);
  const awaySoon = pto.filter(p => isAway(p) && !(isFull(p) && p.mine) && p.end_date >= today).sort(byStart);
  const thisYear = Number(today.slice(0, 4));
  const [year, setYear] = useState(thisYear);
  // A link to one of my own rows shows the year it is in.
  const linkedYear = mine.find(p => p.id === item)?.start_date.slice(0, 4);
  useEffect(() => { if (linkedYear) setYear(Number(linkedYear)); }, [linkedYear, item]);
  // Without a record yet, the days a new one starts with.
  const allowanceOf = (k: PtoKind) => (k === "national" ? (me ?? settings)?.national_days : (me ?? settings)?.pto_days) ?? null;
  const comingUp = (id: string) => rota.filter(s => s.person_id === id && new Date(s.ends_at) > now).length;

  // People form
  const loading = useLoading("people", "pto");
  const [form, setForm] = useState<{ id: string | null; body: PersonIn; version?: string } | null>(() => {
    if (!intent.addPerson) return null; // sent here by "Add a person" in a popover
    intent.addPerson = false;
    return { id: null, body: EMPTY };
  });
  const [rError, setRError] = useState<string | null>(null);
  const addBtn = useRef<HTMLButtonElement>(null);
  const [removing, setRemoving] = useState<PersonOut | null>(null);
  const [pError, setPError] = useState<string | null>(null);
  const [pRefused, setPRefused] = useState<unknown>(null); // a 409 or 404 on save: shown as a notice, the typed text stays
  const editP = (p: PersonOut | null) => { setForm({ id: p?.id ?? null, version: p?.version, body: p ? { name: p.name, email: p.email, phone: p.phone, pager: p.pager, role: p.role } : EMPTY }); setPError(null); setPRefused(null); setRemoving(null); setRError(null); setTimeOffFor(null); };
  const [timeOffFor, setTimeOffFor] = useState<string | null>(null);
  const openTimeOff = (p: PersonOut) => { setForm(null); setRemoving(null); setTimeOffFor(p.id); };
  const setP = (patch: Partial<PersonIn>) => { setForm(f => f && { ...f, body: { ...f.body, ...patch } }); setPError(null); };
  const [busyP, setBusyP] = useState(false);
  const sending = useRef(false); // a second click or Enter before the first save answers must not send again
  const sendP = async (id: string | null, body: PersonIn, version?: string) => {
    if (sending.current) return;
    sending.current = true; setBusyP(true); setPRefused(null);
    try { await (id ? updatePerson(id, { ...body, version }) : addPerson(body)); setForm(null); onChanged("people"); } catch (err) {
      if (isChanged(err) || isGone(err)) { setPRefused(err); if (isGone(err)) onChanged("people"); } else setPError(failure(err));
    } finally { sending.current = false; setBusyP(false); }
  };
  const saveP = async (version = form?.version) => {
    if (!form) return;
    const body = { ...form.body, name: form.body.name.trim(), email: form.body.email.trim(), phone: form.body.phone.trim(), pager: form.body.pager.trim(), role: form.body.role.trim() };
    if (!body.name) return setPError("Type the person's name.");
    await sendP(form.id, body, version);
  };
  const dropP = async (p: PersonOut) => { try { await removePerson(p.id); setRemoving(null); setForm(null); onChanged("people"); addBtn.current?.focus({ preventScroll: true }); } catch (err) { setRError(failure(err)); } };
  const editing = form?.id ? people.find(p => p.id === form.id) : undefined;
  const pGone = !!form?.id && !editing; // the list no longer holds the person this form was opened on

  // Days off form
  const [kind, setKind] = useState<PtoKind>("vacation");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [note, setNote] = useState("");
  const [ptoId, setPtoId] = useState<string | null>(null);
  const [ptoVersion, setPtoVersion] = useState<string | undefined>();
  const [oRefused, setORefused] = useState<unknown>(null);
  const [month, setMonth] = useState(today.slice(0, 7));
  const [pickEnd, setPickEnd] = useState(false);
  const [dropping, setDropping] = useState<PtoOut | null>(null);
  const [dropError, setDropError] = useState<string | null>(null);
  const [oError, setOError] = useState<string | null>(null);
  const [offOpen, setOffOpen] = useState(false);
  const [sent, setSent] = useState<string | null>(null); // what the server did with the days just saved
  const resetO = () => { setOffOpen(false); setKind("vacation"); setFrom(""); setTo(""); setNote(""); setPtoId(null); setPtoVersion(undefined); setPickEnd(false); setOError(null); setORefused(null); };
  const editO = (p: PtoOut) => { setSent(null); setOffOpen(true); setKind(p.kind); setFrom(p.start_date); setTo(p.end_date); setNote(p.note); setPtoId(p.id); setPtoVersion(p.version); setMonth(p.start_date.slice(0, 7)); setOError(null); setORefused(null); };
  const pickDay = (d: string) => {
    setOError(null);
    setYear(Number(d.slice(0, 4)));
    if (!pickEnd || !from || d < from) { setFrom(d); setTo(d); setPickEnd(true); } else { setTo(d); setPickEnd(false); }
  };
  const range = /^\d{4}-\d\d-\d\d$/.test(from) && /^\d{4}-\d\d-\d\d$/.test(to) && from <= to;
  const others = mine.filter(p => p.id !== ptoId && p.state !== "rejected");
  const candidate = range ? { person_id: me?.id ?? "", id: "new", kind, state: "requested" as const, start_date: from, end_date: to } : null;
  // What is left once everything that waits, this too, is approved.
  const years = range ? Object.keys(workdaysByYear(from, to)) : [];
  const after = candidate ? (years.length ? years : [from.slice(0, 4)]).map(y => { const x = balance([...others, candidate], Number(y), allowanceOf(kind) ?? 0, today, kind); return { y, n: x.left - x.waiting }; }) : [];
  const overlap = candidate ? others.find(o => o.start_date <= to && o.end_date >= from) : undefined; // the server refuses it too; say so before showing days
  const clash = candidate && !overlap ? ptoClashes(rota, [candidate], me?.id ?? null, zone).filter(c => c.end > now)[0] : undefined;
  const [busyO, setBusyO] = useState(false);
  const sendingO = useRef(false);
  const sendO = async (body: { kind: PtoKind; start_date: string; end_date: string; note: string }, version?: string) => {
    if (sendingO.current) return;
    sendingO.current = true; setBusyO(true); setORefused(null);
    try {
      const row = await (ptoId ? updatePto(ptoId, { ...body, version }) : addPto(body));
      resetO();
      setSent(row.state === "requested" ? `Sent. ${me?.approver ?? "A Calendar admin"} can approve ${spanText(row)} now; until then the days do not count as away.` : `Saved: ${spanText(row)}.`);
      onChanged(me ? "pto" : "people"); // the first days off also make the person's own record
    } catch (err) {
      if (isChanged(err) || isGone(err)) { setORefused(err); if (isGone(err)) onChanged("pto"); } else setOError(failure(err));
    } finally { sendingO.current = false; setBusyO(false); }
  };
  const saveO = async (version = ptoVersion) => {
    if (!range) return setOError("Pick the first and the last day off.");
    await sendO({ kind, start_date: from, end_date: to, note: note.trim() }, version);
  };
  const livePto = ptoId ? mine.find(x => x.id === ptoId) : undefined;
  const oGone = !!ptoId && !livePto;
  const dropO = async (p: PtoOut) => { setDropError(null); try { await removePto(p.id); setDropping(null); setSent(null); if (ptoId === p.id) resetO(); onChanged("pto"); } catch (err) { setDropError(failure(err)); } };

  // Balance
  const allowance = (k: "vacation" | "national", what: string, label: string) => {
    const days = allowanceOf(k);
    if (days === null) return <p className={css.muted}>{`No ${what} per year set yet. A Calendar admin sets them.`}</p>;
    const x = balance(mine, year, days, today, k);
    const part = (n: number) => ({ width: `${Math.min(100, x.allowed ? (n / x.allowed) * 100 : 0)}%` });
    return (
      <>
        <div className={css.big}><b>{x.left}</b><span className={css.muted}>{what} left in {year}</span></div>
        <div className={css.meter} role="img" aria-label={`${label}: ${x.taken} taken and ${x.planned} planned of ${x.allowed} days`} style={{ margin: "10px 0" }}><i style={part(x.taken)} /><i style={part(x.planned)} /></div>
        <div className={css.boxes}>
          <div><small>Days per year</small><b>{x.allowed}</b></div>
          <div><small>Used</small><b>{x.used}</b><small>{x.taken} taken, {x.planned} planned</small></div>
          <div><small>Waiting</small><b>{x.waiting}</b><small>not counted as used yet</small></div>
        </div>
      </>
    );
  };
  const taken = (k: PtoKind) => { const n = balance(mine, year, 0, today, k).taken; return `${n} ${n === 1 ? "day" : "days"}`; };
  const yearRows = mine.filter(p => p.start_date <= `${year}-12-31` && p.end_date >= `${year}-01-01`);
  const next = yearRows.find(p => isAway(p) && p.end_date >= today); // none when the shown year has no coming days off (R18)
  const nextClashes = next && me ? ptoClashes(rota, [next], me.id, zone) : [];

  return (
    <div className={css.page}>
      <div className={styles.toolbar}>
        <h2>People and PTO</h2>
        <span className={styles.hint}>Both belong to the On call page and are kept in OmniKrux only.</span>
        <button type="button" className={`${styles.btn} ${styles.push}`} onClick={onBack}>Back to On call</button>
      </div>
      <Elsewhere item={item} people={people} pto={pto} loading={loading} />
      <div className={css.pbody}>
        <div className={css.col}>
          <Requests people={people} pto={pto} today={today} item={item} onRota={onBack} onChanged={() => onChanged("pto")} />
          <section className={css.panel} aria-labelledby="pp-people">
            <div className={css.sec} style={{ paddingBottom: 6 }}>
              <div className={css.head}>
                <div style={{ display: "grid", gap: 2 }}><h3 id="pp-people">On-call people</h3><span className={styles.hint}>Picked from this list when you add a shift.{needs && ` To change it: ${needs}`}</span></div>
                <button type="button" ref={addBtn} className={styles.btn} disabled={!!needs} title={needs ?? undefined} onClick={() => editP(null)}>Add person</button>
              </div>
            </div>
            <div style={{ overflowX: "auto" }}>
              <table className={css.table}>
                <thead><tr><th>Name</th><th>Role</th><th>Email</th><th>Phone</th><th>Pager</th><th>Shifts</th><th aria-label="Actions" /></tr></thead>
                <tbody>
                  {people.map(p => {
                    const n = comingUp(p.id);
                    return (
                      <tr key={p.id} aria-current={form?.id === p.id}>
                        <td><span className={css.nameCell}><Avatar id={p.id} name={p.name} size={28} /><b>{p.name}</b>{p.is_me && <span className="okx-badge okx-badge--success">Me</span>}{isAdmin && !p.account_id && <span className="okx-badge okx-badge--plain" title="Nobody signs in as this person, so nobody can ask for their days off">No account</span>}</span></td>
                        <td>{p.role ? <span className="okx-badge okx-badge--plain">{p.role}</span> : <span className={css.faint}>None</span>}</td>
                        {!p.email && !p.phone && !p.pager ? <td colSpan={3}><span className={css.faint}>No contact details</span></td> : (["email", "phone", "pager"] as const).map(k => (
                          <td key={k}>{p[k] ? <span className={css.cell2}><span>{p[k]}</span><Copy text={p[k]} label={`Copy ${k} of ${p.name}`} /></span> : <span className={css.faint}>Not set</span>}</td>
                        ))}
                        <td className={n ? undefined : css.faint}>{n ? `${n} coming up` : "None coming up"}</td>
                        <td><span className={css.acts}>
                          {isAdmin && <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Time off for ${p.name}`} title={`Time off for ${p.name}`} onClick={() => openTimeOff(p)}>{SUN}</button>}
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Edit ${p.name}`} disabled={!!needs} title={needs ?? `Edit ${p.name}`} onClick={() => editP(p)}>{PEN}</button>
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Remove ${p.name}`} disabled={!!needs} title={needs ?? `Remove ${p.name}`} onClick={() => { setForm(null); setPError(null); setRError(null); setTimeOffFor(null); setRemoving(p); }}>{BIN}</button>
                        </span></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {people.length === 0 && <p className={styles.emptyRow} aria-busy={loading || undefined}>{loading ? "Loading people..." : "Nobody on the list yet. Add the people who go on call, starting with yourself."}</p>}
            </div>
            {removing && (() => {
              const n = comingUp(removing.id), off = pto.filter(p => p.person_id === removing.id).length;
              return n > 0 ? (
                <div className={styles.alert} data-tone="warn" role="alert" style={{ margin: "0 16px 16px" }}>
                  <div>{removing.name.split(/\s+/)[0]} has {n} coming up {n === 1 ? "shift" : "shifts"}. Removing this person leaves {n === 1 ? "it" : "them"} without a person, so remove or reassign {n === 1 ? "it" : "them"} first.</div>
                  <button type="button" className={styles.btn} autoFocus onClick={() => setRemoving(null)}>Close</button>
                </div>
              ) : (
                <div className={styles.dialog} role="alertdialog" aria-label="Remove person" style={{ margin: "0 16px 16px" }}>
                  <span>Remove {removing.name} from the people list?{off > 0 && ` ${removing.account_id ? "This works only once their account is gone from OmniKrux. It" : "This"} also deletes ${off === 1 ? "one entry" : `${off} entries`} of their days off for good, past ones too.`}</span>
                  {rError && <p className={styles.err} role="alert">{rError}</p>}
                  <div className={styles.row}>
                    <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => void dropP(removing)}>Yes, remove person</button>
                    <button type="button" className={styles.btn} autoFocus onClick={() => setRemoving(null)}>Keep person</button>
                  </div>
                </div>
              );
            })()}
          </section>

          {form && !needs && (
            <Panel label={form.id ? "Edit person" : "Add person"} title={form.id ? "Edit person" : "Add person"} onClose={() => setForm(null)} onSubmit={() => void saveP()} onEdit={() => setPError(null)} busy={busyP} error={pError ? { text: pError } : null}
              footer={<>
                {editing && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} data-keep onClick={() => { setRError(null); setForm(null); setRemoving(editing); }}>Remove person</button>}
                <button type="button" className={`${styles.btn} ${styles.push}`} data-keep onClick={() => setForm(null)}>Cancel</button>
                <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busyP || pGone}>{form.id ? "Save changes" : "Add person"}</button>
              </>}>
              <ChangedNotice error={pRefused} busy={busyP} reread={reread} ready={!!editing}
                onLoad={() => { if (editing) editP(editing); }}
                onKeep={() => { if (editing) void saveP(editing.version); }} />
              <GoneNotice on={pGone || isGone(pRefused)} onClose={() => setForm(null)} />
              <div className={css.grid2}>
                <div className={styles.field}><label htmlFor="pp-name">Name</label><input id="pp-name" placeholder="Full name" maxLength={80} value={form.body.name} onChange={e => setP({ name: e.target.value })} /></div>
                <div className={styles.field}><label htmlFor="pp-email">Email</label><input id="pp-email" type="email" placeholder="name@company.example" maxLength={200} value={form.body.email} onChange={e => setP({ email: e.target.value })} /></div>
                <div className={styles.field}><label htmlFor="pp-phone">Phone</label><input id="pp-phone" type="tel" placeholder="+40 7xx xxx xxx" maxLength={40} value={form.body.phone} onChange={e => setP({ phone: e.target.value })} /></div>
                <div className={styles.field}><label htmlFor="pp-pager">Pager id</label><input id="pp-pager" placeholder="Pager or on-call app id" maxLength={80} value={form.body.pager} onChange={e => setP({ pager: e.target.value })} /></div>
              </div>
              <div className={styles.field}>
                <label htmlFor="pp-role">Role</label>
                <input id="pp-role" placeholder="Free text, for example SRE" maxLength={40} value={form.body.role} onChange={e => setP({ role: e.target.value })} />
                <div className={css.chips}>{ROLE_CHIPS.map(r => <button key={r} type="button" onClick={() => setP({ role: r })}>{r}</button>)}</div>
              </div>
            </Panel>
          )}

          {timeOffFor && isAdmin && <TimeOffPanel key={timeOffFor} person={people.find(p => p.id === timeOffFor)} people={people} rows={pto.filter(p => p.person_id === timeOffFor).length} onClose={() => setTimeOffFor(null)} onSaved={() => onChanged("people")} />}

          <section className={css.panel} aria-labelledby="pp-off">
            <div className={css.sec} style={{ paddingBottom: 6 }}>
              <div className={css.head}>
                <div style={{ display: "grid", gap: 2 }}><h3 id="pp-off">My days off in {year}</h3><span className={styles.hint}>{me?.approver ?? "A Calendar admin"} approves them. New dates or another type are asked again.{!me?.approver && " If nobody else can approve, they are saved at once."}</span></div>
                <button type="button" className={styles.btn} onClick={() => { resetO(); setSent(null); setOffOpen(true); }}>Add days off</button>
              </div>
              {sent && <p className={styles.note} role="status">{sent}</p>}
            </div>
            <div style={{ overflowX: "auto" }}>
              <table className={css.table}>
                <thead><tr><th>Type</th><th>From</th><th>To</th><th>Days</th><th>Note</th><th>Status</th><th aria-label="Actions" /></tr></thead>
                <tbody>
                  {yearRows.map(p => {
                    const st = ptoStatus(p, today);
                    return (
                      <tr key={p.id} data-off={p.id} aria-current={ptoId === p.id || item === p.id}>
                        <td><span className={`okx-badge okx-badge--plain ${ptoTone(p.kind)}`}><i className={css.kindDot} />{PTO_NAMES[p.kind]}</span></td>
                        <td>{dayText(p.start_date)}</td>
                        <td>{dayText(p.end_date)}</td>
                        <td style={{ fontVariantNumeric: "tabular-nums" }}>{workdaysByYear(p.start_date, p.end_date)[String(year)] ?? 0}</td>
                        <td>{p.note}</td>
                        <td><span className={`okx-badge ${STATUS_TONE[st]}`}>{st}</span>{p.decided_by && <small className={css.said}>{p.state === "rejected" ? `${p.decided_by}: ${p.reason}` : `by ${p.decided_by}`}</small>}</td>
                        <td><span className={css.acts}>
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Edit ${PTO_NAMES[p.kind]} from ${dayText(p.start_date)}`} onClick={() => editO(p)}>{PEN}</button>
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Remove ${PTO_NAMES[p.kind]} from ${dayText(p.start_date)}`} onClick={() => { setDropError(null); setDropping(p); }}>{BIN}</button>
                        </span></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {yearRows.length === 0 && <p className={styles.emptyRow} aria-busy={loading || undefined}>{loading ? "Loading days off..." : `No days off in ${year}.`}</p>}
            </div>
            {dropping && (
              <div className={styles.dialog} role="alertdialog" aria-label="Remove days off" style={{ margin: "0 16px 16px" }}>
                <span>Remove the {PTO_NAMES[dropping.kind].toLowerCase()} from {dayText(dropping.start_date)} to {dayText(dropping.end_date)}?</span>
                {dropError && <p className={styles.err} role="alert">{dropError}</p>}
                <div className={styles.row}>
                  <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => void dropO(dropping)}>Yes, remove days off</button>
                  <button type="button" className={styles.btn} autoFocus onClick={() => setDropping(null)}>Keep days off</button>
                </div>
              </div>
            )}
          </section>

          {awaySoon.length > 0 && (
            <section className={css.panel} aria-labelledby="pp-away">
              <div className={css.sec} style={{ paddingBottom: 6 }}><h3 id="pp-away">Who else is away</h3></div>
              <ul className={css.away}>
                {awaySoon.map(p => {
                  const name = people.find(x => x.id === p.person_id)?.name ?? "Someone";
                  return <li key={p.id}><Avatar id={p.person_id} name={name} size={24} /><b>{name}</b><span>{spanText(p)}</span>{isFull(p) && <span className={css.small}><span className={ptoTone(p.kind)}><i className={css.kindDot} />{PTO_NAMES[p.kind]}</span></span>}</li>;
                })}
              </ul>
            </section>
          )}

          {next && (
            <section className={`${css.panel} ${css.sec}`} aria-labelledby="pp-shows">
              <h3 id="pp-shows" style={{ fontSize: 14 }}>How it shows in Calendar</h3>
              <span className={styles.hint}>Week of {dayText(weekStart(next.start_date))}, all-day row</span>
              <div className={css.strip}>
                <span className={`${css.sPto} ${ptoTone(next.kind)}`}>PTO, {PTO_NAMES[next.kind]}</span>
                {nextClashes.slice(0, 2).map(c => <span key={`${c.shift.id}-${c.start.getTime()}`} className={css.sOn}>On call, {c.shift.name}, {ROLE_NAMES[c.shift.role]}</span>)}
              </div>
            </section>
          )}
        </div>

        <div className={css.col}>
          <section className={`${css.panel} ${css.sec}`} aria-labelledby="pp-balance">
            <div className={css.head}>
              <h3 id="pp-balance">PTO balance{me && isAdmin && <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Change my days per year" title="Change my days per year" onClick={() => openTimeOff(me)}>{PEN}</button>}</h3>
              <div className={styles.seg} role="group" aria-label="Year">
                {[thisYear - 1, thisYear, thisYear + 1].map(y => <button key={y} type="button" aria-pressed={year === y} onClick={() => { setYear(y); setMonth(y === thisYear ? today.slice(0, 7) : `${y}-01`); }}>{y}</button>)}
              </div>
            </div>
            <div className={ptoTone("vacation")}>{allowance("vacation", "vacation days", "Vacation")}</div>
            <div className={`${css.sec3} ${ptoTone("national")}`}>{allowance("national", "national days", "National days")}</div>
            <p className={css.small} style={{ margin: 0 }}>
              <span className={ptoTone("sick")}><i className={css.kindDot} />Sick</span> {taken("sick")} taken. <span className={ptoTone("other")}><i className={css.kindDot} />Other</span> {taken("other")} taken.
            </p>
            <p className={styles.hint} style={{ margin: 0 }}>Weekends are not counted. A Calendar admin sets the days per year. Sick and Other have no allowance. Only you, your approver and Calendar admins see your balance, types and notes.</p>
          </section>

          {offOpen && (
            <Panel label={ptoId ? "Edit days off" : "Add days off"} title={ptoId ? "Edit days off" : "Add days off"} onClose={resetO} onSubmit={() => void saveO()} onEdit={() => setOError(null)} busy={busyO} error={oError ? { text: oError } : null}
              footer={<>
                <button type="button" className={`${styles.btn} ${styles.push}`} data-keep onClick={resetO}>Cancel</button>
                <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busyO || oGone}>{ptoId ? "Save days off" : "Add days off"}</button>
              </>}>
            <ChangedNotice error={oRefused} busy={busyO} reread={reread} ready={!!livePto}
              onLoad={() => { if (livePto) editO(livePto); }}
              onKeep={() => { if (livePto) void saveO(livePto.version); }} />
            <GoneNotice on={oGone || isGone(oRefused)} onClose={resetO} />
            <div className={styles.field} role="group" aria-labelledby="pp-kind">
              <span id="pp-kind">Type</span>
              <div className={styles.segWrap}>{(Object.keys(PTO_NAMES) as PtoKind[]).map(k => <button key={k} type="button" className={ptoTone(k)} aria-pressed={kind === k} onClick={() => setKind(k)}><i className={css.kindDot} />{PTO_NAMES[k]}</button>)}</div>
            </div>
            <div className={css.grid2}>
              <div className={styles.field}><label htmlFor="pp-from">From</label><DateField id="pp-from" mode="date" zone={zone} value={from} onChange={v => { setFrom(v); if (!to || to < v) setTo(v); if (v) { setMonth(v.slice(0, 7)); setYear(Number(v.slice(0, 4))); } setOError(null); }} /></div>
              <div className={styles.field}><label htmlFor="pp-to">To</label><DateField id="pp-to" mode="date" zone={zone} value={to} onChange={v => { setTo(v); setOError(null); }} /></div>
            </div>
            <div className={ptoTone(kind)}>
              <RangeMonth month={month} from={range ? from : ""} to={range ? to : ""} today={today} onMonth={setMonth} onPick={pickDay} />
            </div>
            <span className={styles.hint}>{pickEnd ? "Pick the last day." : "Striped days are weekends and are not counted."}</span>
            {overlap && (
              <div className={styles.alert} data-tone="bad" role="status">
                <div><b>These days overlap days off you already have.</b>{PTO_NAMES[overlap.kind]} from {dayText(overlap.start_date)} to {dayText(overlap.end_date)}. Pick other days or edit that one.</div>
              </div>
            )}
            {candidate && !overlap && (
              <div className={styles.alert} data-tone="ok" role="status">
                <div>
                  <b>{workdays(from, to)} working {workdays(from, to) === 1 ? "day" : "days"}.</b>
                  {kind === "sick" || kind === "other" ? `${PTO_NAMES[kind]} days have no allowance.` : allowanceOf(kind) === null ? "No days per year are set for you yet, so what is left is not shown." : after.map(a => (a.n < 0 ? `That is ${daysText(-a.n)} more than you have left in ${a.y}. You can still ask.` : `After this you have ${daysText(a.n)} left in ${a.y}.`)).join(" ")}
                </div>
              </div>
            )}
            {clash && (
              <div className={styles.alert} data-tone="warn" role="status">
                <div><b>You are on call.</b>{ROLE_NAMES[clash.shift.role]} {when(clash.start, zone)} to {when(clash.end, zone)} overlaps. Override the shift or move it after you add the days.</div>
              </div>
            )}
            <div className={styles.field}><label htmlFor="pp-note">Note</label><input id="pp-note" placeholder="Optional" maxLength={300} value={note} onChange={e => setNote(e.target.value)} /></div>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}

/** One month to pick a range of days on: click the first day, then the last. */
function RangeMonth({ month, from, to, today, onMonth, onPick }: { month: string; from: string; to: string; today: string; onMonth(m: string): void; onPick(day: string): void }) {
  const step = (n: number) => { const d = new Date(Date.UTC(+month.slice(0, 4), +month.slice(5) - 1 + n, 1)); onMonth(d.toISOString().slice(0, 7)); };
  const name = new Date(`${month}-01T00:00:00Z`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
  return (
    <div className={styles.field} role="group" aria-label={`Pick days off, ${name}`}>
      <div className={styles.row}>
        <b style={{ flex: 1 }}>{name}</b>
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Previous month" onClick={() => step(-1)}>‹</button>
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Next month" onClick={() => step(1)}>›</button>
      </div>
      <div className={css.month}>
        {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map(d => <span key={d}>{d}</span>)}
        {monthGrid(month).map(d => (
          <button key={d} type="button" data-out={d.slice(0, 7) !== month} data-wknd={weekdayIndex(d) >= 5} data-in={!!from && d >= from && d <= to} data-end={d === from || d === to}
            data-first={d === from} data-last={d === to} data-rowstart={weekdayIndex(d) === 0} data-rowend={weekdayIndex(d) === 6}
            aria-pressed={!!from && d >= from && d <= to} aria-label={`${dayText(d)}${d === today ? ", today" : ""}`} onClick={() => onPick(d)}>{Number(d.slice(8))}</button>
        ))}
      </div>
    </div>
  );
}

