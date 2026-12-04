import { useState, type CSSProperties } from "react";
import { failure } from "../../api/http";
import { addShifts, removeShift, updateShift } from "../api/client";
import { KIND_NAMES, isFreezeWin } from "../api/kinds";
import type { ShiftOut, WindowKind, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import Panel from "../Panel";
import { DateField } from "../picker/DateField";
import { addDays, dayOf as dayOfZone, fromZoned, iso, longDay, weekStart, zonedParts } from "../time";
import { weekdayIndex } from "../views/items";

const two = (n: number) => String(n).padStart(2, "0");
const DAY = 86_400_000;
const WEEKS = 5;

const short = (at: string, zone: string) => new Date(at).toLocaleString("en-GB", { timeZone: zone, weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).replace(/,/g, "");
const shortDay = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
const range = (w: WindowOut, zone: string) => (isFreezeWin(w) ? `${longDay(w.start_date)} to ${longDay(w.end_date)}` : `${short(w.starts_at, zone)} to ${short(w.ends_at, zone)}`);
const initials = (name: string) => name.split(/\s+/).map(w => w[0]).slice(0, 2).join("").toUpperCase();
const lengthText = (r: ShiftOut) => { const days = (new Date(r.ends_at).getTime() - new Date(r.starts_at).getTime()) / DAY; return days === 1 ? "1 day" : days === 7 ? "1 week" : days >= 1 ? `${Math.round(days * 10) / 10} days` : `${Math.round(days * 24)} hours`; };

interface Props {
  rota: ShiftOut[];
  windows: WindowOut[];
  today: string;
  now: Date;
  zone: string;
  onWindow(w: WindowOut): void;
  onNewWindow(kind: WindowKind): void;
  onChanged(): void;
}

const stamp = (at: Date, zone: string) => { const p = zonedParts(at, zone); return `${iso(p.y, p.m, p.d)}T${two(p.h)}:${two(p.min)}`; };
const instant = (local: string, zone: string) => { const [d, t] = local.split("T"); const [y, m, day] = d.split("-").map(Number); const [h, min] = t.split(":").map(Number); return fromZoned(y, m, day, h, min, zone).toISOString(); };
const valid = (local: string) => /^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(local);

type Length = "day" | "weekend" | "week" | "custom";
const LENGTHS: [Length, string, string][] = [["day", "One day", "24 hours"], ["weekend", "Weekend", "to Monday"], ["week", "Week", "7 days"], ["custom", "Custom", "pick the end"]];
/** The end that goes with a start and a length; "weekend" runs to the next Monday at the same time. */
function endFor(len: Length, from: string): string {
  if (!valid(from)) return "";
  const day = from.slice(0, 10);
  return `${addDays(day, len === "day" ? 1 : len === "week" ? 7 : 7 - weekdayIndex(day))}${from.slice(10)}`;
}

export default function RotaAndWindows({ rota, windows, today, now, zone, onWindow, onNewWindow, onChanged }: Props) {
  const [names, setNames] = useState("");
  const [from, setFrom] = useState(`${today}T09:00`);
  const [to, setTo] = useState(endFor("week", `${today}T09:00`));
  const [len, setLen] = useState<Length>("week");
  const [repeat, setRepeat] = useState<"none" | "daily" | "weekly" | "custom">("none");
  const [cycle, setCycle] = useState(7);
  const [count, setCount] = useState(4);
  const [editing, setEditing] = useState<string | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<ShiftOut | null>(null);
  const [offset, setOffset] = useState(0);

  const t = now.getTime();
  const ms = (r: ShiftOut) => ({ a: new Date(r.starts_at).getTime(), b: new Date(r.ends_at).getTime() });
  const shown = [...rota].filter(r => ms(r).b > t).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
  const dayOf = (at: string) => dayOfZone(new Date(at), zone);
  const frozen = (r: ShiftOut) => windows.some(w => isFreezeWin(w) && w.start_date <= dayOf(new Date(ms(r).b - 1).toISOString()) && w.end_date >= dayOf(r.starts_at));
  const covered = (at: number) => rota.some(r => ms(r).a <= at && at < ms(r).b);
  const run = async (work: () => Promise<unknown>) => {
    setError(null);
    try { await work(); setRemoving(null); onChanged(); } catch (err) { setError(failure(err)); }
  };
  const reset = () => { setEditing(null); setNames(""); setDrawer(false); setError(null); };
  const open = (l: Length) => { setEditing(null); setNames(""); setRepeat("none"); setLen(l); setFrom(`${today}T09:00`); setTo(endFor(l, `${today}T09:00`)); setError(null); setDrawer(true); };
  const edit = (r: ShiftOut) => { setEditing(r.id); setNames(r.name); setFrom(stamp(new Date(r.starts_at), zone)); setTo(stamp(new Date(r.ends_at), zone)); setLen("custom"); setRepeat("none"); setError(null); setDrawer(true); };
  const cycleDays = repeat === "daily" ? 1 : repeat === "weekly" ? 7 : cycle;
  const add = () => {
    const list = names.split(",").map(n => n.trim()).filter(Boolean);
    if (!list.length) return setError("Type who is on call.");
    if (!valid(from) || !valid(to) || instant(to, zone) <= instant(from, zone)) return setError("The end must be after the start.");
    const body = { name: list[0], starts_at: instant(from, zone), ends_at: instant(to, zone) };
    if (editing) return void run(async () => { await updateShift(editing, body); reset(); });
    void run(async () => { await addShifts({ ...body, names: list, repeat: repeat === "none" ? null : { cycle_days: cycleDays, count } }); reset(); });
  };

  // Who is on call now: of the shifts running, the one added last. An earlier one running under it is the one being covered.
  const current = rota.filter(r => ms(r).a <= t && t < ms(r).b).sort((a, b) => a.added_at.localeCompare(b.added_at));
  const eff = current[current.length - 1];
  const under = current.length > 1 ? current[0] : null;
  const next = shown.find(r => ms(r).a > t);

  // The timeline: five weeks from a Monday, shift bands placed by their time.
  const start = weekStart(addDays(today, offset * 7));
  const startMs = fromZoned(...(start.split("-").map(Number) as [number, number, number]), 0, 0, zone).getTime();
  const endMs = (() => { const [y, m, d] = addDays(start, WEEKS * 7).split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone).getTime(); })();
  const pct = (at: number) => Math.max(0, Math.min(100, ((at - startMs) / (endMs - startMs)) * 100));
  const place = (a: number, b: number): CSSProperties | null => (b <= startMs || a >= endMs ? null : { left: `${pct(a)}%`, width: `${pct(b) - pct(a)}%` });
  const isCover = (r: ShiftOut) => rota.some(o => o.id !== r.id && o.added_at < r.added_at && ms(o).a < ms(r).b && ms(r).a < ms(o).b);
  const timeline = rota.filter(r => place(ms(r).a, ms(r).b));
  const gaps: { a: number; b: number }[] = [];
  if (shown.length) {
    let cursor = Math.max(t, startMs);
    const ordered = [...rota].map(ms).sort((x, y) => x.a - y.a);
    for (const s of ordered) {
      if (s.b <= cursor) continue;
      if (s.a > cursor) gaps.push({ a: cursor, b: Math.min(s.a, endMs) });
      cursor = Math.max(cursor, s.b);
      if (cursor >= endMs) break;
    }
    if (cursor < endMs) gaps.push({ a: cursor, b: endMs });
  }
  const dayStart = (day: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone).getTime(); };
  const tlDays = Array.from({ length: WEEKS * 7 }, (_, i) => addDays(start, i));
  const todayPos = t >= startMs && t < endMs ? pct(t) : null;
  const freezes = windows.flatMap(w => (isFreezeWin(w) && place(dayStart(w.start_date), dayStart(addDays(w.end_date, 1))) ? [w] : []));
  const marks = windows.flatMap(w => (w.kind === "maintenance" && new Date(w.starts_at).getTime() >= startMs && new Date(w.starts_at).getTime() < endMs ? [w] : []));

  // The drawer: a one-week strip of the shift and a note when it lands on someone else's.
  const fromDay = valid(from) ? from.slice(0, 10) : today;
  const toDay = valid(to) ? (to.endsWith("T00:00") ? addDays(to.slice(0, 10), -1) : to.slice(0, 10)) : fromDay;
  const first = names.split(",")[0]?.trim() ?? "";
  const lands = valid(from) && valid(to) && instant(to, zone) > instant(from, zone)
    ? rota.find(r => r.id !== editing && r.name !== first && ms(r).a < new Date(instant(to, zone)).getTime() && new Date(instant(from, zone)).getTime() < ms(r).b) : undefined;
  const pickLen = (l: Length) => { setLen(l); if (l !== "custom") setTo(endFor(l, from)); };

  return (
    <div className={styles.week}>
      <div className={styles.toolbar}>
        <button type="button" className={styles.btn} onClick={() => setOffset(0)}>This week</button>
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Previous weeks" onClick={() => setOffset(o => o - 1)}>‹</button>
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Next weeks" onClick={() => setOffset(o => o + 1)}>›</button>
        <h2 className={styles.range}>{shortDay(start)} to {shortDay(addDays(start, WEEKS * 7 - 1))}</h2>
        <button type="button" className={`${styles.btn} ${styles.push}`} onClick={() => open("day")}>Cover one day</button>
        <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} onClick={() => open("week")}>Add shift</button>
      </div>
      <div className={styles.rota}>
        <div className={styles.nowcard}>
          <span className={`${styles.av} ${styles.avBig}`} aria-hidden="true">{eff ? initials(eff.name) : "?"}</span>
          <div className={styles.who}>
            <small>On call now</small>
            {eff ? <><b>{eff.name}</b>{under && <span className="okx-badge okx-badge--info">Covering for {under.name}</span>}<small>Until {short(eff.ends_at, zone)}</small></> : <b>Nobody</b>}
          </div>
          <div className={styles.nx}>{next ? <><span>Next</span><b>{next.name}</b><span>{short(next.starts_at, zone)}</span></> : <span>No shift after this one</span>}</div>
        </div>

        <div className={styles.tl} role="group" aria-label="On call timeline">
          <div className={styles.tlHead}>
            {Array.from({ length: WEEKS }, (_, w) => <span key={w} className={styles.wkl} style={{ gridColumn: `${2 + w * 7} / span 7` }}><span className={styles.dn3}>{new Date(`${addDays(start, w * 7)}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" })} </span>{new Date(`${addDays(start, w * 7)}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })}</span>)}
            {tlDays.map((day, i) => <span key={day} className={styles.dl} data-today={day === today} style={{ gridColumn: i + 2 }}>{Number(day.slice(8))}</span>)}
          </div>
          <div className={styles.tlRow}><span className={styles.ln}>Primary</span>
            <div className={styles.tlLane}>
              {timeline.filter(r => !isCover(r)).map(r => <div key={r.id} className={`${styles.band} ${styles.bandOn}`} style={place(ms(r).a, ms(r).b)!} title={`${r.name}, ${short(r.starts_at, zone)} to ${short(r.ends_at, zone)}`}>{r.name}</div>)}
              {gaps.map(g => { const p = place(g.a, g.b); return p && <div key={g.a} className={`${styles.band} ${styles.bandGap}`} style={p}>Gap</div>; })}
            </div>
          </div>
          <div className={styles.tlRow}><span className={styles.ln}>Cover</span>
            <div className={styles.tlLane}>{timeline.filter(isCover).map(r => <div key={r.id} className={`${styles.band} ${styles.bandCover}`} style={place(ms(r).a, ms(r).b)!} title={`${r.name}, ${short(r.starts_at, zone)} to ${short(r.ends_at, zone)}`}>{r.name}</div>)}</div>
          </div>
          <div className={styles.tlRow}><span className={styles.ln}>Changes</span>
            <div className={styles.tlLane}>
              {freezes.map(w => <div key={w.id} className={`${styles.band} ${styles.bandFreeze}`} style={place(dayStart(w.start_date), dayStart(addDays(w.end_date, 1)))!} title={`Freeze: ${w.title}`}>{w.title}</div>)}
              {marks.map(w => <span key={w.id} className={styles.mk} role="img" aria-label={`Maintenance window: ${w.title}`} title={`${w.title}, ${short(w.starts_at, zone)}`} style={{ left: `${pct(new Date(w.starts_at).getTime())}%` }}>⚒</span>)}
            </div>
          </div>
          {todayPos !== null && <span className={styles.todayLine} style={{ left: `calc(var(--ln) + (100% - var(--ln)) * ${todayPos / 100})` }} aria-hidden="true" />}
        </div>

        {removing && (
          <div className={styles.dialog} role="alertdialog" aria-label="Remove shift">
            <span>Remove the shift of {removing.name} from {short(removing.starts_at, zone)} from the rota?</span>
            <div className={styles.row}>
              <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => void run(() => removeShift(removing.id))}>Yes, remove shift</button>
              <button type="button" className={styles.btn} autoFocus onClick={() => setRemoving(null)}>Keep shift</button>
            </div>
          </div>
        )}
        {error && !drawer && <p className={styles.err} role="alert">{error}</p>}

        <div className={styles.card2}>
          <h3>Coming up</h3>
          {shown.map(r => {
            const gapAfter = !covered(ms(r).b);
            return (
              <div key={r.id} className={styles.sr}>
                <span className={styles.av} aria-hidden="true">{initials(r.name)}</span>
                <div><b>{r.name}</b><small>{short(r.starts_at, zone)} to {short(r.ends_at, zone)}</small></div>
                <span className="okx-row" style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap", justifyContent: "flex-end" }}>
                  <span className={styles.len}>{lengthText(r)}</span>
                  {frozen(r) && <span className="okx-badge okx-badge--warning">Freeze</span>}
                  {gapAfter && <span className="okx-badge okx-badge--danger">Gap after</span>}
                </span>
                <span />
                <div className={styles.srAct}>
                  <button type="button" className={`${styles.btn} ${styles.btnGhost}`} aria-label={`Edit shift of ${r.name} from ${short(r.starts_at, zone)}`} onClick={() => edit(r)}>Edit</button>
                  <button type="button" className={`${styles.btn} ${styles.btnGhost}`} aria-label={`Remove shift of ${r.name} from ${short(r.starts_at, zone)}`} onClick={() => setRemoving(r)}>Remove</button>
                </div>
              </div>
            );
          })}
          {shown.length === 0 && <p className={styles.emptyRow}>No shifts on the rota yet.</p>}
        </div>

        <div className={styles.card2}>
          <h3>Maintenance windows and freezes
            <button type="button" className={styles.btn} onClick={() => onNewWindow("maintenance")}>New window</button>
            <button type="button" className={styles.btn} style={{ marginLeft: 0 }} onClick={() => onNewWindow("code_freeze")}>New code freeze</button>
            <button type="button" className={styles.btn} style={{ marginLeft: 0 }} onClick={() => onNewWindow("maintenance_freeze")}>New maintenance freeze</button>
          </h3>
          <div style={{ display: "grid", gap: 8, padding: "0 12px 12px" }}>
            {windows.map(w => {
              const state = isFreezeWin(w) ? null : now < new Date(w.starts_at) ? "Planned" : now < new Date(w.ends_at) ? "In progress" : "Ended";
              return (
                <button key={w.id} type="button" className={styles.listCard} onClick={() => onWindow(w)}>
                  <span><b>{KIND_NAMES[w.kind]}: {w.title}</b> {state && <span className={`okx-badge ${state === "Planned" ? "okx-badge--info" : state === "In progress" ? "okx-badge--warning" : ""}`}>{state}</span>}</span>
                  <span className={styles.hint}>{range(w, zone)}</span>
                </button>
              );
            })}
            {windows.length === 0 && <span className={styles.hint}>No windows or freezes planned.</span>}
          </div>
        </div>
      </div>

      {drawer && (
        <Panel label={editing ? "Edit shift" : "Add shift"} title={editing ? "Edit shift" : "Add shift"} onClose={reset} onSubmit={add} onEdit={() => setError(null)} error={error ? { text: error } : null}
          footer={<><button type="button" className={styles.btn} data-keep onClick={reset}>Cancel</button><button type="submit" className={`${styles.btn} ${styles.btnPrimary}`}>{editing ? "Save shift" : "Add shift"}</button></>}>
          <div className={styles.field}>
            <label htmlFor="shift-names">Names on call</label>
            <input id="shift-names" placeholder={editing ? "Name" : "Name, or Ana, Ben for a rotation"} maxLength={400} value={names} onChange={e => setNames(e.target.value)} />
          </div>
          <div className={styles.field} role="group" aria-label="Length">
            <span>Length</span>
            <div className={styles.tiles}>
              {LENGTHS.map(([k, label, sub]) => <button key={k} type="button" data-keep className={styles.tile} aria-pressed={len === k} onClick={() => pickLen(k)}>{label}<small>{sub}</small></button>)}
            </div>
          </div>
          <div className={styles.field}>
            <label htmlFor="shift-from">Shift starts</label>
            <DateField id="shift-from" mode="datetime" zone={zone} value={from} onChange={v => { setFrom(v); if (len !== "custom") setTo(endFor(len, v)); }} />
          </div>
          <div className={styles.field}>
            <label htmlFor="shift-to">Shift ends</label>
            <DateField id="shift-to" mode="datetime" zone={zone} value={to} onChange={v => { setTo(v); setLen("custom"); }} partner={from} />
          </div>
          {!editing && (
            <div className={styles.field}>
              <label htmlFor="shift-repeat">Repeat</label>
              <div className={styles.row}>
                <select id="shift-repeat" value={repeat} onChange={e => setRepeat(e.target.value as typeof repeat)}>
                  <option value="none">Does not repeat</option><option value="daily">Every day</option><option value="weekly">Every week</option><option value="custom">Every N days</option>
                </select>
                {repeat === "custom" && <input type="number" aria-label="Cycle in days" min={1} max={366} value={cycle} onChange={e => setCycle(Number(e.target.value))} style={{ width: 80 }} />}
                {repeat !== "none" && <input type="number" aria-label="Times" min={2} max={104} value={count} onChange={e => setCount(Number(e.target.value))} style={{ width: 80 }} />}
              </div>
            </div>
          )}
          <div className={styles.prev} aria-label="Preview of the shift">
            <span className={styles.hint}>First week</span>
            <div className={styles.row7}>{Array.from({ length: 7 }, (_, i) => { const day = addDays(fromDay, i); return <span key={day} data-on={day >= fromDay && day <= toDay} title={shortDay(day)}>{shortDay(day).slice(0, 3)}</span>; })}</div>
          </div>
          {lands && <p className={styles.note} role="note">This covers part of the shift of {lands.name}. Where shifts overlap, the one added last is on call.</p>}
        </Panel>
      )}
    </div>
  );
}
