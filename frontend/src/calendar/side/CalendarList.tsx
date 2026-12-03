import type { CSSProperties } from "react";
import type { CalendarOut } from "../api/types";
import styles from "../Calendar.module.css";
import { agoText, isStale } from "../time";

export interface Kept { events: boolean; tasks: boolean; checklists: boolean; windows: boolean; oncall: boolean }
export const DEFAULT_KEPT: Kept = { events: true, tasks: true, checklists: true, windows: true, oncall: true };
export interface Options { hideDeclined: boolean; query: string }
export const DEFAULT_OPTIONS: Options = { hideDeclined: false, query: "" };
const KEPT: [keyof Kept, string][] = [["events", "Events"], ["tasks", "Tasks with a due date"], ["checklists", "Checklist tasks"], ["windows", "Maintenance and freezes"], ["oncall", "On-call rota"]];
export const PROVIDER: Record<string, string> = { google: "Google", microsoft: "Microsoft 365", caldav: "CalDAV", imap: "Mail" };

interface Props {
  calendars: CalendarOut[];
  loading?: boolean;
  /** Colours as drawn in the views (calendars that share one are told apart). */
  colours?: Record<string, string | null | undefined>;
  hidden: Set<string>;
  now: Date;
  kept: Kept;
  options: Options;
  onToggle(key: string): void;
  onKept(key: keyof Kept): void;
  onOptions(next: Options): void;
  onOpenSettings(): void;
}

/** Calendars grouped by the account they belong to, in the order they came. */
function byAccount(calendars: CalendarOut[]): [string, CalendarOut[]][] {
  const groups = new Map<string, CalendarOut[]>();
  for (const c of calendars) {
    const name = c.address ?? c.account_id;
    groups.set(name, [...(groups.get(name) ?? []), c]);
  }
  return [...groups];
}

export default function CalendarList({ loading, colours, calendars, hidden, now, kept, options, onToggle, onKept, onOptions, onOpenSettings }: Props) {
  return (
    <div className={styles.stack}>
      <div className={styles.filterGroup}>
        <label className={styles.label} htmlFor="cal-search">Search by title</label>
        <input id="cal-search" type="search" className={styles.search} placeholder="Search events and tasks" maxLength={100} value={options.query} onChange={e => onOptions({ ...options, query: e.target.value })} />
      </div>
      <div className={styles.stack} style={{ gap: 8 }}>
        <span className={styles.label}>Calendars</span>
        {calendars.length === 0 && <p className={styles.hint} style={{ margin: 0 }}>{loading ? "Loading calendars..." : "No calendars connected."}</p>}
        {byAccount(calendars).map(([account, list]) => (
          <div key={account} className={styles.filterGroup} role="group" aria-label={`Calendars of ${account}`}>
            <span className={styles.hint} style={{ overflowWrap: "anywhere" }}>{account}</span>
            {list.map(c => {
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
          </div>
        ))}
        <button type="button" className={`${styles.link} ${styles.hint}`} onClick={onOpenSettings}>Manage accounts in Settings</button>
      </div>
      <div className={styles.stack} style={{ gap: 8 }}>
        <span className={styles.label}>Show</span>
        {KEPT.map(([k, label]) => (
          <label key={k} className={styles.switch}>
            <input type="checkbox" checked={kept[k]} onChange={() => onKept(k)} aria-label={`Show ${label}`} />
            <span>{label}</span>
          </label>
        ))}
        <label className={styles.switch}>
          <input type="checkbox" checked={options.hideDeclined} onChange={() => onOptions({ ...options, hideDeclined: !options.hideDeclined })} aria-label="Hide declined and cancelled events" />
          <span>Hide declined and cancelled events</span>
        </label>
      </div>
    </div>
  );
}
