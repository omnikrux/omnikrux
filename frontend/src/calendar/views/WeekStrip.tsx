import { useState, type CSSProperties } from "react";
import { isFreezeWin } from "../api/kinds";
import type { WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import { packRows } from "../time";
import { rotaSegments, type DayItems, type ViewData } from "./items";

const LINES = 2;
type Tone = "freeze" | "maint" | "on" | "cover" | "bad";
interface Seg { key: string; from: number; span: number; text: string; tone: Tone; win?: WindowOut; lane: number }

const clock = (m: number) => `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

/** Freezes, maintenance and on-call as bars over the days they cover, packed into lines. A list that could not be read says so in its own bar. */
export function stripSegments(d: ViewData, days: string[], items: DayItems[]): Seg[] {
  const runs = new Map<string, Seg>();
  items.forEach((it, i) => {
    const wins: { w: WindowOut; at?: number }[] = [...it.freezes.map(w => ({ w })), ...it.maint.map(({ w, part }) => ({ w, at: part.top }))];
    for (const { w, at } of wins) {
      const last = [...runs.values()].reverse().find(s => s.win?.id === w.id);
      if (last && last.from + last.span === i) { last.span += 1; continue; }
      const what = isFreezeWin(w) ? w.title : `Maintenance${at === undefined ? "" : ` ${clock(at)}`}: ${w.title}`;
      runs.set(`${w.id}-${i}`, { key: `${w.id}-${i}`, from: i, span: 1, text: what, tone: isFreezeWin(w) ? "freeze" : "maint", win: w, lane: 0 });
    }
  });
  const all: Seg[] = [...runs.values(), ...rotaSegments(d, days).map(b => ({ key: `call-${b.from}`, from: b.from, span: b.span, text: `On call: ${b.who}`, tone: (b.cover ? "cover" : "on") as Tone, lane: 0 }))];
  if (d.show.windows && d.windowsFailed) all.push({ key: "bad-win", from: 0, span: days.length, text: "Freezes and maintenance could not be read, so none are shown.", tone: "bad", lane: 0 });
  if (d.show.oncall && !d.rota) all.push({ key: "bad-call", from: 0, span: days.length, text: "On call could not be read, so nobody is shown.", tone: "bad", lane: 0 });
  all.sort((a, b) => a.from - b.from || b.span - a.span);
  packRows(all.map(s => ({ from: s.from, to: s.from + s.span }))).forEach((lane, i) => { all[i].lane = lane; });
  return all;
}

export default function WeekStrip({ d, days, items }: { d: ViewData; days: string[]; items: DayItems[] }) {
  const [more, setMore] = useState(false);
  const segs = stripSegments(d, days, items);
  if (!segs.length) return null;
  const hidden = segs.filter(s => s.lane >= LINES).length;
  const shown = more ? segs : segs.filter(s => s.lane < LINES);
  return (
    <div className={styles.strip} role="group" aria-label="Freezes, maintenance and on call">
      {shown.map(s => {
        const style = { gridColumn: `${s.from + 2} / span ${s.span}`, gridRow: s.lane + 1 } as CSSProperties;
        const cls = `${styles.stripBar} ${styles[`strip_${s.tone}`]}`;
        return s.win && d.onWindow
          ? <button key={s.key} type="button" className={cls} style={style} title={s.text} onClick={() => d.onWindow?.(s.win!)}>{s.text}</button>
          : <span key={s.key} className={cls} style={style} title={s.text} role={s.tone === "bad" ? "alert" : undefined}>{s.text}</span>;
      })}
      {hidden > 0 && (
        <button type="button" className={styles.stripMore} aria-expanded={more} onClick={() => setMore(m => !m)}>
          {more ? "Fewer" : <><span className={styles.moreShort} aria-hidden="true">+{hidden}</span><span className={styles.moreLong}>{hidden} more</span></>}<span className={styles.sr}>{more ? " rows" : " of freezes, maintenance or on-call"}</span>
        </button>
      )}
    </div>
  );
}
