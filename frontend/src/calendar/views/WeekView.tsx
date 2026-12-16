import { useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import styles from "../Calendar.module.css";
import { clocksOf, layoutLanes, MIN_BLOCK, MIN_MINUTES, snapDelta, snapResize, snapResizeStart, zonedParts, type Placed, type Resize } from "../time";
import type { EventOut, WindowOut } from "../api/types";
import { AllDayCell, dayItems, EventChip, rotaSegments, WindowChip, weekdayIndex, type ViewData } from "./items";

const HOUR = 52;
const LINE = 15;
const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const dayName = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

type Block = { part: Placed } & ({ event: EventOut; w?: undefined } | { w: WindowOut; event?: undefined });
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
  const scroller = useRef<HTMLDivElement>(null);
  // The day starts at 08:00 on screen; the hours before it are a scroll up.
  useEffect(() => { if (scroller.current) scroller.current.scrollTop = 8 * HOUR - 10; }, []);
  const bands = rotaSegments(d, days);
  const slot = (day: string, e: { target: EventTarget; currentTarget: HTMLElement; clientY: number }) => {
    if (e.target !== e.currentTarget || !d.onSlot) return;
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
          {bands.length > 0 && (
            <div className={styles.bandRow}>
              <span className={styles.rowLab}>On call</span>
              {bands.map(b => <div key={b.from} className={`${styles.band} ${b.cover ? styles.bandCover : styles.bandOn}`} style={{ gridColumn: `${b.from + 2} / span ${b.span}` }} title={`On call: ${b.who}`}>{b.who}</div>)}
            </div>
          )}
          <div className={styles.allDay}>
            <span className={styles.rowLab}>All day</span>
            {days.map((day, i) => <div key={day}>{items[i].allDay.length + items[i].tasks.length + items[i].freezes.length + items[i].pto.length > 0 && <span className={styles.adLab} aria-hidden="true">{dayName(day)}</span>}<AllDayCell d={d} items={items[i]} grid /></div>)}
          </div>
        </div>
        <div className={styles.hours}>
          <div className={styles.hourLabels}>{Array.from({ length: 24 }, (_, h) => <span key={h}>{h === 0 ? "" : `${two(h)}:00`}</span>)}</div>
          {days.map((day, i) => {
            const blocks: Block[] = [...items[i].timed.map(({ event, part }) => ({ event, part })), ...items[i].maint.map(({ w, part }) => ({ w, part }))];
            const lanes = layoutLanes(blocks.map(b => b.part));
            return (
              <div key={day} className={styles.col} role="group" aria-label={`Events on ${dayName(day)}`} onClick={e => slot(day, e)}>
                {blocks.map((b, k) => {
                  const px = (Math.max(b.part.height, MIN_BLOCK) / 60) * HOUR;
                  const moving = b.event && drag?.key === b.event.key ? drag : null;
                  const endsHere = !!b.event && b.part.top + b.part.height < 1440;
                  const startsHere = !!b.event && b.part.top > 0;
                  const dy = moving?.resize === "start" ? (moving.minutes / 60) * HOUR : 0;
                  const height = moving?.resize === "start" ? Math.max(px - dy, (MIN_MINUTES / 60) * HOUR) : moving?.resize ? Math.max(px + (moving.minutes / 60) * HOUR, (MIN_MINUTES / 60) * HOUR) : px;
                  const lift = moving && !moving.resize ? `translate(${moving.days * moving.width}px, ${(moving.minutes / 60) * HOUR}px)` : undefined;
                  const movable = !!b.event && !!d.onShift && d.writable[b.event.calendar] === true && !b.event.guests?.length;
                  return (
                    <div key={b.event?.key ?? b.w?.id} className={styles.lane} data-dragging={moving ? true : undefined}
                      style={{ top: (b.part.top / 60) * HOUR + dy, height, "--lines": Math.max(1, Math.floor((height - 6) / LINE)), transform: lift, left: `calc(${(lanes[k].lane / lanes[k].lanes) * 100}% + 2px)`, width: `calc(${100 / lanes[k].lanes}% - 4px)` } as CSSProperties}
                      onPointerDown={b.event ? e => down(e, b.event!, i, false) : undefined} onPointerMove={b.event ? move : undefined} onPointerUp={b.event ? up : undefined} onPointerCancel={b.event ? cancel : undefined} onLostPointerCapture={b.event ? cancel : undefined}
                      onPointerLeave={b.event ? e => { if (gesture.current && e.buttons === 1) e.currentTarget.setPointerCapture?.(e.pointerId); } : undefined}
                      onClickCapture={e => { if (suppress.current) { e.stopPropagation(); e.preventDefault(); } }}>
                      {b.event ? <EventChip d={d} e={b.event} timed keys="grid" /> : <WindowChip d={d} w={b.w} at={b.part.top} />}
                      {movable && startsHere && <div className={`${styles.handle} ${styles.handleTop}`} title="Drag the top edge to change the start" aria-hidden="true" onPointerDown={e => { e.stopPropagation(); e.currentTarget.parentElement!.setPointerCapture?.(e.pointerId); down(e, b.event!, i, "start"); }} />}
                      {movable && endsHere && <div className={styles.handle} title="Drag the bottom edge to change the end" aria-hidden="true" onPointerDown={e => { e.stopPropagation(); e.currentTarget.parentElement!.setPointerCapture?.(e.pointerId); down(e, b.event!, i, true); }} />}
                    </div>
                  );
                })}
                {day === d.today && <div className={styles.now} style={{ top: ((now.h * 60 + now.min) / 60) * HOUR }} aria-hidden="true" />}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
