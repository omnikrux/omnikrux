import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";
import { failure } from "../../api/http";
import { useNeeds } from "../../api/useNeeds";
import { useInstalled } from "../../features/shell/installedApps";
import { addShifts, putOncallSettings, removeShift } from "../api/client";
import { KIND_NAMES, isFreezeWin } from "../api/kinds";
import type { AwayOut, MaintenanceOut, OncallSettings, PersonOut, PtoOut, ShiftOut, WindowKind, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import { addDays, dayOf, fromZoned, nextSlot, packRows, weekStart } from "../time";
import { weekdayIndex } from "../views/items";
import { Avatar, Copy, PTO_NAMES, ROLE_NAMES, dayText, initials, instant, intent, lengthText, overlapList, ptoTone, stamp, useLoading, valid, when, wkTime } from "./bits";
import { covered, gaps, onCallAt, ptoClashes, segments, winner, workdays } from "./oncall";
import css from "./OnCall.module.css";
import ShiftDrawer from "./ShiftDrawer";

type Mode = "week" | "16" | "quarter";
const SPAN: Record<Mode, number> = { week: 7, "16": 16, quarter: 91 };
const ROW = 34;
const DAY = 86_400_000;
const KIND_TONE: Record<WindowKind, string> = { maintenance: "okx-badge--warning", code_freeze: "okx-badge--warning", maintenance_freeze: "okx-badge--warning" };
const ms = (t: string) => new Date(t).getTime();
const overlaps = (a: ShiftOut, b: ShiftOut) => ms(a.starts_at) < ms(b.ends_at) && ms(b.starts_at) < ms(a.ends_at);

interface Props {
  rota: ShiftOut[];
  windows: WindowOut[];
  people: PersonOut[];
  /** Me's approved days off. */
  pto: PtoOut[];
  /** Everyone's, for a new shift. */
  away: (AwayOut | PtoOut)[];
  settings: OncallSettings | undefined;
  today: string;
  now: Date;
  zone: string;
  onWindow(w: WindowOut): void;
  onNewWindow(kind: WindowKind): void;
  onPeople(): void;
  onChanged(): void;
  /** The server cut the list: the shifts after the last one loaded are not known. */
  truncated?: boolean;
}

type Pane = "details" | "override" | "remove" | "done";

export default function OnCall({ rota: loaded, windows, people, pto, away, settings, today, now, zone, onWindow, onNewWindow, onPeople, onChanged, truncated }: Props) {
  const handover = settings?.handover ?? "09:00";
  // A new override shows at once: the server's answer is kept here until the refetched rota carries it.
  const [fresh, setFresh] = useState<ShiftOut[]>([]);
  useEffect(() => setFresh([]), [loaded]);
  const rota = fresh.length ? [...loaded, ...fresh.filter(f => !loaded.some(r => r.id === f.id))] : loaded;
  const loading = useLoading("oncall", "windows", "people");
  const [mode, setMode] = useState<Mode>("16");
  const [offset, setOffset] = useState(0);
  const [pop, setPop] = useState<{ shift: ShiftOut; from: HTMLElement | null } | null>(null);
  const [pane, setPane] = useState<Pane>("details");
  const [drawer, setDrawer] = useState<{ editing: ShiftOut | null; prefill?: { from: string; to: string } } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [full, setFull] = useState(false);
  const needs = useNeeds("calendar", "operator", "Calendar");
  // Monitoring tells these two people when an alert opens an incident: the lanes say so only when it is installed.
  const told = useInstalled().has("monitoring");
  const [adding, setAdding] = useState(false);
  const [said, setSaid] = useState("");

  const t = now.getTime();
  const me = people.find(p => p.is_me) ?? null;
  const person = (id: string | null) => people.find(p => p.id === id);
  const dayStart = (day: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone).getTime(); };

  // The days on show: from Monday in Week, otherwise from today, moved by Earlier and Later.
  const n = SPAN[mode];
  const first = mode === "week" ? weekStart(addDays(today, offset)) : addDays(today, offset);
  const last = addDays(first, n - 1);
  const lo = dayStart(first), hi = dayStart(addDays(first, n));
  const pct = (at: number, a = lo, b = hi) => Math.max(0, Math.min(100, ((at - a) / (b - a)) * 100));
  const place = (a: number, b: number) => (b <= lo || a >= hi ? null : { left: pct(a), width: pct(b) - pct(a), cl: a < lo, cr: b > hi, narrow: (Math.min(b, hi) - Math.max(a, lo)) / (hi - lo) < 0.085 });
  const days = Array.from({ length: n }, (_, i) => addDays(first, i));

  // Lanes: an override, or an old shift laid over an earlier one, goes in the row above the shift it covers.
  const inView = (s: ShiftOut) => !!place(ms(s.starts_at), ms(s.ends_at));
  const onTop = (s: ShiftOut) => !!s.override_of || rota.some(o => o.id !== s.id && o.role === s.role && !o.override_of && o.added_at < s.added_at && overlaps(o, s));
  const lane = (role: ShiftOut["role"]) => { const mine = rota.filter(s => s.role === role && inView(s)); return { top: mine.filter(onTop), base: mine.filter(s => !onTop(s)) }; };
  const primary = lane("primary"), secondary = lane("secondary");
  // shortcut: CalendarApp loads the rota a year ahead, so no gaps are drawn past that; load by range if people plan further.
  const far = dayStart(addDays(today, 365));
  // A cut list cannot tell a gap from a shift that was not loaded, so no gaps are drawn then.
  const allGaps = useMemo(() => (truncated ? [] : gaps(rota, now, new Date(far))), [rota, now, far, truncated]);
  const holes = allGaps.filter(g => g.start.getTime() < hi && g.end.getTime() > lo); // real ends; the bar clips to the view
  const maint = windows.filter((w): w is MaintenanceOut => !isFreezeWin(w) && !!place(ms(w.starts_at), ms(w.ends_at)));
  const freezes = windows.filter(isFreezeWin).filter(w => place(dayStart(w.start_date), dayStart(addDays(w.end_date, 1))));
  const offs = pto.filter(p => place(dayStart(p.start_date), dayStart(addDays(p.end_date, 1))));
  const clashes = ptoClashes(rota, pto, me?.id ?? null, zone).filter(c => c.end.getTime() > t);

  // Now and next.
  const p1 = onCallAt(rota, now, "primary"), p2 = onCallAt(rota, now, "secondary");
  const nextAt = p1 ? p1.until : segments(rota, "primary", now, new Date(t + 400 * DAY))[0]?.start;
  const nextWho = nextAt ? winner(rota, "primary", nextAt) : null;
  // Gaps that start in the next 14 days, measured to their real end; one that runs past the horizon has no later shift.
  const isOpen = (g: { end: Date }) => g.end.getTime() >= far; // after the last planned shift
  const soonGaps = allGaps.filter(g => g.start.getTime() < t + 14 * DAY);
  const soonGap = soonGaps[0];
  const gapEnd = (g: { start: Date; end: Date }) => `${when(g.end, zone)} (${lengthText(g.end.getTime() - g.start.getTime())})`;
  const gapRange = (g: { start: Date; end: Date }) => (isOpen(g) ? `from ${when(g.start, zone)}, nothing is planned after the last shift` : `${when(g.start, zone)} to ${gapEnd(g)}`);

  const open = (shift: ShiftOut, from: HTMLElement | null) => { setPop({ shift, from }); setPane("details"); setError(null); };
  const close = () => { const back = pop && (document.querySelector<HTMLElement>(`[data-shift-id="${pop.shift.id}"]`) ?? pop.from); setPop(null); back?.focus(); };
  const move = (day: string) => setOffset(Math.round((dayStart(day) - dayStart(today)) / DAY));
  const run = async (work: () => Promise<unknown>) => { setError(null); try { await work(); setPop(null); onChanged(); } catch (err) { setError(failure(err)); } };

  const bar = (key: string, cls: string, row: number, a: number, b: number, label: string, body: ReactNode, short: ReactNode, onClick?: (el: HTMLElement) => void, extra: Record<string, unknown> = {}, spill?: string) => {
    const p = place(a, b);
    if (!p) return null;
    const style: CSSProperties = { left: `${p.left}%`, width: `${p.width}%`, top: row * ROW + 6 };
    const cl = `${css.bar} ${cls} ${p.cl ? css.cl : ""} ${p.cr ? css.cr : ""} ${p.narrow ? css.n : ""}`;
    const right = p.left + p.width > 70; // a narrow bar is drawn at least 11px wide (padding and border), so the name is placed from that width
    const inside = p.narrow ? (spill ? null : short) : body; // a name written beside the bar is not written inside it too
    return [
      onClick
        ? <button key={key} type="button" className={cl} style={style} aria-label={label} title={label} onClick={e => onClick(e.currentTarget)} {...extra}>{inside}</button>
        : <span key={key} className={cl} style={style} role="img" aria-label={label} title={label}>{inside}</span>,
      p.narrow && spill ? <span key={`${key}-s`} className={css.spill} aria-hidden="true" style={{ top: row * ROW + 6, ...(right ? { right: `calc(${100 - p.left}% + 14px)` } : { left: `calc(${p.left}% + max(${p.width}%, 11px) + 14px)` }) }}>{spill}</span> : null,
    ];
  };
  const shiftBar = (s: ShiftOut, row: number) => {
    const a = ms(s.starts_at), b = ms(s.ends_at);
    const parent = s.override_of ? rota.find(x => x.id === s.override_of) : undefined;
    const range = `${wkTime(s.starts_at, zone)} to ${wkTime(s.ends_at, zone)}`;
    const label = `${s.name}, ${ROLE_NAMES[s.role]}${parent ? `, covers ${parent.name}` : ""}, ${when(s.starts_at, zone)} to ${when(s.ends_at, zone)}`;
    const cls = s.override_of ? css.ov : s.role === "primary" ? css.p : css.s;
    const clash = clashes.some(c => c.shift.id === s.id);
    return bar(s.id, `${cls} ${clash ? css.warnout : ""}`, row, a, b, label,
      <><Avatar id={s.person_id} name={s.name} size={18} /><b>{s.name}</b><small>{person(s.person_id)?.role ? `${person(s.person_id)!.role}, ` : ""}{range}, {lengthText(b - a)}</small></>,
      <b>{initials(s.name)}</b>,
      el => open(s, el), { "data-shift-id": s.id, "aria-haspopup": "dialog", "aria-expanded": pop?.shift.id === s.id },
      parent ? `Override ${s.name} covers ${parent.name}, ${range}` : `${s.name}, ${range}`);
  };
  const greys = (list: ShiftOut[], row: number) => list.flatMap(s => covered(rota, s).map(c => { const p = place(c.start.getTime(), c.end.getTime()); return p && <span key={`${s.id}-${c.start.getTime()}`} className={css.grey} style={{ left: `${p.left}%`, width: `${p.width}%`, top: row * ROW + 6 }} />; }));
  const gapFill = (a: Date, b: Date) => !needs && setDrawer({ editing: null, prefill: { from: stamp(a, zone), to: stamp(new Date(Math.min(b.getTime(), a.getTime() + 7 * DAY)), zone) } }); // a gap with no later shift fills one week
  const roleLane = (rows: { top: ShiftOut[]; base: ShiftOut[] }, withGaps: boolean) => {
    const baseRow = rows.top.length ? 1 : 0;
    return (
      <div className={css.trk} style={{ minHeight: (baseRow + 1) * ROW + 6 }}>
        {greys(rows.base, baseRow)}
        {rows.base.map(s => shiftBar(s, baseRow))}
        {rows.top.map(s => shiftBar(s, 0))}
        {withGaps && holes.map(g => (isOpen(g)
          ? bar(`gap-${g.start.getTime()}`, css.unplanned, baseRow, g.start.getTime(), g.end.getTime(), `Not planned from ${when(g.start, zone)}. Add a shift.`, <>Not planned</>, <>-</>, () => gapFill(g.start, g.end))
          : bar(`gap-${g.start.getTime()}`, css.gap, baseRow, g.start.getTime(), g.end.getTime(), `No Primary from ${when(g.start, zone)} to ${gapEnd(g)}. Add a shift.`, <>No Primary<small>{lengthText(g.end.getTime() - g.start.getTime())}</small></>, <>!</>, () => gapFill(g.start, g.end))))}
      </div>
    );
  };
  // Freezes and maintenance lie in lanes, never over each other; past three lanes "+N more" opens the rest.
  const [allLanes, setAllLanes] = useState(false);
  const winBars = [
    ...maint.map(w => ({ w, from: ms(w.starts_at), to: ms(w.ends_at) })),
    ...freezes.map(w => ({ w, from: dayStart(w.start_date), to: dayStart(addDays(w.end_date, 1)) })),
  ].sort((x, y) => x.from - y.from || y.to - x.to);
  // A bar too short to hold its name keeps room for the name beside it, so two names never print over each other.
  const winRows = packRows(winBars.map(x => ({ from: x.from, to: Math.max(x.to, x.from + (hi - lo) * 0.3) })));
  const WIN_LANES = 3;
  const hiddenWins = winBars.filter((_, i) => winRows[i] >= WIN_LANES).length;
  const winLanes = Math.max(1, Math.min(allLanes ? 99 : WIN_LANES, winRows.length ? Math.max(...winRows) + 1 : 1));

  // The popover sits under the bar (or the list row) it opened from and takes focus.
  const popRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<CSSProperties>({});
  useLayoutEffect(() => {
    if (!pop) return;
    const el = document.querySelector<HTMLElement>(`[data-shift-id="${pop.shift.id}"]`) ?? pop.from;
    const r = el?.getBoundingClientRect();
    if (!r) return;
    const left = Math.max(12, Math.min(r.left > window.innerWidth * 0.6 ? r.right - 352 : r.left, window.innerWidth - 364));
    const ax = `${Math.max(20, Math.min(r.left + Math.min(r.width, 160) / 2 - left, 332))}px`; // the arrow points at the bar
    // Under the bar unless that would cover a PTO bar (or there is no room): then above it.
    const h = popRef.current?.offsetHeight ?? 220;
    const covers = [...document.querySelectorAll<HTMLElement>("[data-pto]")].some(x => { const q = x.getBoundingClientRect(); return q.bottom > r.bottom + 10 && q.top < r.bottom + 10 + h && q.right > left && q.left < left + 352; });
    const above = window.innerHeight - r.bottom < 220 || (covers && r.top > h + 20);
    setPos(above ? { left, bottom: window.innerHeight - r.top + 10, "--ax": ax, "--side": "above" } as CSSProperties : { left, top: r.bottom + 10, "--ax": ax, "--side": "below" } as CSSProperties);
    if (!popRef.current?.contains(document.activeElement)) popRef.current?.focus({ preventScroll: true });
  }, [pop, pane, first, mode]);
  useEffect(() => {
    if (!pop) return;
    const out = (e: MouseEvent) => { const el = e.target as HTMLElement; if (!popRef.current?.contains(el) && !el.closest?.(`[data-shift-id="${pop.shift.id}"]`) && el !== pop.from) setPop(null); };
    document.addEventListener("mousedown", out);
    return () => document.removeEventListener("mousedown", out);
  }, [pop]);
  const popKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };

  const coming = [
    ...rota.filter(s => ms(s.ends_at) > t).map(s => ({ at: ms(s.starts_at), shift: s as ShiftOut | null, a: new Date(s.starts_at), b: new Date(s.ends_at) })),
    ...soonGaps.map(g => ({ at: g.start.getTime(), shift: null, a: g.start, b: g.end })),
  ].sort((x, y) => x.at - y.at);
  const upcomingWindows = windows.filter(w => (isFreezeWin(w) ? w.end_date >= today : ms(w.ends_at) > t)).sort((a, b) => (isFreezeWin(a) ? a.start_date : dayOf(new Date(a.starts_at), zone)).localeCompare(isFreezeWin(b) ? b.start_date : dayOf(new Date(b.starts_at), zone)));
  const winRange = (w: WindowOut) => (isFreezeWin(w) ? `${dayText(w.start_date)} to ${dayText(w.end_date)}` : `${when(w.starts_at, zone)} to ${when(w.ends_at, zone)}`);

  const nowCard = (title: string, cur: typeof p1, wide: boolean) => {
    const who = cur && person(cur.shift.person_id);
    const parent = cur?.shift.override_of ? rota.find(x => x.id === cur.shift.override_of) : undefined;
    return (
      <div className={`${css.nc} ${cur && wide ? css.live : ""}`}>
        <span className={css.k}>{title}</span>
        {cur ? (
          <>
            <div className={css.who}>
              <Avatar id={cur.shift.person_id} name={cur.name} size={wide ? 38 : 32} />
              <div>
                <span className={styles.row}><b>{cur.name}</b>{parent && <span className="okx-badge okx-badge--info">Override</span>}</span>
                <span className={css.muted} style={{ fontSize: 12.5 }}>{parent ? `Covering for ${parent.name} until ${wkTime(cur.until, zone)}` : `until ${when(cur.until, zone)}`}</span>
              </div>
            </div>
            {wide && who && (who.phone || who.pager) && (
              <div className={css.contact}>
                {who.phone && <Copy text={who.phone} label={`Copy phone of ${who.name}`} show />}
                {who.pager && <Copy text={who.pager} label={`Copy pager of ${who.name}`} show />}
              </div>
            )}
          </>
        ) : <div className={css.who}><b>{loading ? "Loading..." : "Nobody"}</b></div>}
      </div>
    );
  };

  const shift = pop?.shift;
  const sp = shift && person(shift.person_id);
  const parent = shift?.override_of ? rota.find(x => x.id === shift.override_of) : undefined;

  return (
    <div className={css.page} onScroll={() => pop && setPop(null)}>
      <div className={`${styles.toolbar} ${css.tbar}`}>
        <h2>On call</h2>
        <div className={styles.seg} role="group" aria-label="Days shown">
          {(["week", "16", "quarter"] as Mode[]).map(m => <button key={m} type="button" aria-pressed={mode === m} onClick={() => { setMode(m); setOffset(0); }}>{m === "week" ? "Week" : m === "16" ? "16 days" : "Quarter"}</button>)}
        </div>
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Earlier" title="Earlier" onClick={() => setOffset(o => o - (mode === "quarter" ? 28 : 7))}>‹</button>
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Later" title="Later" onClick={() => setOffset(o => o + (mode === "quarter" ? 28 : 7))}>›</button>
        <span className={styles.range} aria-live="polite">{dayText(first)} to {dayText(last)} {last.slice(0, 4)}</span>
        <button type="button" className={styles.btn} onClick={() => setOffset(0)}>Today</button>
        <div className={css.grp}>
          <span className={css.chip}>Handover {handover}</span>
          <button type="button" className={`${styles.btn} ${css.people}`} onClick={onPeople}>People and PTO</button>
          <button type="button" className={`${styles.btn} ${styles.btnPrimary} ${css.addShift}`} disabled={!!needs} title={needs ?? undefined} onClick={() => setDrawer({ editing: null })}>Add shift</button>
        </div>
      </div>

      <div className={css.now}>
        {nowCard("On call now, Primary", p1, true)}
        {nowCard("On call now, Secondary", p2, false)}
        <div className={css.nc}>
          <span className={css.k}>Next handover</span>
          {nextAt ? (
            <>
              <b style={{ fontSize: 16 }}>{when(nextAt, zone)}</b>
              <span className={css.muted} style={{ fontSize: 12.5 }}>in {lengthText(nextAt.getTime() - t)}, {nextWho ? `${nextWho.name} takes Primary` : "nobody takes Primary"}</span>
            </>
          ) : <span className={css.muted}>{loading ? "Loading..." : "No shift planned."}</span>}
        </div>
      </div>

      <div className={css.alerts2}>
        {truncated && (
          <div className={styles.alert} data-tone="warn" role="alert"><div><b>The list is cut</b>Only the first 2000 shifts are shown. Narrow the date range.</div></div>
        )}
        {soonGap && (
          <div className={styles.alert} data-tone="bad" role="alert">
            <div><b>No Primary on call</b>{gapRange(soonGap)}</div>
            <button type="button" className={styles.btn} disabled={!!needs} title={needs ?? undefined} onClick={() => gapFill(soonGap.start, soonGap.end)}>Add shift</button>
          </div>
        )}
        {clashes[0] && (
          <div className={styles.alert} data-tone="warn" role="alert">
            <div><b>You are on call during your PTO.</b>{overlapList(clashes.map(c => ({ role: c.shift.role, start: c.start, end: c.end })), zone)} {clashes.length === 1 ? "overlaps" : "overlap"} your {clashes.every(c => c.pto.id === clashes[0].pto.id) ? `${PTO_NAMES[clashes[0].pto.kind].toLowerCase()} from ${dayText(clashes[0].pto.start_date)} to ${dayText(clashes[0].pto.end_date)}` : "days off"}.</div>
            <button type="button" className={styles.btn} onClick={() => { move(dayOf(clashes[0].start, zone)); open(clashes[0].shift, null); }}>Review</button>
          </div>
        )}
        {error && !pop && <p className={styles.err} role="alert">{error}</p>}
      </div>

      <div className={css.body}>
        <div className={`${css.panel}`}>
          <div className={css.tl} data-mode={mode} role="group" aria-label="On call timeline">
            <div className={css.tlIn}>
              {(() => {
                const oFirst = weekStart(first), oLo = dayStart(oFirst), oHi = dayStart(addDays(oFirst, Math.ceil((n + 14) / 7) * 7));
                const mini = (a: number, b: number, top: number, bg: string, key: string, cls?: string) => (b <= oLo || a >= oHi ? null : <i key={key} className={cls} style={{ left: `${pct(a, oLo, oHi)}%`, width: `${pct(b, oLo, oHi) - pct(a, oLo, oHi)}%`, top, background: bg }} />);
                // shortcut: the overview only shows where the view sits, it can't be dragged; make it a scrubber if people ask.
                return (
                  <div className={css.ov2}>
                    <span className={css.lab}>Overview<small>{dayText(oFirst)} to {dayText(addDays(oFirst, Math.ceil((n + 14) / 7) * 7 - 1))}</small></span>
                    <div className={css.ovMap} aria-hidden="true">
                      {segments(rota, "primary", new Date(oLo), new Date(oHi)).map(s => mini(s.start.getTime(), s.end.getTime(), 4, s.shift.override_of ? "var(--okx-cyan)" : "var(--okx-green)", `p${s.start.getTime()}`))}
                      {allGaps.filter(g => !isOpen(g)).map(g => mini(g.start.getTime(), g.end.getTime(), 4, "var(--okx-danger)", `g${g.start.getTime()}`))}
                      {segments(rota, "secondary", new Date(oLo), new Date(oHi)).map(s => mini(s.start.getTime(), s.end.getTime(), 12, "color-mix(in srgb, var(--okx-green) 50%, transparent)", `s${s.start.getTime()}`))}
                      {windows.map(w => (isFreezeWin(w) ? mini(dayStart(w.start_date), dayStart(addDays(w.end_date, 1)), 20, "var(--okx-warning)", w.id) : mini(ms(w.starts_at), ms(w.ends_at), 20, "var(--okx-warning)", w.id)))}
                      {pto.map(p => mini(dayStart(p.start_date), dayStart(addDays(p.end_date, 1)), 28, "var(--pto)", p.id, ptoTone(p.kind)))}
                      <span className={css.ovBox} style={{ left: `${pct(lo, oLo, oHi)}%`, width: `${pct(hi, oLo, oHi) - pct(lo, oLo, oHi)}%` }} />
                    </div>
                  </div>
                );
              })()}
              <div className={`${css.tlrow} ${css.days}`} aria-hidden="true">
                <span />
                <div style={{ display: "grid", gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))` }}>
                  {days.map(d => {
                    const label = mode !== "quarter" || weekdayIndex(d) === 0;
                    return <span key={d} data-today={d === today}>{label && <>{new Date(`${d}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" })}<b>{Number(d.slice(8))}</b></>}</span>;
                  })}
                </div>
              </div>
              <div style={{ position: "relative" }}>
                <div className={css.tlrow}><span className={css.lab}>Primary{told && <small>told first</small>}</span>{roleLane(primary, true)}</div>
                <div className={css.tlrow}><span className={css.lab}>Secondary{told && <small>told next</small>}</span>{roleLane(secondary, false)}</div>
                <div className={css.tlrow}>
                  <span className={css.lab}>Freezes and maintenance</span>
                  <div className={css.trk} style={{ minHeight: winLanes * ROW + 6 + (hiddenWins ? 24 : 0) }}>
                    {winBars.map(({ w, from, to }, i) => (winRows[i] >= WIN_LANES && !allLanes ? null : isFreezeWin(w)
                      ? bar(w.id, w.kind === "code_freeze" ? css.cf : css.mf, winRows[i], from, to, `${KIND_NAMES[w.kind]}: ${w.title}, ${winRange(w)}`,
                        <><b>{w.title}</b><small>{KIND_NAMES[w.kind]}, {winRange(w)}</small></>, <b>F</b>, () => onWindow(w), {}, `${w.title}, ${KIND_NAMES[w.kind]}`)
                      : bar(w.id, css.win, winRows[i], from, to, `${KIND_NAMES[w.kind]}: ${w.title}, ${winRange(w)}`,
                        <><b>{w.title}</b><small>{KIND_NAMES[w.kind]}, {wkTime(w.starts_at, zone)} to {wkTime(w.ends_at, zone)}</small></>, <b>W</b>, () => onWindow(w), {}, `${w.title}, ${KIND_NAMES[w.kind]}, ${wkTime(w.starts_at, zone)} to ${wkTime(w.ends_at, zone)}`)))}
                    {hiddenWins > 0 && <button type="button" className={css.moreWins} aria-expanded={allLanes} onClick={() => setAllLanes(v => !v)}>{allLanes ? "Fewer" : `+${hiddenWins} more`}<span className={styles.sr}>{allLanes ? " freezes and maintenance" : " freezes and maintenance not shown"}</span></button>}
                  </div>
                </div>
                <div className={css.tlrow}>
                  <span className={css.lab}>PTO<small>Yours only</small></span>
                  <div className={css.trk} style={{ minHeight: ROW + 6 }}>
                    {offs.map(p => bar(p.id, `${css.pto} ${ptoTone(p.kind)} ${clashes.some(c => c.pto.id === p.id) ? css.warnout : ""}`, 0, dayStart(p.start_date), dayStart(addDays(p.end_date, 1)), `${PTO_NAMES[p.kind]}, ${dayText(p.start_date)} to ${dayText(p.end_date)}. Open People and PTO.`,
                      <><b>{PTO_NAMES[p.kind]}</b><small>{dayText(p.start_date)} to {dayText(p.end_date)}, {workdays(p.start_date, p.end_date)} days</small></>, <b>{PTO_NAMES[p.kind][0]}</b>, onPeople, { "data-pto": "1" }, PTO_NAMES[p.kind]))}
                  </div>
                </div>
                <div className={css.layer} aria-hidden="true">
                  {days.map(d => (weekdayIndex(d) >= 5 ? <span key={d} className={css.shade} style={{ left: `${pct(dayStart(d))}%`, width: `${pct(dayStart(addDays(d, 1))) - pct(dayStart(d))}%` }} /> : null))}
                  {t > lo && <span className={css.past} style={{ width: `${pct(t)}%` }} />}
                  {t > lo && t < hi && <span className={css.nowline} style={{ left: `${pct(t)}%` }} />}
                </div>
              </div>
            </div>
          </div>
          <div className={css.legend}>
            <span><i className={`${css.bar} ${css.p}`} />Primary</span>
            <span><i className={`${css.bar} ${css.s}`} />Secondary (backup)</span>
            <span><i className={`${css.bar} ${css.ov}`} />Override</span>
            <span><i className={`${css.bar} ${css.gap}`} />Gap, no Primary</span>
            <span><i className={`${css.bar} ${css.win}`} />Maintenance window</span>
            <span><i className={`${css.bar} ${css.cf}`} />Code freeze, no deploys</span>
            <span><i className={`${css.bar} ${css.mf}`} />Maintenance freeze, no planned maintenance</span>
            {(["vacation", "national", "sick", "other"] as const).map(k => <span key={k} className={ptoTone(k)}><i className={`${css.bar} ${css.pto}`} />{PTO_NAMES[k]} (me)</span>)}
          </div>
        </div>

        <div className={css.col}>
          <section className={`${css.panel} ${css.sec}`} aria-labelledby="oc-coming">
            <div className={css.head}><h3 id="oc-coming">Coming up</h3>{coming.length > 6 && <button type="button" className={`${styles.btn} ${styles.btnGhost}`} onClick={() => setFull(f => !f)}>{full ? "Fewer" : "Full list"}</button>}</div>
            <div className={css.list}>
              {(full ? coming : coming.slice(0, 6)).map(c => c.shift ? (
                <button key={c.shift.id} type="button" className={css.rowBtn} aria-haspopup="dialog" onClick={e => open(c.shift!, e.currentTarget)}>
                  <Avatar id={c.shift.person_id} name={c.shift.name} size={28} />
                  <div><b>{c.shift.name}, {ROLE_NAMES[c.shift.role]}</b><small>{when(c.a, zone)} to {when(c.b, zone)}</small></div>
                  <span className={styles.row}>{c.shift.override_of && <span className="okx-badge okx-badge--info">Override</span>}{me && c.shift.person_id === me.id && <span className="okx-badge okx-badge--plain">Me</span>}</span>
                </button>
              ) : (
                <button key={`gap-${c.at}`} type="button" className={css.rowBtn} disabled={!!needs} title={needs ?? undefined} onClick={() => gapFill(c.a, c.b)} aria-label={`No Primary ${gapRange({ start: c.a, end: c.b })}. Add a shift.`}>
                  <span className={css.dot} style={{ background: "var(--okx-danger)" }} />
                  <div><b>No Primary</b><small>{gapRange({ start: c.a, end: c.b })}</small></div>
                  <span className="okx-badge okx-badge--danger">Gap</span>
                </button>
              ))}
              {coming.length === 0 && <p className={styles.hint} style={{ margin: 0 }} aria-busy={loading || undefined}>{loading ? "Loading the rota..." : "No shifts coming up. Add one to start the rota."}</p>}
            </div>
          </section>

          <section className={`${css.panel} ${css.sec}`} aria-labelledby="oc-windows">
            <div className={css.head}><h3 id="oc-windows">Freezes and maintenance</h3><button type="button" className={styles.btn} aria-label="Add freeze or window" aria-expanded={adding} disabled={!!needs} title={needs ?? undefined} onClick={() => setAdding(a => !a)}>Add</button></div>
            {adding && (
              <div className={styles.row} style={{ flexWrap: "wrap" }}>
                {(Object.keys(KIND_NAMES) as WindowKind[]).map(k => <button key={k} type="button" className={styles.btn} onClick={() => { setAdding(false); onNewWindow(k); }}>{KIND_NAMES[k]}</button>)}
              </div>
            )}
            <div className={css.list}>
              {upcomingWindows.map(w => (
                <button key={w.id} type="button" className={css.rowBtn} onClick={() => onWindow(w)}>
                  <span className={css.dot} style={{ background: "var(--okx-warning)" }} />
                  <div><b>{w.title}</b><small>{winRange(w)}</small></div>
                  <span className={`okx-badge ${KIND_TONE[w.kind]}`}>{KIND_NAMES[w.kind]}</span>
                </button>
              ))}
              {upcomingWindows.length === 0 && <p className={styles.hint} style={{ margin: 0 }} aria-busy={loading || undefined}>{loading ? "Loading..." : "No windows or freezes planned."}</p>}
            </div>
          </section>

          <section className={`${css.panel} ${css.sec}`} aria-labelledby="oc-handover">
            <h3 id="oc-handover"><label htmlFor="oc-handover-time">Handover time</label></h3>
            <DateField id="oc-handover-time" mode="time" zone={zone} value={handover} onChange={v => { if (v && settings && v !== settings.handover) void run(() => putOncallSettings({ handover: v })); }} />
            <p className={styles.hint} style={{ margin: 0 }}>One day runs from handover to handover, so it is 24 h, not two full days. A new handover time is used for shifts you add from now on. Shifts already planned keep their times.</p>
          </section>
        </div>
      </div>

      {pop && shift && (
        <div ref={popRef} className={css.pop} style={pos} role="dialog" aria-label={`Shift of ${shift.name}`} tabIndex={-1} data-side={(pos as Record<string, string>)["--side"]} onKeyDown={popKey}
          onBlur={e => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node)) setPop(null); }}>
          {pane === "details" && (
            <>
              <div className={css.ph}>
                <Avatar id={shift.person_id} name={shift.name} size={36} />
                <div><b>{shift.name}</b><span className={css.faint} style={{ fontSize: 12.5 }}>{sp?.role || (shift.person_id ? "" : "No longer on the people list")}</span></div>
                <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon} ${css.closeBtn}`} aria-label="Close" onClick={close}>×</button>
              </div>
              <dl>
                <dt>Role</dt><dd><span className={`okx-badge ${shift.role === "primary" ? "okx-badge--success" : "okx-badge--plain"}`}>{ROLE_NAMES[shift.role]}</span>{parent && <><span className="okx-badge okx-badge--info">Override</span><span className={css.muted}>covers {parent.name}</span></>}</dd>
                <dt>From</dt><dd>{when(shift.starts_at, zone)}</dd>
                <dt>To</dt><dd>{when(shift.ends_at, zone)} <span className={css.faint}>{lengthText(ms(shift.ends_at) - ms(shift.starts_at))}</span></dd>
                {sp?.email || sp?.phone || sp?.pager
                  ? (["email", "phone", "pager"] as const).filter(k => sp?.[k]).map(k => (
                    <ContactRow key={k} name={k === "email" ? "Email" : k === "phone" ? "Phone" : "Pager"} value={sp?.[k] ?? ""} who={shift.name} />
                  ))
                  : null}
              </dl>
              {!(sp?.email || sp?.phone || sp?.pager) && <p className={css.noContact}>No contact details yet. Add them in People and PTO.</p>}
              {error && <p className={styles.err} role="alert">{error}</p>}
              <div className={css.pa}>
                {!shift.override_of && <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={!!needs} title={needs ?? undefined} onClick={() => { setPane("override"); setError(null); }}>Override this shift</button>}
                <button type="button" className={styles.btn} disabled={!!needs} title={needs ?? undefined} onClick={() => { setDrawer({ editing: shift }); setPop(null); }}>Edit</button>
                <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={!!needs} title={needs ?? undefined} onClick={() => setPane("remove")}>Remove</button>
              </div>
            </>
          )}
          {pane === "remove" && (
            <div className={styles.dialog} role="alertdialog" aria-label="Remove shift" style={{ border: 0, padding: 0, background: "transparent" }}>
              <span>Remove the shift of {shift.name} from {when(shift.starts_at, zone)}?{rota.some(s => s.override_of === shift.id) ? " Its overrides go too." : ""}</span>
              {error && <p className={styles.err} role="alert">{error}</p>}
              <div className={styles.row}>
                <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => void run(() => removeShift(shift.id))}>Yes, remove shift</button>
                <button type="button" className={styles.btn} autoFocus onClick={() => setPane("details")}>Keep shift</button>
              </div>
            </div>
          )}
          {pane === "override" && <Override shift={shift} people={people} zone={zone} now={now} onPeople={() => { setPop(null); intent.addPerson = true; onPeople(); }} onBack={() => setPane("details")} onDone={(made, text) => { setFresh(made); setSaid(text); setPane("done"); onChanged(); }} />}
          {pane === "done" && (
            <div className={css.col} style={{ gap: 12 }}>
              <div className={styles.alert} data-tone="ok" role="status"><div><b>Override added.</b>{said}</div></div>
              <div className={css.pa}><button type="button" className={`${styles.btn} ${styles.btnPrimary}`} autoFocus onClick={close}>Done</button></div>
            </div>
          )}
        </div>
      )}

      {drawer && (
        <ShiftDrawer people={people} rota={rota} pto={away} windows={windows} handover={handover} zone={zone} now={now} editing={drawer.editing} prefill={drawer.prefill}
          onPeople={() => { setDrawer(null); onPeople(); }} onClose={() => setDrawer(null)} onSaved={() => { setDrawer(null); onChanged(); }} onRefresh={onChanged} />
      )}
    </div>
  );
}

function ContactRow({ name, value, who }: { name: string; value: string; who: string }) {
  return <><dt>{name}</dt><dd>{value ? <Copy text={value} label={`Copy ${name.toLowerCase()} of ${who}`} show /> : <span className={css.faint}>Not set</span>}</dd></>;
}

/** Someone covers part of a shift. The original stays, greyed where the override counts. */
function Override({ shift, people, zone, now, onPeople, onBack, onDone }: { shift: ShiftOut; people: PersonOut[]; zone: string; now: Date; onPeople(): void; onBack(): void; onDone(made: ShiftOut[], text: string): void }) {
  const slot = nextSlot(now, zone);
  const soon = `${slot.day}T${slot.time}`;
  const start = stamp(shift.starts_at, zone);
  const [who, setWho] = useState<string | null>(null);
  const [from, setFrom] = useState(soon > start && soon < stamp(shift.ends_at, zone) ? soon : start);
  const [to, setTo] = useState(stamp(shift.ends_at, zone));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false); // a second click while the first is still on its way makes no second override
  const cover = people.find(p => p.id === who);
  const others = people.filter(p => p.id !== shift.person_id);
  const a = valid(from) ? instant(from, zone) : null, b = valid(to) ? instant(to, zone) : null;
  const ok = !!a && !!b && a < b;
  const inside = ok && a.getTime() >= ms(shift.starts_at) && b.getTime() <= ms(shift.ends_at);
  const add = async () => {
    if (!cover) return setError("Pick who covers.");
    if (!ok) return setError("The end must be after the start.");
    if (!inside) return setError("An override must fit inside the shift it covers.");
    if (busy) return;
    setBusy(true);
    try {
      const made = await addShifts({ person_ids: [cover.id], role: shift.role, override_of: shift.id, starts_at: a.toISOString(), ends_at: b.toISOString(), repeat: null });
      onDone(Array.isArray(made) ? made : [], `${cover.name} covers ${wkTime(a, zone)} to ${wkTime(b, zone)}.`);
    } catch (err) { setError(failure(err)); } finally { setBusy(false); }
  };
  return (
    <form className={css.col} style={{ gap: 12 }} onSubmit={e => { e.preventDefault(); void add(); }}>
      <b style={{ fontSize: 15 }}>Override this shift</b>
      <p className={styles.hint} style={{ margin: 0 }}>{shift.name}, {ROLE_NAMES[shift.role]}, {when(shift.starts_at, zone)} to {when(shift.ends_at, zone)}. The original stays visible, greyed where someone else covers.</p>
      <div className={styles.field} role="group" aria-labelledby="ov-who">
        <span id="ov-who">Who covers</span>
        <div className={css.tiles}>
          {others.map(p => (
            <button key={p.id} type="button" className={css.tile} aria-pressed={who === p.id} onClick={() => { setWho(p.id); setError(null); }}>
              <Avatar id={p.id} name={p.name} size={24} /><span><b>{p.name}</b>{p.role && <small>{p.role}</small>}</span>
            </button>
          ))}
        </div>
        {others.length === 0 && <span className={styles.hint}>Nobody else can cover yet. <button type="button" className={`${styles.btn} ${styles.btnGhost}`} style={{ height: 24, padding: "0 6px" }} onClick={onPeople}>Add a person</button></span>}
      </div>
      {/* One column: two date and time fields do not fit side by side in the popover. */}
      <div className={styles.split} style={{ gridTemplateColumns: "minmax(0, 1fr)" }}>
        <div className={styles.field}><label htmlFor="ov-from">From</label><DateField id="ov-from" mode="datetime" zone={zone} value={from} onChange={v => { setFrom(v); setError(null); }} /></div>
        <div className={styles.field}><label htmlFor="ov-to">To</label><DateField id="ov-to" mode="datetime" zone={zone} value={to} onChange={v => { setTo(v); setError(null); }} partner={from} /></div>
      </div>
      {cover && inside && (
        <div className={styles.alert} data-tone="ok" role="status">
          <div>{cover.name} covers {wkTime(a, zone)} to {wkTime(b, zone)}.{b.getTime() < ms(shift.ends_at) ? ` ${shift.name.split(/\s+/)[0]} is back at ${wkTime(b, zone)}.` : ""}</div>
        </div>
      )}
      {error && <p className={styles.err} role="alert">{error}</p>}
      <div className={css.pa}>
        <button type="button" className={styles.btn} onClick={onBack}>Back</button>
        <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy}>Add override</button>
      </div>
    </form>
  );
}
