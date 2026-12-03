import { useState } from "react";
import { failure } from "../../api/http";
import { removeOncall, setOncall } from "../api/client";
import type { RotaWeekOut, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import { addDays, longDay, weekStart } from "../time";

const when = (iso: string, zone: string) => new Date(iso).toLocaleString("en-GB", { timeZone: zone, weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }).replace(/,/g, "");
const range = (w: WindowOut, zone: string) => (w.kind === "freeze" ? `${longDay(w.start_date)} to ${longDay(w.end_date)}` : `${when(w.starts_at, zone)} to ${when(w.ends_at, zone)}`);

interface Props {
  rota: RotaWeekOut[];
  windows: WindowOut[];
  today: string;
  now: Date;
  zone: string;
  onWindow(w: WindowOut): void;
  onNewWindow(kind: "maintenance" | "freeze"): void;
  onChanged(): void;
}

export default function RotaAndWindows({ rota, windows, today, now, zone, onWindow, onNewWindow, onChanged }: Props) {
  const [week, setWeek] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const frozen = (ws: string) => windows.some(w => w.kind === "freeze" && w.start_date <= addDays(ws, 6) && w.end_date >= ws);
  const current = weekStart(today);
  const run = async (work: () => Promise<unknown>) => {
    setError(null);
    try { await work(); setRemoving(null); onChanged(); } catch (err) { setError(failure(err)); }
  };
  const add = () => {
    if (!week || weekStart(week) !== week) return setError("Pick a Monday: a rota week starts on Monday.");
    if (!name.trim()) return setError("Type who is on call.");
    void run(async () => { await setOncall(week, name.trim()); setWeek(""); setName(""); });
  };

  return (
    <div className={styles.scroll}>
      <div className={styles.stack}>
        <h2 style={{ margin: 0, fontSize: 15 }}>On-call rota</h2>
        <div className={styles.tableWrap}><table>
          <thead><tr><th align="left">Week of</th><th align="left">On call</th><th /></tr></thead>
          <tbody>
            {rota.map(r => (
              <tr key={r.week_start}>
                <td>{longDay(r.week_start)}</td>
                <td>{r.name} {r.week_start === current && <span className={styles.badge}>On call now</span>} {frozen(r.week_start) && <span className={styles.badge}>Freeze week</span>}</td>
                <td>
                  <div className={`${styles.row} ${styles.wrap}`}>
                    <button type="button" className={styles.btn} aria-label={`Edit week of ${longDay(r.week_start)}`} onClick={() => { setWeek(r.week_start); setName(r.name); setError(null); }}>Edit</button>
                    <button type="button" className={styles.btn} aria-label={`Remove week of ${longDay(r.week_start)}`} onClick={() => setRemoving(r.week_start)}>Remove</button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table></div>
        {removing && (
          <div className={styles.dialog} role="alertdialog" aria-label="Remove week">
            <span>Remove the week of {longDay(removing)} from the rota?</span>
            <div className={styles.row}>
              <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => void run(() => removeOncall(removing))}>Yes, remove week</button>
              <button type="button" className={styles.btn} autoFocus onClick={() => setRemoving(null)}>Keep week</button>
            </div>
          </div>
        )}
        {rota.length === 0 && <span className={styles.hint}>No weeks on the rota yet.</span>}
        <p className={styles.hint} style={{ margin: 0 }}>Names are typed in for now. Handover is every Monday 09:00. Edit a week to change who is on call.</p>
        <form className={`${styles.row} ${styles.wrap}`} onSubmit={e => { e.preventDefault(); add(); }}>
          <input type="date" aria-label="Week starting" value={week} onChange={e => setWeek(e.target.value)} />
          <input aria-label="Name on call" placeholder="Name" maxLength={80} value={name} onChange={e => setName(e.target.value)} />
          <button type="submit" className={styles.btn}>{rota.some(r => r.week_start === week) ? "Replace week" : "Add week"}</button>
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
