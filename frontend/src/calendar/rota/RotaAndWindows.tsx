import { useState } from "react";
import { failure } from "../../api/http";
import { addShifts, removeShift, updateShift } from "../api/client";
import type { ShiftOut, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import { addDays, dayOf as dayOfZone, fromZoned, iso, longDay, zonedParts } from "../time";

const two = (n: number) => String(n).padStart(2, "0");

const when = (iso: string, zone: string) => new Date(iso).toLocaleString("en-GB", { timeZone: zone, weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }).replace(/,/g, "");
const range = (w: WindowOut, zone: string) => (w.kind === "freeze" ? `${longDay(w.start_date)} to ${longDay(w.end_date)}` : `${when(w.starts_at, zone)} to ${when(w.ends_at, zone)}`);

interface Props {
  rota: ShiftOut[];
  windows: WindowOut[];
  today: string;
  now: Date;
  zone: string;
  onWindow(w: WindowOut): void;
  onNewWindow(kind: "maintenance" | "freeze"): void;
  onChanged(): void;
}

const stamp = (at: Date, zone: string) => { const p = zonedParts(at, zone); return `${iso(p.y, p.m, p.d)}T${two(p.h)}:${two(p.min)}`; };
const instant = (local: string, zone: string) => { const [d, t] = local.split("T"); const [y, m, day] = d.split("-").map(Number); const [h, min] = t.split(":").map(Number); return fromZoned(y, m, day, h, min, zone).toISOString(); };
const PRESETS: [string, number][] = [["One day", 1], ["Weekend", 2], ["One week", 7]];

export default function RotaAndWindows({ rota, windows, today, now, zone, onWindow, onNewWindow, onChanged }: Props) {
  const [names, setNames] = useState("");
  const [from, setFrom] = useState(`${today}T09:00`);
  const [to, setTo] = useState(`${addDays(today, 7)}T09:00`);
  const [repeat, setRepeat] = useState<"none" | "daily" | "weekly" | "custom">("none");
  const [cycle, setCycle] = useState(7);
  const [count, setCount] = useState(4);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<ShiftOut | null>(null);
  const shown = [...rota].filter(r => new Date(r.ends_at) > now).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
  const dayOf = (at: string) => dayOfZone(new Date(at), zone);
  const frozen = (r: ShiftOut) => windows.some(w => w.kind === "freeze" && w.start_date <= dayOf(new Date(new Date(r.ends_at).getTime() - 1).toISOString()) && w.end_date >= dayOf(r.starts_at));
  const run = async (work: () => Promise<unknown>) => {
    setError(null);
    try { await work(); setRemoving(null); onChanged(); } catch (err) { setError(failure(err)); }
  };
  const preset = (days: number) => setTo(`${addDays(from.slice(0, 10), days)}${from.slice(10)}`);
  const reset = () => { setEditing(null); setNames(""); };
  const cycleDays = repeat === "daily" ? 1 : repeat === "weekly" ? 7 : cycle;
  const add = () => {
    const list = names.split(",").map(n => n.trim()).filter(Boolean);
    if (!list.length) return setError("Type who is on call.");
    if (!from || !to || instant(to, zone) <= instant(from, zone)) return setError("The end must be after the start.");
    const body = { name: list[0], starts_at: instant(from, zone), ends_at: instant(to, zone) };
    if (editing) return void run(async () => { await updateShift(editing, body); reset(); });
    void run(async () => { await addShifts({ ...body, names: list, repeat: repeat === "none" ? null : { cycle_days: cycleDays, count } }); reset(); });
  };

  return (
    <div className={styles.scroll}>
      <div className={styles.stack}>
        <h2 style={{ margin: 0, fontSize: 15 }}>On-call rota</h2>
        <div className={styles.tableWrap}><table>
          <thead><tr><th align="left">From</th><th align="left">To</th><th align="left">On call</th><th /></tr></thead>
          <tbody>
            {shown.map(r => (
              <tr key={r.id}>
                <td>{when(r.starts_at, zone)}</td>
                <td>{when(r.ends_at, zone)}</td>
                <td>{r.name} {new Date(r.starts_at) <= now && now < new Date(r.ends_at) && <span className={styles.badge}>On call now</span>} {frozen(r) && <span className={styles.badge}>Freeze</span>}</td>
                <td>
                  <div className={`${styles.row} ${styles.wrap}`}>
                    <button type="button" className={styles.btn} aria-label={`Edit shift of ${r.name} from ${when(r.starts_at, zone)}`} onClick={() => { setEditing(r.id); setNames(r.name); setFrom(stamp(new Date(r.starts_at), zone)); setTo(stamp(new Date(r.ends_at), zone)); setRepeat("none"); setError(null); }}>Edit</button>
                    <button type="button" className={styles.btn} aria-label={`Remove shift of ${r.name} from ${when(r.starts_at, zone)}`} onClick={() => setRemoving(r)}>Remove</button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table></div>
        {removing && (
          <div className={styles.dialog} role="alertdialog" aria-label="Remove shift">
            <span>Remove the shift of {removing.name} from {when(removing.starts_at, zone)} from the rota?</span>
            <div className={styles.row}>
              <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => void run(() => removeShift(removing.id))}>Yes, remove shift</button>
              <button type="button" className={styles.btn} autoFocus onClick={() => setRemoving(null)}>Keep shift</button>
            </div>
          </div>
        )}
        {shown.length === 0 && <span className={styles.hint}>No shifts on the rota yet.</span>}
        <p className={styles.hint} style={{ margin: 0 }}>A shift starts any day at any time and lasts any length. Several names rotate in turn. Where two shifts overlap, the one added last is on call, so a one-day cover goes on top of a week.</p>
        <form className={`${styles.row} ${styles.wrap}`} onSubmit={e => { e.preventDefault(); add(); }}>
          <input aria-label="Names on call" placeholder={editing ? "Name" : "Name, or Ana, Ben for a rotation"} maxLength={400} value={names} onChange={e => setNames(e.target.value)} />
          <input type="datetime-local" aria-label="Shift starts" value={from} onChange={e => setFrom(e.target.value)} />
          <input type="datetime-local" aria-label="Shift ends" value={to} onChange={e => setTo(e.target.value)} />
          {PRESETS.map(([label, days]) => <button key={label} type="button" className={styles.btn} onClick={() => preset(days)}>{label}</button>)}
          {!editing && (
            <>
              <select aria-label="Repeat" value={repeat} onChange={e => setRepeat(e.target.value as typeof repeat)}>
                <option value="none">Does not repeat</option><option value="daily">Every day</option><option value="weekly">Every week</option><option value="custom">Every N days</option>
              </select>
              {repeat === "custom" && <input type="number" aria-label="Cycle in days" min={1} max={366} value={cycle} onChange={e => setCycle(Number(e.target.value))} style={{ width: 70 }} />}
              {repeat !== "none" && <input type="number" aria-label="Times" min={2} max={104} value={count} onChange={e => setCount(Number(e.target.value))} style={{ width: 70 }} />}
            </>
          )}
          <button type="submit" className={styles.btn}>{editing ? "Save shift" : "Add shift"}</button>
          {editing && <button type="button" className={styles.btn} onClick={reset}>Cancel</button>}
        </form>
        {error && <p className={styles.err} role="alert">{error}</p>}

        <div className={`${styles.row} ${styles.wrap}`} style={{ marginTop: 16 }}>
          <h2 style={{ margin: 0, fontSize: 15, flex: 1 }}>Maintenance windows and freezes</h2>
          <button type="button" className={styles.btn} onClick={() => onNewWindow("maintenance")}>New window or freeze</button>
          <button type="button" className={styles.btn} onClick={() => onNewWindow("freeze")}>New freeze</button>
        </div>
        <p className={styles.hint} style={{ margin: 0 }}>They show as bands on every calendar view.</p>
        {windows.map(w => {
          const state = w.kind === "freeze" ? null : now < new Date(w.starts_at) ? "Planned" : now < new Date(w.ends_at) ? "In progress" : "Ended";
          return (
            <button key={w.id} type="button" className={styles.btn} style={{ textAlign: "left", height: "auto", padding: "8px 10px" }} onClick={() => onWindow(w)}>
              <b>{w.kind === "freeze" ? "Freeze" : "Maintenance"}: {w.title}</b> {state && <span className={styles.badge}>{state}</span>}<br />
              <span className={styles.hint}>{range(w, zone)}</span>
            </button>
          );
        })}
        {windows.length === 0 && <span className={styles.hint}>No windows or freezes planned.</span>}
      </div>
    </div>
  );
}
