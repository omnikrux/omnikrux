import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { BusyAccount, CalendarOut } from "../api/types";
import styles from "../Calendar.module.css";
import { agoText, isStale } from "../time";

export interface Kept { events: boolean; tasks: boolean; checklists: boolean; windows: boolean; oncall: boolean }
export const DEFAULT_KEPT: Kept = { events: true, tasks: true, checklists: true, windows: true, oncall: true };
export interface Options { hideDeclined: boolean; query: string }
export const DEFAULT_OPTIONS: Options = { hideDeclined: false, query: "" };
const KEPT: [keyof Kept, string][] = [["events", "Events"], ["tasks", "Tasks"], ["checklists", "Checklists"], ["oncall", "On call"], ["windows", "Freezes and maintenance"]];
export const PROVIDER: Record<string, string> = { google: "Google", microsoft: "Microsoft 365", caldav: "CalDAV", imap: "Mail", team: "OmniKrux" };
export const TEAM_LINE = "Kept in OmniKrux. Everyone who can open Calendar sees it.";

interface Props {
  calendars: CalendarOut[];
  loading?: boolean;
  /** Colours as drawn in the views (calendars that share one are told apart). */
  colours?: Record<string, string | null | undefined>;
  hidden: Set<string>;
  now: Date;
  kept: Kept;
  options: Options;
  /** Colleagues who share their busy times, and the ones switched on. */
  colleagues?: BusyAccount[];
  shown?: Set<string>;
  onColleague?(id: string): void;
  onToggle(key: string): void;
  onKept(key: keyof Kept): void;
  onOptions(next: Options): void;
  onOpenSettings(): void;
  /** Asks the calendar servers again. */
  onRetry?(): void;
}

/** Calendars grouped by the account they belong to, in the order they came. */
function byAccount(calendars: CalendarOut[]): [string, CalendarOut[]][] {
  const groups = new Map<string, CalendarOut[]>();
  for (const c of calendars) {
    const name = c.provider === "team" ? PROVIDER.team : c.address ?? c.account_id;
    groups.set(name, [...(groups.get(name) ?? []), c]);
  }
  return [...groups];
}

/** One menu for what the calendar shows: the kinds of item and whether declined events are hidden. */
function ShowMenu({ kept, options, onKept, onOptions }: Pick<Props, "kept" | "options" | "onKept" | "onOptions">) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); root.current?.querySelector("button")?.focus(); } };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const on = KEPT.filter(([k]) => kept[k]).length;
  return (
    <div className={styles.showMenu} ref={root}>
      <button type="button" className={styles.showBtn} aria-haspopup="true" aria-expanded={open} onClick={() => setOpen(o => !o)}>
        <span>Show</span><small>{on === KEPT.length ? "everything" : `${on} of ${KEPT.length}`}</small>
      </button>
      {open && (
        <div className={styles.showPop} role="group" aria-label="Show">
          {KEPT.map(([k, label]) => (
            <label key={k} className={styles.showRow}><input type="checkbox" checked={kept[k]} onChange={() => onKept(k)} />{label}</label>
          ))}
          <label className={styles.showRow}><input type="checkbox" checked={options.hideDeclined} onChange={() => onOptions({ ...options, hideDeclined: !options.hideDeclined })} />Hide declined</label>
        </div>
      )}
    </div>
  );
}

export default function CalendarList({ colleagues, shown, onColleague, loading, colours, calendars, hidden, now, kept, options, onToggle, onKept, onOptions, onOpenSettings, onRetry }: Props) {
  return (
    <>
      <input id="cal-search" type="search" className={`okx-search ${styles.search}`} aria-label="Search calendar" placeholder="Search calendar" maxLength={100} value={options.query} onChange={e => onOptions({ ...options, query: e.target.value })} />
      <ShowMenu kept={kept} options={options} onKept={onKept} onOptions={onOptions} />
      <span className={styles.grp}>Calendars</span>
      {calendars.length === 0 && <p className={styles.hint} style={{ margin: 0, padding: "0 6px" }}>{loading ? "Loading calendars..." : "No calendars connected."}</p>}
      {byAccount(calendars).map(([account, list]) => (
        <div key={account} role="group" aria-label={`Calendars of ${account}`}>
          <div className={styles.acc} title={account}>{account}{onRetry && list.some(c => c.state === "unreachable") && <> <button type="button" className={`${styles.link} ${styles.hint}`} onClick={onRetry}>Try again</button></>}</div>
          {list.map(c => {
            const usable = c.state === "ok";
            const age = c.updated_at ? Math.max(0, (now.getTime() - new Date(c.updated_at).getTime()) / 1000) : null;
            const stale = age !== null && c.updated_at !== null && isStale(c.updated_at, now);
            return (
              <label key={c.key} className={styles.cl} data-off={!usable || hidden.has(c.key)} style={{ "--c": colours?.[c.key] ?? c.colour ?? undefined } as CSSProperties}>
                <input type="checkbox" checked={!hidden.has(c.key)} disabled={!usable} onChange={() => onToggle(c.key)} aria-label={`Show ${c.name}`} />
                <span style={{ flex: 1, minWidth: 0 }}>
                  {c.name}
                  {c.provider === "team" && <span className={styles.hint} style={{ display: "block" }}>{TEAM_LINE}</span>}
                  {c.state === "unreachable" && <span className={styles.cantReach}>Can't reach it{age !== null ? `, last read ${agoText(age).replace("Updated ", "")}` : ""}</span>}
                  {usable && stale && age !== null && <span className={`${styles.hint} ${styles.warnText}`} style={{ display: "block" }}>{agoText(age)}</span>}
                </span>
              </label>
            );
          })}
        </div>
      ))}
      {colleagues && colleagues.length > 0 && (
        <div role="group" aria-label="Colleagues' busy times">
          <span className={styles.grp}>Colleagues' busy times</span>
          {colleagues.map(c => (
            <label key={c.id} className={styles.cl} data-off={!shown?.has(c.id)}>
              <input type="checkbox" checked={!!shown?.has(c.id)} onChange={() => onColleague?.(c.id)} aria-label={`Show when ${c.owner_name} is busy`} />
              <span style={{ flex: 1, minWidth: 0 }}>
                {c.owner_name}
                <span className={styles.hint} style={{ display: "block" }}>{c.unknown ? "Unknown: its calendar could not be read" : "Shows when busy, not why"}</span>
              </span>
            </label>
          ))}
        </div>
      )}
      <button type="button" className={`${styles.link} ${styles.hint}`} style={{ padding: "10px 6px" }} onClick={onOpenSettings}>Manage accounts in Settings</button>
    </>
  );
}
