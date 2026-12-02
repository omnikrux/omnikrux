import { useState } from "react";
import { failure } from "../../api/http";
import { removeOncall, setOncall } from "../api/client";
import type { RotaWeekOut, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import { addDays, longDay, weekStart } from "../time";

const range = (w: WindowOut) => (w.kind === "freeze" ? `${longDay(w.start_date)} to ${longDay(w.end_date)}` : `${new Date(w.starts_at).toLocaleString()} to ${new Date(w.ends_at).toLocaleString()}`);

interface Props {
  rota: RotaWeekOut[];
  windows: WindowOut[];
  today: string;
  now: Date;
  onWindow(w: WindowOut): void;
  onNewWindow(kind: "maintenance" | "freeze"): void;
  onChanged(): void;
}

export default function RotaAndWindows({ rota, windows, today, now, onWindow, onNewWindow, onChanged }: Props) {
  const [week, setWeek] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const frozen = (ws: string) => windows.some(w => w.kind === "freeze" && w.start_date <= addDays(ws, 6) && w.end_date >= ws);
  const current = weekStart(today);
  const run = async (work: () => Promise<unknown>) => {
    setError(null);
    try { await work(); onChanged(); } catch (err) { setError(failure(err)); }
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
        <table>
          <thead><tr><th align="left">Week of</th><th align="left">On call</th><th /></tr></thead>
          <tbody>
            {rota.map(r => (
              <tr key={r.week_start}>
                <td>{longDay(r.week_start)}</td>
                <td>{r.name} {r.week_start === current && <span className={styles.badge}>On call now</span>} {frozen(r.week_start) && <span className={styles.badge}>Freeze week</span>}</td>
                <td><button type="button" className={styles.btn} aria-label={`Remove week of ${longDay(r.week_start)}`} onClick={() => void run(() => removeOncall(r.week_start))}>Remove</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {rota.length === 0 && <span className={styles.hint}>No weeks on the rota yet.</span>}
        <p className={styles.hint} style={{ margin: 0 }}>Names are typed in for now. Handover is every Monday 09:00.</p>
        <div className={styles.row}>
          <input type="date" aria-label="Week starting" value={week} onChange={e => setWeek(e.target.value)} />
          <input aria-label="Name on call" placeholder="Name" value={name} onChange={e => setName(e.target.value)} />
          <button type="button" className={styles.btn} onClick={add}>Add week</button>
        </div>
        {error && <p className={styles.err} role="alert">{error}</p>}

        <div className={styles.row} style={{ marginTop: 16 }}>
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
              <span className={styles.hint}>{range(w)}</span>
            </button>
          );
        })}
        {windows.length === 0 && <span className={styles.hint}>No windows or freezes planned.</span>}
      </div>
    </div>
  );
}
