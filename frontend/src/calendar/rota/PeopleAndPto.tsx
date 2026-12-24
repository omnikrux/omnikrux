import { useRef, useState } from "react";
import { failure } from "../../api/http";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { useNeeds } from "../../api/useNeeds";
import { useReread } from "../api/reread";
import { addPerson, addPto, putOncallSettings, removePerson, removePto, updatePerson, updatePto } from "../api/client";
import type { OncallSettings, PersonIn, PersonOut, PtoKind, PtoOut, ShiftOut } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import { monthGrid, weekStart } from "../time";
import { weekdayIndex } from "../views/items";
import Panel from "../Panel";
import { Avatar, Copy, PTO_NAMES, ROLE_NAMES, dayText, intent, ptoTone, useLoading, when } from "./bits";
import Stepper from "./Stepper";
import { balance, ptoClashes, ptoStatus, workdays, workdaysByYear } from "./oncall";
import css from "./OnCall.module.css";

interface Props {
  people: PersonOut[];
  /** Every PTO row; only Me's are shown and counted. */
  pto: PtoOut[];
  settings: OncallSettings | undefined;
  rota: ShiftOut[];
  today: string;
  now: Date;
  zone: string;
  onBack(): void;
  onChanged(what: "people" | "pto" | "oncall-settings"): void; // only that list is refetched (R20)
}

const EMPTY: PersonIn = { name: "", email: "", phone: "", pager: "", role: "", is_me: false };
const ROLE_CHIPS = ["SRE", "DBA", "Platform", "Network", "Security"];
const STATUS_TONE = { Taken: "okx-badge--plain", Planned: "okx-badge--info", Now: "okx-badge--warning" } as const;
const PEN = <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M11 2.5l2.5 2.5L6 12.5 3 13l.5-3z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></svg>;
const BIN = <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></svg>;

export default function PeopleAndPto({ people, pto, settings, rota, today, now, zone, onBack, onChanged }: Props) {
  const reread = useReread();
  const needs = useNeeds("calendar", "operator", "Calendar");
  const me = people.find(p => p.is_me) ?? null;
  const mine = me ? pto.filter(p => p.person_id === me.id).sort((a, b) => a.start_date.localeCompare(b.start_date)) : [];
  const thisYear = Number(today.slice(0, 4));
  const [year, setYear] = useState(thisYear);
  const allowed = settings?.pto_days ?? null;
  const nationalAllowed = settings?.national_days ?? null;
  const allowanceOf = (k: PtoKind) => (k === "national" ? nationalAllowed : allowed);
  const comingUp = (id: string) => rota.filter(s => s.person_id === id && new Date(s.ends_at) > now).length;

  // People form
  const loading = useLoading("people", "pto");
  const [form, setForm] = useState<{ id: string | null; body: PersonIn; version?: string } | null>(() => {
    if (!intent.addPerson) return null; // sent here by "Add a person" in a popover
    intent.addPerson = false;
    return { id: null, body: { ...EMPTY, is_me: !people.some(p => p.is_me) } };
  });
  const [rError, setRError] = useState<string | null>(null);
  const addBtn = useRef<HTMLButtonElement>(null);
  const [removing, setRemoving] = useState<PersonOut | null>(null);
  const [pError, setPError] = useState<string | null>(null);
  const [pRefused, setPRefused] = useState<unknown>(null); // a 409 or 404 on save: shown as a notice, the typed text stays
  const editP = (p: PersonOut | null) => { setForm({ id: p?.id ?? null, version: p?.version, body: p ? { name: p.name, email: p.email, phone: p.phone, pager: p.pager, role: p.role, is_me: p.is_me } : { ...EMPTY, is_me: !me } }); setPError(null); setPRefused(null); setRemoving(null); setRError(null); };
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
  const resetO = () => { setOffOpen(false); setKind("vacation"); setFrom(""); setTo(""); setNote(""); setPtoId(null); setPtoVersion(undefined); setPickEnd(false); setOError(null); setORefused(null); };
  const editO = (p: PtoOut) => { setOffOpen(true); setKind(p.kind); setFrom(p.start_date); setTo(p.end_date); setNote(p.note); setPtoId(p.id); setPtoVersion(p.version); setMonth(p.start_date.slice(0, 7)); setOError(null); setORefused(null); };
  const pickDay = (d: string) => {
    setOError(null);
    setYear(Number(d.slice(0, 4)));
    if (!pickEnd || !from || d < from) { setFrom(d); setTo(d); setPickEnd(true); } else { setTo(d); setPickEnd(false); }
  };
  const range = /^\d{4}-\d\d-\d\d$/.test(from) && /^\d{4}-\d\d-\d\d$/.test(to) && from <= to;
  const others = mine.filter(p => p.id !== ptoId);
  const candidate: PtoOut | null = range && me ? { id: ptoId ?? "new", person_id: me.id, kind, start_date: from, end_date: to, note } : null;
  const byYear = range ? workdaysByYear(from, to) : {};
  const overlap = candidate ? others.find(o => o.start_date <= to && o.end_date >= from) : undefined; // the server refuses it too; say so before showing days
  const clash = candidate && !overlap ? ptoClashes(rota, [candidate], me!.id, zone).filter(c => c.end > now)[0] : undefined;
  const [busyO, setBusyO] = useState(false);
  const sendingO = useRef(false);
  const sendO = async (body: { kind: PtoKind; start_date: string; end_date: string; note: string }, version?: string) => {
    if (sendingO.current) return;
    sendingO.current = true; setBusyO(true); setORefused(null);
    try { await (ptoId ? updatePto(ptoId, { ...body, version }) : addPto(body)); resetO(); onChanged("pto"); } catch (err) {
      if (isChanged(err) || isGone(err)) { setORefused(err); if (isGone(err)) onChanged("pto"); } else setOError(failure(err));
    } finally { sendingO.current = false; setBusyO(false); }
  };
  const saveO = async (version = ptoVersion) => {
    if (!me) return setOError("Mark yourself as Me in the people list first.");
    if (!range) return setOError("Pick the first and the last day off.");
    await sendO({ kind, start_date: from, end_date: to, note: note.trim() }, version);
  };
  const livePto = ptoId ? pto.find(x => x.id === ptoId) : undefined;
  const oGone = !!ptoId && !livePto;
  const dropO = async (p: PtoOut) => { setDropError(null); try { await removePto(p.id); setDropping(null); if (ptoId === p.id) resetO(); onChanged("pto"); } catch (err) { setDropError(failure(err)); } };

  // Balance
  const b = balance(mine, year, allowed ?? 0, today);
  const nb = balance(mine, year, nationalAllowed ?? 0, today, "national");
  const [stepping, setStepping] = useState<"pto_days" | "national_days" | null>(null);
  const back = useRef<string | null>(null); // the pen to give focus back to when its stepper closes
  const saveAllowance = async (field: "pto_days" | "national_days", v: number) => {
    if (!settings) return;
    await putOncallSettings({ [field]: v }); // only the changed field, so a stale copy of the others cannot put old values back
    onChanged("oncall-settings");
  };
  const allowanceBox = (field: "pto_days" | "national_days", label: string, value: number | null) => stepping === field
    ? <div style={{ gridColumn: "1 / -1" }}><small>{label}</small><Stepper label={label} value={value} onSave={v => saveAllowance(field, v)} onClose={() => { back.current = field; setStepping(null); }} /></div>
    : <div><small>{label}</small><b>{value ?? "Not set"}<button type="button" ref={el => { if (el && back.current === field) { back.current = null; el.focus(); } }} className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Change ${label.toLowerCase()}`} disabled={!!needs} title={needs ?? `Change ${label.toLowerCase()}`} onClick={() => setStepping(field)}>{PEN}</button></b></div>;
  const taken = (k: PtoKind) => { const n = balance(mine, year, 0, today, k).taken; return `${n} ${n === 1 ? "day" : "days"}`; };
  const yearRows = mine.filter(p => p.start_date <= `${year}-12-31` && p.end_date >= `${year}-01-01`);
  const next = yearRows.find(p => p.end_date >= today); // none when the shown year has no coming days off (R18)
  const nextClashes = next && me ? ptoClashes(rota, [next], me.id, zone) : [];

  return (
    <div className={css.page}>
      <div className={styles.toolbar}>
        <h2>People and PTO</h2>
        <span className={styles.hint}>Both belong to the On call page and are kept in OmniKrux only.</span>
        <button type="button" className={`${styles.btn} ${styles.push}`} onClick={onBack}>Back to On call</button>
      </div>
      <div className={css.pbody}>
        <div className={css.col}>
          <section className={css.panel} aria-labelledby="pp-people">
            <div className={css.sec} style={{ paddingBottom: 6 }}>
              <div className={css.head}>
                <div style={{ display: "grid", gap: 2 }}><h3 id="pp-people">On-call people</h3><span className={styles.hint}>Picked from this list when you add a shift. One person is marked Me.</span></div>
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
                        <td><span className={css.nameCell}><Avatar id={p.id} name={p.name} size={28} /><b>{p.name}</b>{p.is_me && <span className="okx-badge okx-badge--success">Me</span>}</span></td>
                        <td>{p.role ? <span className="okx-badge okx-badge--plain">{p.role}</span> : <span className={css.faint}>None</span>}</td>
                        {!p.email && !p.phone && !p.pager ? <td colSpan={3}><span className={css.faint}>No contact details</span></td> : (["email", "phone", "pager"] as const).map(k => (
                          <td key={k}>{p[k] ? <span className={css.cell2}><span>{p[k]}</span><Copy text={p[k]} label={`Copy ${k} of ${p.name}`} /></span> : <span className={css.faint}>Not set</span>}</td>
                        ))}
                        <td className={n ? undefined : css.faint}>{n ? `${n} coming up` : "None coming up"}</td>
                        <td><span className={css.acts}>
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Edit ${p.name}`} disabled={!!needs} title={needs ?? `Edit ${p.name}`} onClick={() => editP(p)}>{PEN}</button>
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Remove ${p.name}`} disabled={!!needs} title={needs ?? `Remove ${p.name}`} onClick={() => { setForm(null); setPError(null); setRError(null); setRemoving(p); }}>{BIN}</button>
                        </span></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {people.length === 0 && <p className={styles.emptyRow} aria-busy={loading || undefined}>{loading ? "Loading people..." : "Nobody on the list yet. Add the people who go on call, starting with yourself."}</p>}
            </div>
            {removing && (() => {
              const n = comingUp(removing.id);
              return n > 0 ? (
                <div className={styles.alert} data-tone="warn" role="alert" style={{ margin: "0 16px 16px" }}>
                  <div>{removing.name.split(/\s+/)[0]} has {n} coming up {n === 1 ? "shift" : "shifts"}. Removing this person leaves {n === 1 ? "it" : "them"} without a person, so remove or reassign {n === 1 ? "it" : "them"} first.</div>
                  <button type="button" className={styles.btn} autoFocus onClick={() => setRemoving(null)}>Close</button>
                </div>
              ) : (
                <div className={styles.dialog} role="alertdialog" aria-label="Remove person" style={{ margin: "0 16px 16px" }}>
                  <span>Remove {removing.name} from the people list?</span>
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
              <label className={css.switch}><input type="checkbox" role="switch" checked={form.body.is_me} disabled={!!me && me.id === form.id} onChange={e => setP({ is_me: e.target.checked })} />This is me</label>
              {me && me.id !== form.id && <span className={styles.hint}>{me.name} is Me today. Turning this on moves Me and your days off to this person.</span>}
              {me && me.id === form.id && <span className={styles.hint}>To change who is Me, turn it on for another person.</span>}
              {!me && <span className={styles.hint}>Nobody is Me yet. Your days off and the PTO lane follow the person marked Me.</span>}
            </Panel>
          )}

          <section className={css.panel} aria-labelledby="pp-off">
            <div className={css.sec} style={{ paddingBottom: 6 }}>
              <div className={css.head}>
                <div style={{ display: "grid", gap: 2 }}><h3 id="pp-off">Days off in {year}</h3><span className={styles.hint}>Only yours for now. The list is ready to show a team later.</span></div>
                <button type="button" className={styles.btn} disabled={!!needs} title={needs ?? undefined} onClick={() => { resetO(); setOffOpen(true); }}>Add days off</button>
              </div>
            </div>
            <div style={{ overflowX: "auto" }}>
              <table className={css.table}>
                <thead><tr><th>Type</th><th>From</th><th>To</th><th>Days</th><th>Note</th><th>Status</th><th aria-label="Actions" /></tr></thead>
                <tbody>
                  {yearRows.map(p => {
                    const st = ptoStatus(p, today);
                    return (
                      <tr key={p.id} aria-current={ptoId === p.id}>
                        <td><span className={`okx-badge okx-badge--plain ${ptoTone(p.kind)}`}><i className={css.kindDot} />{PTO_NAMES[p.kind]}</span></td>
                        <td>{dayText(p.start_date)}</td>
                        <td>{dayText(p.end_date)}</td>
                        <td style={{ fontVariantNumeric: "tabular-nums" }}>{workdaysByYear(p.start_date, p.end_date)[String(year)] ?? 0}</td>
                        <td>{p.note}</td>
                        <td><span className={`okx-badge ${STATUS_TONE[st]}`}>{st}</span></td>
                        <td><span className={css.acts}>
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Edit ${PTO_NAMES[p.kind]} from ${dayText(p.start_date)}`} disabled={!!needs} title={needs ?? undefined} onClick={() => editO(p)}>{PEN}</button>
                          <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Remove ${PTO_NAMES[p.kind]} from ${dayText(p.start_date)}`} disabled={!!needs} title={needs ?? undefined} onClick={() => { setDropError(null); setDropping(p); }}>{BIN}</button>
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
              <h3 id="pp-balance">PTO balance</h3>
              <div className={styles.seg} role="group" aria-label="Year">
                {[thisYear - 1, thisYear, thisYear + 1].map(y => <button key={y} type="button" aria-pressed={year === y} onClick={() => { setYear(y); setMonth(y === thisYear ? today.slice(0, 7) : `${y}-01`); }}>{y}</button>)}
              </div>
            </div>
            <div className={ptoTone("vacation")}>
              {allowed === null ? <><p className={css.muted}>Not set yet. Enter your days per year.</p><div className={css.boxes}>{allowanceBox("pto_days", "Days per year", allowed)}</div></> : <>
              <div className={css.big}><b>{b.left}</b><span className={css.muted}>vacation days left in {year}</span></div>
              <div className={css.meter} role="img" aria-label={`Vacation: ${b.taken} taken and ${b.planned} planned of ${b.allowed} days`} style={{ margin: "10px 0" }}>
                <i style={{ width: `${Math.min(100, b.allowed ? (b.taken / b.allowed) * 100 : 0)}%` }} />
                <i style={{ width: `${Math.min(100, b.allowed ? (b.planned / b.allowed) * 100 : 0)}%` }} />
              </div>
              <div className={css.boxes}>
                {allowanceBox("pto_days", "Days per year", allowed)}
                <div><small>Used</small><b>{b.used}</b><small>{b.taken} taken, {b.planned} planned</small></div>
                <div><small>Left</small><b>{b.left}</b><small>after planned days</small></div>
              </div></>}
            </div>
            <div className={`${css.sec3} ${ptoTone("national")}`}>
              {nationalAllowed === null ? <><p className={css.muted}>Not set yet. Enter your national days per year.</p><div className={css.boxes}>{allowanceBox("national_days", "National days", nationalAllowed)}</div></> : <>
              <div className={css.big}><b>{nb.left}</b><span className={css.muted}>national days left in {year}</span></div>
              <div className={css.meter} role="img" aria-label={`National days: ${nb.taken} taken and ${nb.planned} planned of ${nb.allowed} days`}>
                <i style={{ width: `${Math.min(100, nb.allowed ? (nb.taken / nb.allowed) * 100 : 0)}%` }} />
                <i style={{ width: `${Math.min(100, nb.allowed ? (nb.planned / nb.allowed) * 100 : 0)}%` }} />
              </div>
              <div className={css.boxes}>
                {allowanceBox("national_days", "National days", nationalAllowed)}
                <div><small>Used</small><b>{nb.used}</b><small>{nb.taken} taken, {nb.planned} planned</small></div>
                <div><small>Left</small><b>{nb.left}</b><small>after planned days</small></div>
              </div></>}
            </div>
            <p className={css.small} style={{ margin: 0 }}>
              <span className={ptoTone("sick")}><i className={css.kindDot} />Sick</span> {taken("sick")} taken. <span className={ptoTone("other")}><i className={css.kindDot} />Other</span> {taken("other")} taken.
            </p>
            <p className={styles.hint} style={{ margin: 0 }}>Weekends are not counted. Days per year and National days are the same every year. Vacation and National days are counted apart, and Sick and Other have no allowance. Days off live in OmniKrux only and show in every Calendar view as all-day blocks.</p>
          </section>


          {offOpen && !needs && (
            <Panel label={ptoId ? "Edit days off" : "Add days off"} title={ptoId ? "Edit days off" : "Add days off"} onClose={resetO} onSubmit={() => void saveO()} onEdit={() => setOError(null)} busy={busyO} error={oError ? { text: oError } : null}
              footer={<>
                <button type="button" className={`${styles.btn} ${styles.push}`} data-keep onClick={resetO}>Cancel</button>
                <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={!me || busyO || oGone}>{ptoId ? "Save days off" : "Add days off"}</button>
              </>}>
            <ChangedNotice error={oRefused} busy={busyO} reread={reread} ready={!!livePto}
              onLoad={() => { if (livePto) editO(livePto); }}
              onKeep={() => { if (livePto) void saveO(livePto.version); }} />
            <GoneNotice on={oGone || isGone(oRefused)} onClose={resetO} />
            {!me && <p className={styles.note} role="note">Mark yourself as Me in the people list to add days off.</p>}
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
                  {kind === "sick" || kind === "other" ? `${PTO_NAMES[kind]} days have no allowance.` : allowanceOf(kind) === null ? "Set your days per year to see how many are left." : `After this you have ${Object.keys(byYear).map(y => `${balance([...others, candidate], Number(y), allowanceOf(kind) ?? 0, today, kind).left} ${kind === "national" ? "national days" : "days"} left in ${y}`).join(" and ") || `${balance(others, Number(from.slice(0, 4)), allowanceOf(kind) ?? 0, today, kind).left} ${kind === "national" ? "national days" : "days"} left in ${from.slice(0, 4)}`}.`}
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

