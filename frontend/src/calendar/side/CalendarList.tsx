import type { CSSProperties } from "react";
import type { CalendarOut } from "../api/types";
import styles from "../Calendar.module.css";
import { agoText, isStale } from "../time";

export interface Kept { tasks: boolean; windows: boolean; oncall: boolean }
const KEPT: [keyof Kept, string][] = [["tasks", "Tasks with a due date"], ["windows", "Maintenance and freezes"], ["oncall", "On-call rota"]];
export const PROVIDER: Record<string, string> = { google: "Google", microsoft: "Microsoft 365", caldav: "CalDAV", imap: "Mail" };

interface Props {
  calendars: CalendarOut[];
  loading?: boolean;
  /** Colours as drawn in the views (calendars that share one are told apart). */
  colours?: Record<string, string | null | undefined>;
  hidden: Set<string>;
  now: Date;
  kept: Kept;
  onToggle(key: string): void;
  onKept(key: keyof Kept): void;
  onOpenSettings(): void;
}

export default function CalendarList({ loading, colours, calendars, hidden, now, kept, onToggle, onKept, onOpenSettings }: Props) {
  return (
    <div className={styles.stack}>
      <div className={styles.stack} style={{ gap: 8 }}>
        <span className={styles.label}>Calendars</span>
        {calendars.length === 0 && <p className={styles.hint} style={{ margin: 0 }}>{loading ? "Loading calendars..." : "No calendars connected."}</p>}
        {calendars.map(c => {
          const usable = c.state === "ok";
          const age = c.updated_at ? Math.max(0, (now.getTime() - new Date(c.updated_at).getTime()) / 1000) : null;
          return (
            <label key={c.key} className={styles.switch}>
              <input type="checkbox" checked={usable && !hidden.has(c.key)} disabled={!usable} onChange={() => onToggle(c.key)} aria-label={`Show ${c.name}`} />
              <span className={styles.dot} style={{ "--c": colours?.[c.key] ?? c.colour ?? undefined } as CSSProperties} />
              <span style={{ flex: 1, minWidth: 0 }}>
                {c.name}<br />
                <span className={styles.hint}>{PROVIDER[c.provider] ?? c.provider}</span>
                {age !== null && c.updated_at && (
                  <><br /><span className={`${styles.hint} ${isStale(c.updated_at, now) ? styles.warnText : ""}`}>{agoText(age)}</span></>
                )}
              </span>
            </label>
          );
        })}
        <button type="button" className={`${styles.link} ${styles.hint}`} onClick={onOpenSettings}>Manage accounts in Settings</button>
      </div>
      <div className={styles.stack} style={{ gap: 8 }}>
        <span className={styles.label}>Kept in OmniKrux</span>
        {KEPT.map(([k, label]) => (
          <label key={k} className={styles.switch}>
            <input type="checkbox" checked={kept[k]} onChange={() => onKept(k)} aria-label={`Show ${label}`} />
            <span>{label}</span>
          </label>
        ))}
      </div>
    </div>
  );
}
