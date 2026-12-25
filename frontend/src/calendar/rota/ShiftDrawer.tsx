import { useRef, useState } from "react";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { useReread } from "../api/reread";
import { failure } from "../../api/http";
import { addShifts, updateShift } from "../api/client";
import { KIND_NAMES, isFreezeWin } from "../api/kinds";
import type { AwayOut, PersonOut, PtoOut, Role, ShiftOut, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import Panel from "../Panel";
import { DateField } from "../picker/DateField";
import { addDays, dayOf } from "../time";
import { weekdayIndex } from "../views/items";
import { Avatar, ROLE_NAMES, dayText, instant, lengthText, personLine, stamp, valid, when, wkTime } from "./bits";
import { gaps, isAway } from "./oncall";
import css from "./OnCall.module.css";

type Length = "day" | "weekend" | "week" | "custom";
const LENGTHS: [Length, string][] = [["day", "One day"], ["weekend", "Weekend"], ["week", "Week"], ["custom", "Custom"]];

/** The start and end a length gives from a start: handover to handover; Weekend runs from the Friday handover to the Monday one. */
export function preset(len: Length, from: string, handover: string): [string, string] {
  if (!valid(from)) return [from, ""];
  let day = from.slice(0, 10);
  if (len === "weekend") { day = addDays(day, (4 - weekdayIndex(day) + 7) % 7); return [`${day}T${handover}`, `${addDays(day, 3)}T${handover}`]; }
  return [from, `${addDays(day, len === "day" ? 1 : 7)}${from.slice(10)}`];
}

/** The next handover at or after now, as a local "YYYY-MM-DDTHH:MM". */
export function nextHandover(now: Date, zone: string, handover: string): string {
  const today = dayOf(now, zone);
  return stamp(now, zone) <= `${today}T${handover}` ? `${today}T${handover}` : `${addDays(today, 1)}T${handover}`;
}

interface Props {
  people: PersonOut[];
  rota: ShiftOut[];
  /** Everyone's days off. */
  pto: (AwayOut | PtoOut)[];
  windows: WindowOut[];
  handover: string;
  zone: string;
  now: Date;
  editing: ShiftOut | null;
  prefill?: { from: string; to: string } | null;
  onPeople(): void;
  onClose(): void;
  onSaved(): void;
  onRefresh?(): void;
}

export default function ShiftDrawer({ people, rota, pto, windows, handover, zone, now, editing, prefill, onPeople, onClose, onSaved, onRefresh }: Props) {
  const start = editing ? stamp(editing.starts_at, zone) : prefill?.from ?? nextHandover(now, zone, handover);
  const [picked, setPicked] = useState<string[]>(editing?.person_id ? [editing.person_id] : people.length === 1 ? [people[0].id] : []);
  const [personError, setPersonError] = useState<string | null>(null);
  const tilesRef = useRef<HTMLDivElement>(null);
  const [role, setRole] = useState<Role>(editing?.role ?? "primary");
  const [len, setLen] = useState<Length>(editing || prefill ? "custom" : "week");
  const [from, setFrom] = useState(start);
  const [to, setTo] = useState(editing ? stamp(editing.ends_at, zone) : prefill?.to ?? preset("week", start, handover)[1]);
  const [repeat, setRepeat] = useState<"none" | "daily" | "weekly" | "custom">("none");
  const [cycle, setCycle] = useState(7);
  const [count, setCount] = useState(4);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The stamp of the shift when the form opened: a refresh behind the typed times must not move it.
  const [version, setVersion] = useState(editing?.version);
  const [refused, setRefused] = useState<unknown>(null);
  const live = editing ? rota.find(x => x.id === editing.id) : undefined;
  // The rota list only covers a window of dates, so a shift missing from it is not proof of deletion: only a 404 is.
  const gone = !!editing && isGone(refused);
  const reread = useReread();
  const many = !editing && repeat !== "none";

  const pick = (id: string) => { setPersonError(null); setPicked(p => (many ? (p.includes(id) ? p.filter(x => x !== id) : [...p, id]) : [id])); };
  const pickLen = (l: Length) => { setLen(l); if (l !== "custom") { const [a, b] = preset(l, from, handover); setFrom(a); setTo(b); } };
  const pickRepeat = (r: typeof repeat) => { setRepeat(r); if (r === "none") setPicked(p => p.slice(0, 1)); };

  const ok = valid(from) && valid(to) && instant(to, zone) > instant(from, zone);
  const a = ok ? instant(from, zone) : null, b = ok ? instant(to, zone) : null;
  const named = picked.map(id => people.find(p => p.id === id)).filter((p): p is PersonOut => !!p);
  const others = rota.filter(s => s.id !== editing?.id);

  // What this shift does to the rota: fills a gap, lands on someone, clashes with days off or a freeze.
  const notes: string[] = [];
  let warn = false;
  if (a && b && named.length) {
    if (role === "primary" && others.some(s => (s.role ?? "primary") === "primary") && gaps(others, a, b).length) notes.push("Fills the gap.");
    const under = !editing?.override_of && others.find(s => s.role === role && !s.override_of && s.person_id !== named[0].id && new Date(s.starts_at) < b && a < new Date(s.ends_at));
    if (under) notes.push(`Overlaps the shift of ${under.name}; where shifts overlap, the one added last counts.`);
    // Every shift a repeat makes, each with the person whose turn it is, as local days.
    const step = repeat === "daily" ? 1 : repeat === "weekly" ? 7 : cycle;
    const runs = Array.from({ length: many ? count : 1 }, (_, k) => {
      const end = instant(`${addDays(to.slice(0, 10), k * step)}${to.slice(10)}`, zone);
      return { p: named[k % named.length], fromDay: addDays(dayOf(a, zone), k * step), toDay: dayOf(new Date(end.getTime() - 1), zone) };
    });
    const off = pto.find(x => isAway(x) && runs.some(r => x.person_id === r.p.id && x.start_date <= r.toDay && x.end_date >= r.fromDay));
    if (off) { warn = true; const who = named.find(p => p.id === off.person_id)!; notes.push(`${who.is_me ? "You are" : `${who.name} is`} away from ${dayText(off.start_date)} to ${dayText(off.end_date)}.`); }
    const frozen = windows.find(w => isFreezeWin(w) && runs.some(r => w.start_date <= r.toDay && w.end_date >= r.fromDay));
    if (frozen) { warn = true; notes.push(`During ${KIND_NAMES[frozen.kind].toLowerCase()} ${frozen.title}.`); }
    if (!warn) notes.push("No PTO or freeze conflict.");
  }

  const save = async (v = version) => {
    if (busy) return;
    if (!named.length) { setPersonError(many ? "Pick who is on call, in turn order." : "Pick who is on call."); tilesRef.current?.querySelector<HTMLElement>("button")?.focus(); return; }
    if (!a || !b) return setError("The end must be after the start.");
    const times = { starts_at: a.toISOString(), ends_at: b.toISOString() };
    setBusy(true);
    setRefused(null);
    try {
      if (editing) await updateShift(editing.id, { person_id: named[0].id, role, ...times, version: v }); // a 409 keeps the typed times on screen
      else await addShifts({ person_ids: named.map(p => p.id), role, ...times, repeat: many ? { cycle_days: repeat === "daily" ? 1 : repeat === "weekly" ? 7 : cycle, count } : null });
      onSaved();
    } catch (err) {
      if (isChanged(err) || isGone(err)) { setRefused(err); setError(null); onRefresh?.(); } else setError(failure(err));
    } finally { setBusy(false); }
  };
  const title = editing ? "Edit shift" : "Add shift";

  return (
    <Panel label={title} title={title} onClose={onClose} onSubmit={() => void save()} onEdit={() => { setError(null); setRefused(null); }} busy={busy} error={error ? { text: error } : null}
      footer={<><span className={styles.hint} style={{ marginRight: "auto" }}>Handover time {handover}</span><button type="button" className={styles.btn} data-keep onClick={onClose}>Cancel</button><button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || gone}>{editing ? "Save shift" : "Add shift"}</button></>}>
      <div className={styles.field} role="group" aria-labelledby="shift-person" aria-describedby={personError ? "shift-person-err" : undefined}>
        <span id="shift-person">{many ? "People, in turn order" : "Person"}</span>
        {people.length ? (
          <div className={css.tiles} ref={tilesRef}>
            {people.map(p => (
              <button key={p.id} type="button" data-keep className={css.tile} aria-pressed={picked.includes(p.id)} onClick={() => pick(p.id)}>
                <Avatar id={p.id} name={p.name} size={28} />
                <span><b>{p.name}</b><small>{personLine(p) || "No role set"}</small></span>
                {many ? picked.includes(p.id) && <span className={css.order}>{picked.indexOf(p.id) + 1}</span> : <i className={css.radio} aria-hidden="true" />}
              </button>
            ))}
          </div>
        ) : <p className={styles.note} role="note">Nobody is on the people list yet.</p>}
        {personError && <span id="shift-person-err" className={styles.err} role="alert">{personError}</span>}
        <span className={styles.hint}>Picked from On-call people. <button type="button" className={`${styles.btn} ${styles.btnGhost}`} style={{ height: 24, padding: "0 6px" }} onClick={onPeople}>Add a person</button></span>
      </div>
      {!editing?.override_of && <div className={styles.field} role="group" aria-labelledby="shift-role">
        <span id="shift-role">Role in this shift</span>
        <div className={styles.seg}>
          <button type="button" data-keep aria-pressed={role === "primary"} onClick={() => setRole("primary")}>Primary</button>
          <button type="button" data-keep aria-pressed={role === "secondary"} onClick={() => setRole("secondary")}>Secondary (backup)</button>
        </div>
      </div>}
      <div className={styles.field} role="group" aria-labelledby="shift-length">
        <span id="shift-length">Length, from the start below</span>
        <div className={css.tiles}>
          {LENGTHS.map(([k, label]) => {
            const [pa, pb] = k === "custom" ? ["", ""] : preset(k, from, handover);
            return (
              <button key={k} type="button" data-keep className={css.pre} aria-pressed={len === k} onClick={() => pickLen(k)}>
                <b>{label}</b><small>{k === "custom" ? "Pick both dates" : valid(pa) && valid(pb) ? `${wkTime(instant(pa, zone), zone)} to ${wkTime(instant(pb, zone), zone)}` : ""}</small>
              </button>
            );
          })}
        </div>
      </div>
      <div className={styles.split}>
        <div className={styles.field}>
          <label htmlFor="shift-from">Starts</label>
          <DateField id="shift-from" mode="datetime" zone={zone} value={from} onChange={v => { if (len === "weekend") setLen("custom"); setFrom(v); if (len !== "custom" && len !== "weekend") setTo(preset(len, v, handover)[1]); }} />
        </div>
        <div className={styles.field}>
          <label htmlFor="shift-to">Ends</label>
          <DateField id="shift-to" mode="datetime" zone={zone} value={to} onChange={v => { setTo(v); setLen("custom"); }} partner={from} />
        </div>
      </div>
      {!editing && (
        <div className={styles.field}>
          <label htmlFor="shift-repeat">Repeat</label>
          <div className={styles.row}>
            <select id="shift-repeat" value={repeat} onChange={e => pickRepeat(e.target.value as typeof repeat)}>
              <option value="none">Does not repeat</option><option value="daily">Every day</option><option value="weekly">Every week</option><option value="custom">Every N days</option>
            </select>
            {repeat === "custom" && <input type="number" aria-label="Cycle in days" min={1} max={366} value={cycle} onChange={e => setCycle(Number(e.target.value))} style={{ width: 80 }} />}
            {repeat !== "none" && <input type="number" aria-label="Times" min={2} max={104} value={count} onChange={e => setCount(Number(e.target.value))} style={{ width: 80 }} />}
          </div>
          {many && <span className={styles.hint}>Each shift goes to the next person picked, in turn.</span>}
        </div>
      )}
      {a && b && named.length > 0 && (
        <div className={styles.alert} data-tone={warn ? "warn" : "ok"} role="status">
          <div><b>{named.map(p => p.name).join(", ")}, {ROLE_NAMES[role]}</b>{when(a, zone)} to {when(b, zone)}, {lengthText(b.getTime() - a.getTime())}. {notes.join(" ")}</div>
        </div>
      )}
      <ChangedNotice error={refused} busy={busy} reread={reread} ready={!!live}
        onLoad={() => { if (!live) return; setPicked(live.person_id ? [live.person_id] : []); setRole(live.role ?? "primary"); setFrom(stamp(live.starts_at, zone)); setTo(stamp(live.ends_at, zone)); setLen("custom"); setVersion(live.version); setRefused(null); }}
        onKeep={() => { if (live) void save(live.version); }} />
      <GoneNotice on={gone} onClose={onClose} />
    </Panel>
  );
}
