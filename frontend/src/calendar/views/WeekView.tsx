import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import styles from "../Calendar.module.css";
import { clocksOf, layoutLanes, MIN_BLOCK, MIN_MINUTES, snapDelta, snapResize, snapResizeStart, zonedParts, type Placed, type Resize } from "../time";
import type { EventOut } from "../api/types";
import { BusyDay } from "../busy/BusyBlocks";
import { AllDayCell, dayItems, EventChip, weekdayIndex, type ViewData } from "./items";
import WeekStrip from "./WeekStrip";
import { useNarrow } from "../useNarrow";

/** The narrowest a block may be drawn: a column that cannot give two lanes this wide shows one. */
const LANE_MIN = 48;
/** Width kept at the right edge of a group for its "more" button. */
const MORE_W = 30;

const HOUR = 52;
const LINE = 15;
const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const dayName = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

type Block = { part: Placed; event: EventOut };
const two = (n: number) => String(n).padStart(2, "0");

interface Drag { key: string; days: number; minutes: number; resize: Resize; width: number }
interface Gesture { event: EventOut; index: number; x: number; y: number; width: number; resize: Resize; moved: boolean; days: number; minutes: number; clocks: { start: number; end: number }; top: number; cx: number; cy: number }

/** A week (seven days) or a single day. */
export default function WeekView({ d, days }: { d: ViewData; days: string[] }) {
  // Placed once per change of data, not on every pointer move of a drag.
  const items = useMemo(() => days.map((day, i) => dayItems(d, day, i === 0)), [d, days]);
  const now = zonedParts(d.now, d.zone);
  const [drag, setDrag] = useState<Drag | null>(null);
  const gesture = useRef<Gesture | null>(null);
  const suppress = useRef(false);
  // A press that began on an event never makes a new one, even when it ends on the empty grid (a read-only event cannot be dragged).
  const pressOnGrid = useRef(true);
  const scroller = useRef<HTMLDivElement>(null);
  const hoursEl = useRef<HTMLDivElement>(null);
  const phone = useNarrow();
  // How many lanes a day column can hold, from its measured width.
  const [laneMax, setLaneMax] = useState(2);
  useLayoutEffect(() => {
    const el = hoursEl.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const fit = () => setLaneMax(Math.max(1, Math.min(days.length === 1 ? 4 : 2, Math.floor((el.clientWidth - 56) / days.length / LANE_MIN))));
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [days.length]);
  // The day starts at 08:00 on screen; the hours before it are a scroll up.
  useEffect(() => { if (scroller.current) scroller.current.scrollTop = 8 * HOUR - 10; }, []);
  const slot = (day: string, e: { target: EventTarget; currentTarget: HTMLElement; clientY: number }) => {
    if (e.target !== e.currentTarget || !pressOnGrid.current || !d.onSlot) return;
    const minutes = Math.min(23 * 60 + 30, Math.floor(((e.clientY - e.currentTarget.getBoundingClientRect().top) / HOUR) * 2) * 30);
    d.onSlot(day, `${two(Math.floor(minutes / 60))}:${two(minutes % 60)}`);
  };

  const down = (e: PointerEvent<HTMLElement>, event: EventOut, index: number, resize: Resize) => {
    if (e.button !== 0 || !d.onShift || d.writable[event.calendar] !== true || event.guests?.length) return;
    const col = e.currentTarget.parentElement!;
    gesture.current = { event, index, x: e.clientX, y: e.clientY, width: col.getBoundingClientRect().width, resize, moved: false, days: 0, minutes: 0, clocks: clocksOf(event, d.zone), top: scroller.current?.scrollTop ?? 0, cx: e.clientX, cy: e.clientY };
  };
  // Where the pointer is on the grid, not on the screen: a scroll while dragging moves the grid under it.
  const place = (g: Gesture) => {
    const dx = g.cx - g.x, dy = g.cy - g.y + (scroller.current?.scrollTop ?? 0) - g.top;
    const wanted = g.resize ? 0 : Math.round(dx / g.width);
    const nextDays = Math.max(-g.index, Math.min(days.length - 1 - g.index, wanted));
    // Snapped to the clock's :00 and :30, not to steps from where the event was.
    const delta = (dy / HOUR) * 60;
    const nextMinutes = g.resize === "start" ? snapResizeStart(g.clocks.start, g.clocks.end, delta) : g.resize ? snapResize(g.clocks.start, g.clocks.end, delta) : snapDelta(g.clocks.start, delta);
    if (nextDays === g.days && nextMinutes === g.minutes && drag) return;
    g.days = nextDays;
    g.minutes = nextMinutes;
    setDrag({ key: g.event.key, days: g.days, minutes: g.minutes, resize: g.resize, width: g.width });
  };
  const move = (e: PointerEvent<HTMLElement>) => {
    const g = gesture.current;
    if (!g) return;
    if (e.buttons === 0) return cancel();
    g.cx = e.clientX;
    g.cy = e.clientY;
    if (!g.moved && Math.hypot(g.cx - g.x, g.cy - g.y) < 5) return;
    if (!g.moved) e.currentTarget.setPointerCapture?.(e.pointerId);
    g.moved = true;
    place(g);
  };
  const scrolled = () => { if (gesture.current?.moved) place(gesture.current); };
  const up = (e: PointerEvent<HTMLElement>) => {
    const g = gesture.current;
    // A quick drag can leave the event before any move reaches it: the release point still counts.
    if (g && !g.moved && Math.hypot(e.clientX - g.x, e.clientY - g.y) >= 5) { g.cx = e.clientX; g.cy = e.clientY; g.moved = true; place(g); }
    gesture.current = null;
    setDrag(null);
    if (!g?.moved) return;
    suppress.current = true;
    setTimeout(() => { suppress.current = false; }, 0);
    if (g.days || g.minutes) d.onShift?.(g.event, g.days, g.minutes, g.resize);
  };
  const cancel = () => { gesture.current = null; setDrag(null); };

  return (
    <div className={styles.week} style={{ "--nd": days.length } as CSSProperties}>
      <div className={styles.weekScroll} ref={scroller} onScroll={scrolled}>
        <div className={styles.weekHead}>
          <div className={styles.weekRow}>
            <span />
            {days.map(day => (
              <div key={day} className={styles.dayHead} data-today={day === d.today} aria-label={dayName(day)}>
                <span className={styles.dn}>{NAMES[weekdayIndex(day)]}</span><span className={styles.dn2} aria-hidden="true">{NAMES[weekdayIndex(day)][0]}</span><b>{Number(day.slice(8))}</b>
              </div>
            ))}
          </div>
          <WeekStrip d={d} days={days} items={items} />
          {items.some(it => it.allDay.length + it.tasks.length + it.work.length + it.keys.length + it.pto.length > 0) && (
            <div className={styles.allDay}>
              <span className={styles.rowLab}>All day</span>
              {days.map((day, i) => <div key={day}>{items[i].allDay.length + items[i].tasks.length + items[i].work.length + items[i].keys.length + items[i].pto.length > 0 && <span className={styles.adLab} aria-hidden="true">{dayName(day)}</span>}<AllDayCell d={d} items={items[i]} grid cap={phone ? 2 : undefined} day={day} /></div>)}
            </div>
          )}
        </div>
        <div className={styles.hours} ref={hoursEl}>
          <div className={styles.hourLabels}>{Array.from({ length: 24 }, (_, h) => <span key={h}>{h === 0 ? "" : `${two(h)}:00`}</span>)}</div>
          {days.map((day, i) => {
            const blocks: Block[] = items[i].timed;
            const lanes = layoutLanes(blocks.map(b => b.part), laneMax);
            // Events past the lanes are one chip under their group; it opens the day.
            const more = new Map<number, { n: number; top: number }>();
            lanes.forEach((l, k) => { const m = more.get(l.group) ?? { n: 0, top: Infinity }; m.top = Math.min(m.top, blocks[k].part.top); if (l.hidden) m.n += 1; more.set(l.group, m); });
            return (
              <div key={day} className={styles.col} role="group" aria-label={`Events on ${dayName(day)}`} onPointerDown={e => { pressOnGrid.current = e.target === e.currentTarget; }} onClick={e => slot(day, e)}>
                <BusyDay busy={d.busy} day={day} zone={d.zone} />
                {blocks.map((b, k) => {
                  if (lanes[k].hidden) return null;
                  const px = (Math.max(b.part.height, MIN_BLOCK) / 60) * HOUR;
                  const moving = drag?.key === b.event.key ? drag : null;
                  const endsHere = b.part.top + b.part.height < 1440;
                  const startsHere = b.part.top > 0;
                  const dy = moving?.resize === "start" ? (moving.minutes / 60) * HOUR : 0;
                  const height = moving?.resize === "start" ? Math.max(px - dy, (MIN_MINUTES / 60) * HOUR) : moving?.resize ? Math.max(px + (moving.minutes / 60) * HOUR, (MIN_MINUTES / 60) * HOUR) : px;
                  const lift = moving && !moving.resize ? `translate(${moving.days * moving.width}px, ${(moving.minutes / 60) * HOUR}px)` : undefined;
                  const room = more.get(lanes[k].group)!.n > 0 ? MORE_W : 0;
                  const movable = !!b.event && !!d.onShift && d.writable[b.event.calendar] === true && !b.event.guests?.length;
                  return (
                    <div key={b.event.key} className={styles.lane} data-dragging={moving ? true : undefined}
                      style={{ top: (b.part.top / 60) * HOUR + dy, height, "--lines": Math.max(1, Math.floor((height - 6) / LINE)), transform: lift, left: `calc((100% - ${room}px) * ${lanes[k].lane / lanes[k].lanes} + 2px)`, width: `calc((100% - ${room}px) / ${lanes[k].lanes} - 4px)` } as CSSProperties}
                      onPointerDown={e => down(e, b.event, i, false)} onPointerMove={move} onPointerUp={up} onPointerCancel={cancel} onLostPointerCapture={cancel}
                      onPointerLeave={e => { if (gesture.current && e.buttons === 1) e.currentTarget.setPointerCapture?.(e.pointerId); }}
                      onClickCapture={e => { if (suppress.current) { e.stopPropagation(); e.preventDefault(); } }}>
                      <EventChip d={d} e={b.event} timed keys="grid" part={b.part} />
                      {movable && startsHere && <div className={`${styles.handle} ${styles.handleTop}`} title="Drag the top edge to change the start" aria-hidden="true" onPointerDown={e => { e.stopPropagation(); e.currentTarget.parentElement!.setPointerCapture?.(e.pointerId); down(e, b.event, i, "start"); }} />}
                      {movable && endsHere && <div className={styles.handle} title="Drag the bottom edge to change the end" aria-hidden="true" onPointerDown={e => { e.stopPropagation(); e.currentTarget.parentElement!.setPointerCapture?.(e.pointerId); down(e, b.event, i, true); }} />}
                    </div>
                  );
                })}
                {[...more].filter(([, m]) => m.n > 0).map(([g, m]) => (
                  <button key={`more-${g}`} type="button" className={styles.laneMore} style={{ top: (m.top / 60) * HOUR + 1, width: MORE_W - 4 }} onClick={() => d.onPickDay?.(day)} title={`${m.n} more at this time. Open the day.`} aria-label={`${m.n} more ${m.n === 1 ? "event" : "events"} at this time on ${dayName(day)}. Open the day.`}>+{m.n}</button>
                ))}
                {day === d.today && <div className={styles.now} style={{ top: ((now.h * 60 + now.min) / 60) * HOUR }} aria-hidden="true" />}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
