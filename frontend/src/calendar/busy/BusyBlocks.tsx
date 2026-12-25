import type { CSSProperties } from "react";
import type { BusyAccount } from "../api/types";
import styles from "../Calendar.module.css";
import { placeEvent } from "../time";

const HOUR = 52;
const two = (n: number) => String(n).padStart(2, "0");
const clock = (min: number) => `${two(Math.floor(min / 60) % 24)}:${two(min % 60)}`;

/** One day column's busy blocks of the colleagues switched on. Each says "Busy" and a name, and is neither opened nor dragged: it ignores the pointer and is no button. */
export function BusyDay({ busy, day, zone }: { busy?: BusyAccount[]; day: string; zone: string }) {
  const shown = busy?.filter(a => !a.unknown) ?? [];
  return <>{shown.flatMap((a, i) => a.blocks.flatMap(b => placeEvent({ start: b.start, end: b.end, all_day: false } as never, zone)
    .filter(p => p.day === day)
    .map(p => {
      const text = `${a.owner_name} is busy ${b.all_day ? "all day" : `${clock(p.top)} to ${clock(p.top + p.height)}`}`;
      return <div key={`${a.id}-${b.start}`} className={styles.busyBlock} role="note" aria-label={text}
        style={{ top: (p.top / 60) * HOUR, height: Math.max((p.height / 60) * HOUR, 12), left: `${(i / shown.length) * 100}%`, width: `${100 / shown.length}%` } as CSSProperties}>
        <span aria-hidden="true">Busy: {a.owner_name}</span>
      </div>;
    })))}</>;
}

/** Colleagues switched on whose calendar could not be read: never shown as free. */
export function BusyNotice({ busy }: { busy: BusyAccount[] }) {
  const lost = busy.filter(a => a.unknown);
  if (lost.length === 0) return null;
  return <div className={styles.alert} data-tone="warn" role="status"><div>{lost.map(a => <span key={a.id} style={{ display: "block" }}><b style={{ display: "inline" }}>{a.owner_name}:</b> Unknown: its calendar could not be read.</span>)}</div></div>;
}
