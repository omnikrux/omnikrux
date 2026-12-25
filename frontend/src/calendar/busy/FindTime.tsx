import { useState } from "react";
import { findTime } from "../api/client";
import type { BusyAccount, CalendarOut, FindTimeOut } from "../api/types";
import { failure } from "../../api/http";
import styles from "../Calendar.module.css";
import { addDays, dayOf, fromZoned, longDay, zonedParts } from "../time";

const two = (n: number) => String(n).padStart(2, "0");
const at = (iso: string, zone: string) => { const p = zonedParts(new Date(iso), zone); return { day: dayOf(new Date(iso), zone), time: `${two(p.h)}:${two(p.min)}` }; };

/** Times that suit you and the colleagues who share their busy times. Picking one opens the new event form with it filled in. */
export default function FindTime({ colleagues, calendars, zone, today, onPick, onClose }: { colleagues: BusyAccount[]; calendars: CalendarOut[]; zone: string; today: string; onPick(day: string, time: string, minutes: number): void; onClose(): void }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const [minutes, setMinutes] = useState(30);
  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(addDays(today, 7));
  const [hours, setHours] = useState<[number, number]>([9, 17]);
  const [weekends, setWeekends] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [found, setFound] = useState<FindTimeOut | null>(null);
  const real = calendars.filter(c => c.provider !== "team");
  const mine = [...new Set(real.filter(c => c.mine !== false).map(c => c.account_id))];
  // Calendars a colleague shared with you in full are choices too: named by their address, else their name.
  const shared = [...new Map(real.filter(c => c.mine === false).map(c => [c.account_id, { id: c.account_id, name: c.address ?? c.name, owner_name: c.address ?? c.name, unknown: false, blocks: [] } as BusyAccount])).values()];
  const choices = [...colleagues, ...shared.filter(s => !colleagues.some(c => c.id === s.id))];
  const name = (id: string) => choices.find(c => c.id === id)?.owner_name ?? "A colleague";
  const valid = !!from && !!to && from <= to;
  async function run() {
    setBusy(true); setError(null);
    try {
      const day = (v: string) => { const [y, m, d] = v.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone).toISOString(); };
      // The range is whole days in the shown zone; the server clamps it to now.
      setFound(await findTime({ accounts: [...mine, ...chosen], start: day(from), end: day(addDays(to, 1)), minutes, from_hour: hours[0], to_hour: hours[1], weekends, zone }));
    } catch (err) { setError(failure(err)); setFound(null); }
    setBusy(false);
  }
  return (
    <section className={styles.findTime} aria-label="Find a time">
      <div className={styles.findHead}><b>Find a time</b><button type="button" className={styles.btn} onClick={onClose}>Close</button></div>
      <fieldset className={styles.findWho}>
        <legend>Who</legend>
        <span>You</span>
        {choices.length === 0 && <span className={styles.hint}>No colleague shares their calendar with you yet.</span>}
        {choices.map(c => <label key={c.id} className={styles.showRow}><input type="checkbox" checked={chosen.includes(c.id)} onChange={() => setChosen(x => x.includes(c.id) ? x.filter(y => y !== c.id) : [...x, c.id])} />{c.owner_name}</label>)}
      </fieldset>
      <div className={styles.findRow}>
        <label>Length<select value={minutes} onChange={e => setMinutes(Number(e.target.value))}>{[15, 30, 45, 60, 90, 120].map(m => <option key={m} value={m}>{m} minutes</option>)}</select></label>
        <label>From<input type="date" value={from} onChange={e => setFrom(e.target.value)} /></label>
        <label>To<input type="date" value={to} onChange={e => setTo(e.target.value)} /></label>
        <label>Day starts<select value={hours[0]} onChange={e => setHours([Number(e.target.value), hours[1]])}>{Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{two(h)}:00</option>)}</select></label>
        <label>Day ends<select value={hours[1]} onChange={e => setHours([hours[0], Number(e.target.value)])}>{Array.from({ length: 24 }, (_, h) => <option key={h + 1} value={h + 1}>{two(h + 1)}:00</option>)}</select></label>
        <label className={styles.showRow}><input type="checkbox" checked={weekends} onChange={e => setWeekends(e.target.checked)} />Weekends</label>
        <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || mine.length === 0 || !valid || hours[0] >= hours[1] || chosen.length === 0} onClick={() => void run()}>{busy ? "Looking" : "Find a time"}</button>
      </div>
      {chosen.length === 0 && <p className={styles.hint}>Choose at least one colleague.</p>}
      {error && <p role="alert">{error}</p>}
      {found && (
        <div role="status">
          {found.unknown.length > 0 && <p>{found.unknown.map(i => mine.includes(i) ? "One of your accounts" : name(i)).join(", ")}: Unknown, its calendar could not be read, so it is not counted.</p>}
          {found.slots.length === 0 ? <p>No time suits everybody in these days. Try more days or longer hours.</p>
            : <ul className={styles.slots} aria-label="Times that suit everybody">{found.slots.map(s => { const a = at(s.start, zone), b = at(s.end, zone); return <li key={s.start}><button type="button" className={styles.btn} onClick={() => onPick(a.day, a.time, minutes)}>{longDay(a.day)}, {a.time} to {b.time}</button></li>; })}</ul>}
        </div>
      )}
    </section>
  );
}
