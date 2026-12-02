import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../api/http";
import { useNow } from "../hooks/useNow";
import { dismissDropped, reminderSeen } from "./api/client";
import { browserZone, useChannels, useChecklists, useEvents, useOncall, useStatus, useTasks, useWindows, useZone } from "./api/hooks";
import type { CalendarOut, Column, EventOut, TaskOut, WindowOut } from "./api/types";
import Board from "./board/Board";
import TaskPanel from "./board/TaskPanel";
import Checklists from "./recurring/Checklists";
import RotaAndWindows from "./rota/RotaAndWindows";
import WindowPanel from "./rota/WindowPanel";
import styles from "./Calendar.module.css";
import EventPanel from "./events/EventPanel";
import DayNotes from "./notes/DayNotes";
import CalendarList, { type Kept, PROVIDER } from "./side/CalendarList";
import { parseCalendarHash } from "./route";
import MiniMonth from "./side/MiniMonth";
import { addDays, agoText, dayOf, fromZoned, monthGrid, weekStart } from "./time";
import AgendaView from "./views/AgendaView";
import type { ViewData } from "./views/items";
import MonthView from "./views/MonthView";
import WeekView from "./views/WeekView";

export interface CalendarAppProps { onOpenSettings(section?: "mail-accounts" | "channels"): void }
export const TABS = ["Calendar", "Board", "Recurring checklists", "On-call and windows"] as const;
type View = "week" | "month" | "day" | "agenda";
const VIEWS: [View, string][] = [["week", "Week"], ["month", "Month"], ["day", "Day"], ["agenda", "Agenda"]];
const AGENDA_DAYS = 14;

function stored<T>(key: string, fallback: T): T {
  try { const raw = localStorage.getItem(key); return raw ? (JSON.parse(raw) as T) : fallback; } catch { return fallback; }
}
function keep(key: string, value: unknown): void {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* shortcut: a blocked store only loses the choice on reload */ }
}

const startOf = (day: string, zone: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone).toISOString(); };

function shiftMonth(day: string, by: number): string {
  const [y, m] = day.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + by, 1));
  return d.toISOString().slice(0, 8) + "01";
}

function rangeOf(view: View, anchor: string): { days: string[]; month: string } {
  const month = anchor.slice(0, 7);
  if (view === "day") return { days: [anchor], month };
  if (view === "week") { const s = weekStart(anchor); return { days: Array.from({ length: 7 }, (_, i) => addDays(s, i)), month }; }
  if (view === "month") return { days: monthGrid(month), month };
  return { days: Array.from({ length: AGENDA_DAYS }, (_, i) => addDays(anchor, i)), month };
}

function heading(view: View, days: string[], month: string): string {
  const f = (day: string, o: Intl.DateTimeFormatOptions) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { ...o, timeZone: "UTC" });
  if (view === "month") return f(`${month}-01`, { month: "long", year: "numeric" });
  if (view === "day") return f(days[0], { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  return `${f(days[0], { day: "numeric", month: "short" })} to ${f(days[days.length - 1], { day: "numeric", month: "short", year: "numeric" })}`;
}

function CalendarProblem({ c, hasEvents, now, onOpenSettings }: { c: CalendarOut; hasEvents: boolean; now: Date; onOpenSettings(): void }) {
  const who = `${c.name} (${PROVIDER[c.provider] ?? c.provider})`;
  if (c.state === "unreachable") {
    const ago = c.updated_at ? agoText((now.getTime() - new Date(c.updated_at).getTime()) / 1000).replace("Updated ", "") : null;
    return (
      <div className={styles.alert} data-tone="warn" role="alert">
        <div><b>{who}: could not reach the server</b>{c.message} {hasEvents && ago ? `Showing events from ${ago}.` : "Its events can't be shown until it answers."}</div>
      </div>
    );
  }
  return (
    <div className={styles.alert} data-tone="warn" role="alert">
      <div>
        <b>{c.state === "sign_in_expired" ? `${who}: sign-in expired` : `${who}: needs your permission`}</b>
        {c.state === "sign_in_expired" ? "Its events are hidden until you sign in again, so nothing here is out of date. Your other calendars and all tasks are fine." : c.message}
      </div>
      <button type="button" className={styles.btn} onClick={onOpenSettings}>Sign in again in Settings</button>
    </div>
  );
}

export default function CalendarApp({ onOpenSettings }: CalendarAppProps) {
  const zone = useMemo(browserZone, []);
  const now = useNow(30_000);
  const client = useQueryClient();
  const today = dayOf(now, zone);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Calendar");
  const [view, setView] = useState<View>("week");
  const [anchor, setAnchor] = useState(today);
  const [hidden, setHidden] = useState(() => new Set(stored<string[]>("omnikrux.calendar.hidden", [])));
  const [kept, setKept] = useState<Kept>(() => stored("omnikrux.calendar.kept", { tasks: true, windows: true, oncall: true }));
  const [panel, setPanel] = useState<{ event: EventOut | null } | null>(null);
  const [winPanel, setWinPanel] = useState<{ window: WindowOut | null; kind: "maintenance" | "freeze" } | null>(null);
  const [taskPanel, setTaskPanel] = useState<{ task: TaskOut | null; column: Column } | null>(null);

  const { days, month } = rangeOf(view, anchor);
  const first = days[0], last = days[days.length - 1];
  const events = useEvents(startOf(first, zone), startOf(addDays(last, 1), zone));
  const tasks = useTasks();
  const windows = useWindows(first, last);
  const allWindows = useWindows(addDays(today, -30), addDays(today, 365));
  const oncall = useOncall();
  const status = useStatus();
  const channels = useChannels();
  const checklists = useChecklists();
  useZone(zone, status.data?.zone);

  // A link such as #/calendar/task/t_1 opens that task, whichever tab is showing.
  useEffect(() => {
    const open = () => {
      const link = parseCalendarHash(window.location.hash);
      const found = link?.kind === "task" ? tasks.data?.tasks.find(t => t.id === link.id) : undefined;
      if (found) setTaskPanel({ task: found, column: found.column });
      const win = link?.kind === "window" ? allWindows.data?.find(w => w.id === link.id) : undefined;
      if (win) setWinPanel({ window: win, kind: win.kind });
    };
    open();
    window.addEventListener("hashchange", open);
    return () => window.removeEventListener("hashchange", open);
  }, [tasks.data, allWindows.data]);

  const refresh = () => client.invalidateQueries({ queryKey: ["calendar"] });
  const calendars = events.data?.calendars ?? [];
  const visible = (events.data?.events ?? []).filter(e => !hidden.has(e.calendar));
  const colours = Object.fromEntries(calendars.map(c => [c.key, c.colour]));
  const toggle = (key: string) => setHidden(prev => { const n = new Set(prev); if (!n.delete(key)) n.add(key); keep("omnikrux.calendar.hidden", [...n]); return n; });
  const toggleKept = (k: keyof Kept) => setKept(prev => { const n = { ...prev, [k]: !prev[k] }; keep("omnikrux.calendar.kept", n); return n; });
  const overdue = (tasks.data?.tasks ?? []).filter(t => t.column !== "done" && t.due_date !== null && t.due_date < today).length;

  const step = (dir: 1 | -1) => setAnchor(a => (view === "month" ? shiftMonth(a, dir) : addDays(a, dir * (view === "week" ? 7 : view === "day" ? 1 : AGENDA_DAYS))));
  const data: ViewData = {
    zone, now, today, events: visible, colours, tasks: tasks.data?.tasks ?? [], windows: windows.data ?? [], rota: oncall.data ?? [], show: kept,
    onEvent: e => setPanel({ event: e }), onTask: t => setTaskPanel({ task: t, column: t.column }), onWindow: w => setWinPanel({ window: w, kind: w.kind }), onPickDay: day => { setAnchor(day); setView("day"); },
  };
  const settings = () => onOpenSettings("mail-accounts");

  return (
    <section className={styles.app} aria-label="Calendar">
      <div className={styles.top}>
        <h1 className={styles.title}>Calendar</h1>
        <div className={styles.tabs} role="tablist" aria-label="Calendar sections">
          {TABS.map(t => (
            <button key={t} role="tab" type="button" className={styles.tab} aria-selected={t === tab} onClick={() => setTab(t)}>
              {t}{t === "Board" && overdue > 0 && <span className={styles.badge}>{overdue} overdue</span>}
            </button>
          ))}
        </div>
        <span className={styles.sp} />
        {tab === "Calendar" && <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} onClick={() => setPanel({ event: null })}>New event</button>}
      </div>
      {tab === "Calendar" && (
        <div className={styles.body}>
          <aside className={styles.side}>
            <MiniMonth anchor={anchor} today={today} onPick={setAnchor} />
            <CalendarList calendars={calendars} hidden={hidden} now={now} kept={kept} onToggle={toggle} onKept={toggleKept} onOpenSettings={settings} />
          </aside>
          <div className={styles.main}>
            <div className={styles.alerts}>
              {status.data?.dropped.map(d => (
                <div key={d.id} className={styles.alert} data-tone="warn"><div>{d.text}</div><button type="button" className={styles.btn} onClick={() => void dismissDropped(d.id).then(refresh)}>Dismiss</button></div>
              ))}
              {status.data?.reminder_problems.map(r => (
                <div key={r.id} className={styles.alert} data-tone="bad" role="alert">
                  <div><b>A reminder could not be sent</b>{r.message ?? "No channel took it."} It was for: {r.title}.</div>
                  <button type="button" className={styles.btn} onClick={() => void reminderSeen(r.id).then(refresh)}>Dismiss</button>
                </div>
              ))}
              {events.data && calendars.length === 0 && (
                <div className={styles.alert} data-tone="info">
                  <div><b>No calendars connected yet</b>Connect a calendar in Settings to see your events here. Tasks, maintenance windows and on-call already work without one.</div>
                  <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} onClick={settings}>Open Settings</button>
                </div>
              )}
              {calendars.filter(c => c.state !== "ok").map(c => (
                <CalendarProblem key={c.key} c={c} hasEvents={visible.some(e => e.calendar === c.key)} now={now} onOpenSettings={settings} />
              ))}
              {events.isError && (
                <div className={styles.alert} data-tone="bad" role="alert"><div><b>Events could not be loaded</b>{failure(events.error)}</div><button type="button" className={styles.btn} onClick={() => void events.refetch()}>Try again</button></div>
              )}
            </div>
            <div className={styles.toolbar}>
              <div className={styles.seg} role="group" aria-label="View">
                {VIEWS.map(([v, label]) => <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>{label}</button>)}
              </div>
              <button type="button" className={styles.btn} aria-label="Previous" onClick={() => step(-1)}>Previous</button>
              <button type="button" className={styles.btn} onClick={() => setAnchor(today)}>Today</button>
              <button type="button" className={styles.btn} aria-label="Next" onClick={() => step(1)}>Next</button>
              <span className={styles.range}>{heading(view, days, month)}</span>
            </div>
            {events.isPending ? (
              <div className={styles.scroll} aria-busy="true" aria-label="Loading events">
                <div className={styles.stack}>{[60, 90, 40, 75].map((w, i) => <div key={i} className={styles.skeleton} style={{ width: `${w}%` }} />)}</div>
              </div>
            ) : view === "month" ? <MonthView d={data} grid={days} month={month} />
              : view === "agenda" ? <div className={styles.scroll}><AgendaView d={data} days={days} /></div>
              : <WeekView d={data} days={days} />}
            {view === "day" && <DayNotes day={anchor} tasks={data.tasks} onTask={data.onTask} />}
            {panel && <EventPanel key={panel.event?.key ?? "new"} calendars={calendars} event={panel.event} day={anchor} zone={zone} channels={channels.data} onOpenChannels={() => onOpenSettings("channels")} onClose={() => setPanel(null)} onChanged={() => void refresh()} />}
          </div>
        </div>
      )}
      {tab === "Board" && (
        <div className={styles.main}>
          {tasks.isPending ? <div className={styles.scroll} aria-busy="true" aria-label="Loading tasks"><div className={styles.skeleton} style={{ width: "50%" }} /></div> : (
            <Board tasks={data.tasks} today={today} onOpen={t => setTaskPanel({ task: t, column: t.column })} onNew={column => setTaskPanel({ task: null, column: column ?? "todo" })} onMoved={() => void refresh()} />
          )}
        </div>
      )}
      {tab === "Recurring checklists" && <div className={styles.main}><Checklists checklists={checklists.data ?? []} onChanged={() => void refresh()} /></div>}
      {tab === "On-call and windows" && (
        <div className={styles.main}>
          <RotaAndWindows rota={data.rota} windows={allWindows.data ?? []} today={today} now={now} onWindow={w => setWinPanel({ window: w, kind: w.kind })} onNewWindow={kind => setWinPanel({ window: null, kind })} onChanged={() => void refresh()} />
        </div>
      )}
      {winPanel && (
        <WindowPanel key={winPanel.window?.id ?? `new-${winPanel.kind}`} window={winPanel.window} kind={winPanel.kind} day={today} zone={zone} rota={data.rota} tasks={data.tasks} channels={channels.data}
          onOpenChannels={() => onOpenSettings("channels")} onClose={() => { if (parseCalendarHash(window.location.hash)) window.history.replaceState(null, "", "#/calendar"); setWinPanel(null); }} onChanged={() => void refresh()} />
      )}
      {taskPanel && (
        <TaskPanel key={taskPanel.task?.id ?? `new-${taskPanel.column}`} task={taskPanel.task} column={taskPanel.column} labels={tasks.data?.labels ?? []} channels={channels.data}
          checklists={checklists.data ?? []} zone={zone} onOpenSettings={onOpenSettings} onClose={() => { if (parseCalendarHash(window.location.hash)) window.history.replaceState(null, "", "#/calendar"); setTaskPanel(null); }} onChanged={() => void refresh()} />
      )}
    </section>
  );
}
