import { useNeeds } from "../api/useNeeds";
import { useAssistantContext } from "../features/shell/assistant";
import { useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../api/http";
import { useNow } from "../hooks/useNow";
import { createEvent, dismissDropped, editEvent, reminderSeen } from "./api/client";
import { browserZone, eventsQuery, useBusy, useChannels, useChecklists, useEvents, useKeyDates, useOncall, useOncallSettings, usePeople, usePto, useStatus, useTasks, useWindows } from "./api/hooks";
import type { CalendarOut, Column, EventOut, Scope, TaskOut, WindowKind, WindowOut } from "./api/types";
import Board from "./board/Board";
import TaskPanel from "./board/TaskPanel";
import WorkPanel from "./board/WorkPanel";
import { useWork, type WorkItem } from "./api/work";
import Checklists from "./recurring/Checklists";
import KeyDates from "./keydates/KeyDates";
import OnCall from "./rota/OnCallPage";
import PeopleAndPto from "./rota/PeopleAndPto";
import { isAway, isFull } from "./rota/oncall";
import WindowPanel from "./rota/WindowPanel";
import styles from "./Calendar.module.css";
import EventPanel from "./events/EventPanel";
import FindTime from "./busy/FindTime";
import { BusyNotice } from "./busy/BusyBlocks";
import DayNotes from "./notes/DayNotes";
import CalendarList, { DEFAULT_KEPT, DEFAULT_OPTIONS, type Kept, type Options, PROVIDER } from "./side/CalendarList";
import { distinctColours } from "./colours";
import { parseCalendarHash, parseCalendarPlace, placeHash } from "./route";
import { askToDiscard, orAsk } from "./Panel";
import MiniMonth from "./side/MiniMonth";
import { addDays, agoText, dayOf, fromZoned, monthGrid, nextWorkHour, shiftedTimes, threeDays, weekStart, type Resize } from "./time";
import { useNarrow } from "./useNarrow";
import AgendaView from "./views/AgendaView";
import { hasItems, type ViewData } from "./views/items";
import MonthView from "./views/MonthView";
import WeekView from "./views/WeekView";

export interface CalendarAppProps { onOpenSettings(section?: "mail-accounts" | "channels"): void }
export const TABS = ["Calendar", "Board", "Checklists", "Key dates", "On call", "People and PTO"] as const;
type View = "week" | "month" | "day" | "agenda";
type Times = { start: string; end: string };
const VIEWS: [View, string][] = [["day", "Day"], ["week", "Week"], ["month", "Month"], ["agenda", "Agenda"]];
const AGENDA_DAYS = 14;
/** A widened agenda search: the most one events request may ask for is 62 days. */
const WIDE_DAYS = 60;
/** How long a move may wait for the calendar before it is taken back. */
const MOVE_TIMEOUT = 30_000;
/** How long an Undo notice stays; it waits while the pointer or the keyboard is on it. */
const UNDO_MS = 20_000;

function stored<T>(key: string, fallback: T): T {
  try { const raw = localStorage.getItem(key); return raw ? (JSON.parse(raw) as T) : fallback; } catch { return fallback; }
}
function keep(key: string, value: unknown): void {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* shortcut: a blocked store only loses the choice on reload */ }
}

// A phone is too narrow for seven day columns, so it opens on the agenda unless a view was chosen before.
const narrow = () => typeof window.matchMedia === "function" && window.matchMedia("(max-width: 760px)").matches;
/** "23 Dec" for the day an event starts on. */
const shortDay = (start: string, allDay: boolean, zone: string) => (allDay ? new Date(`${start.slice(0, 10)}T00:00:00Z`) : new Date(start)).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: allDay ? "UTC" : zone });
/** Where a move put an event: "Wed 23 Dec, 11:00 to 11:30". */
function whenText(t: Times, e: EventOut, zone: string): string {
  if (e.all_day) { const f = (v: string) => new Date(`${v.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }); return f(t.start); }
  const o = (x: Intl.DateTimeFormatOptions) => new Date(t.start).toLocaleString("en-GB", { ...x, timeZone: zone });
  const clock = (v: string) => new Date(v).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: zone });
  return `${o({ weekday: "short", day: "numeric", month: "short" })}, ${clock(t.start)} to ${clock(t.end)}`;
}

const startOf = (day: string, zone: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone).toISOString(); };

function shiftMonth(day: string, by: number): string {
  const [y, m] = day.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + by, 1));
  return d.toISOString().slice(0, 8) + "01";
}

function rangeOf(view: View, anchor: string, wide = false, phone = false): { days: string[]; month: string } {
  const month = anchor.slice(0, 7);
  if (view === "day") return { days: [anchor], month };
  if (view === "week" && phone) return { days: threeDays(anchor), month };
  if (view === "week") { const s = weekStart(anchor); return { days: Array.from({ length: 7 }, (_, i) => addDays(s, i)), month }; }
  if (view === "month") return { days: monthGrid(month), month };
  return { days: Array.from({ length: wide ? WIDE_DAYS : AGENDA_DAYS }, (_, i) => addDays(anchor, i)), month };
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
  const place0 = useMemo(() => parseCalendarPlace(window.location.hash), []);
  const [tab, setTabState] = useState<(typeof TABS)[number]>(() => { if (place0) return place0.tab as (typeof TABS)[number]; const t = stored<string>("omnikrux.calendar.tab", "Calendar"); return (TABS as readonly string[]).includes(t) ? (t as (typeof TABS)[number]) : "Calendar"; });
  const [view, setViewState] = useState<View>(() => { if (place0?.view) return place0.view as View; const v = stored<string>("omnikrux.calendar.view", ""); return VIEWS.some(([k]) => k === v) ? (v as View) : narrow() ? "agenda" : "week"; });
  useAssistantContext({ app: "calendar", page: tab, filters: { view } });
  // The days off a link from Today points at, until the person goes elsewhere.
  const [offId, setOffId] = useState(place0?.item);
  const setTab = (t: (typeof TABS)[number]) => { keep("omnikrux.calendar.tab", t); setTabState(t); setOffId(undefined); };
  // The phone bar's On call asks for its tab, also when Calendar is already open.
  useEffect(() => { const on = (e: Event) => { if ((e as CustomEvent).detail === "On call") orAsk(() => setTab("On call")); }; window.addEventListener("omnikrux:calendar-tab", on); return () => window.removeEventListener("omnikrux:calendar-tab", on); }, []);
  const setView = (v: View) => { keep("omnikrux.calendar.view", v); setViewState(v); };
  const [sideOpen, setSideOpen] = useState(false);
  useEffect(() => {
    if (!sideOpen) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setSideOpen(false); document.querySelector<HTMLElement>(`.${styles.sideToggle}[aria-expanded]`)?.focus(); } };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [sideOpen]);
  const [anchor, setAnchor] = useState(place0?.day ?? today);
  const [hidden, setHidden] = useState(() => new Set(stored<string[]>("omnikrux.calendar.hidden", [])));
  const [kept, setKept] = useState<Kept>(() => ({ ...DEFAULT_KEPT, ...stored<Partial<Kept>>("omnikrux.calendar.kept", {}) }));
  const [options, setOptionsState] = useState<Options>(() => ({ ...DEFAULT_OPTIONS, ...stored<Partial<Options>>("omnikrux.calendar.options", {}), query: "" })); // a search from an earlier visit would hide the week
  // The agenda looks further ahead only when a search found nothing in the days shown, and only while that search lasts.
  const [widen, setWiden] = useState(false);
  const setOptions = (o: Options) => { keep("omnikrux.calendar.options", { ...o, query: "" }); if (o.query !== options.query) setWiden(false); setOptionsState(o); };
  const [hold, setHold] = useState(false);
  const [notice, setNotice] = useState<{ text: string; tone?: "bad"; undo?: () => void } | null>(null);
  const [pick, setPick] = useState<{ event: EventOut; days: number; minutes: number; resize: Resize; keyboard?: boolean } | null>(null);
  // The chip that opened the "Which events?" question gets the focus back when it closes.
  const opener = useRef<HTMLElement | null>(null);
  const closePick = () => { setPick(null); opener.current?.focus?.(); opener.current = null; };
  // Moves shown at once while they are written, one at a time, in the order they were made.
  const moves = useRef(new Map<string, Times & { job: number }>());
  const [, redraw] = useState(0);
  const jobs = useRef({ last: 0, pending: 0, chain: Promise.resolve(), done: [] as { key: string; job: number }[] });
  // The chip a keyboard move was made on: it is mounted again where it landed, and takes focus back.
  const refocus = useRef<string | null>(null);
  useEffect(() => {
    const key = refocus.current;
    if (!key) return;
    refocus.current = null;
    [...document.querySelectorAll<HTMLElement>("[data-ekey]")].find(el => el.dataset.ekey === key)?.focus();
  });
  // A move notice is only worth an Undo for a while: later the event may have changed again.
  useEffect(() => {
    if (!notice || notice.tone === "bad" || hold) return;
    const id = window.setTimeout(() => setNotice(null), UNDO_MS);
    return () => window.clearTimeout(id);
  }, [notice, hold]);
  useEffect(() => { if (!notice) setHold(false); }, [notice]);
  // The notice stays across tabs: its Undo is still what the person may want.
  const [panel, setPanel] = useState<{ event: EventOut | null; slot?: { day: string; time: string; minutes?: number } } | null>(null);
  const [winPanel, setWinPanel] = useState<{ window: WindowOut | null; kind: WindowKind } | null>(null);
  const [taskPanel, setTaskPanel] = useState<{ task: TaskOut | null; column: Column } | null>(null);
  // Opening another form replaces the open one: ask first when it holds typed text, and do nothing for the one already open.
  const swap = (same: boolean, go: () => void) => { if (!same) orAsk(() => { setWorkPanel(null); go(); }); };

  const phone = useNarrow();
  const { days, month } = rangeOf(view, anchor, widen && options.query.trim() !== "", phone);
  const span = (v: View) => (v === "week" ? (phone ? 3 : 7) : v === "day" ? 1 : AGENDA_DAYS);
  const first = days[0], last = days[days.length - 1];
  const events = useEvents(startOf(first, zone), startOf(addDays(last, 1), zone));
  // Colleagues' busy times: off until switched on, drawn in the day and week views only.
  const [finding, setFinding] = useState(false);
  const busyAll = useBusy(startOf(first, zone), startOf(addDays(last, 1), zone), view === "week" || view === "day" || finding);
  const [colleagues, setColleagues] = useState<Set<string>>(() => new Set());
  const colleagueList = busyAll.data?.accounts ?? [];
  const shownBusy = colleagueList.filter(a => colleagues.has(a.id));
  // The pages either side are fetched ahead, so Previous and Next show at once.
  useEffect(() => {
    for (const dir of [-1, 1] as const) {
      const near = view === "month" ? shiftMonth(anchor, dir) : addDays(anchor, dir * span(view));
      const r = rangeOf(view, near, false, phone).days;
      void client.prefetchQuery(eventsQuery(startOf(r[0], zone), startOf(addDays(r[r.length - 1], 1), zone)));
    }
  }, [client, view, anchor, zone, phone]); // eslint-disable-line react-hooks/exhaustive-deps
  const tasks = useTasks();
  const work = useWork();
  const keyDates = useKeyDates();
  const [workPanel, setWorkPanel] = useState<WorkItem | null>(null);
  const windows = useWindows(first, last);
  const allWindows = useWindows(addDays(today, -30), addDays(today, 365));
  // The rota is asked for by window: the days on show and the On call tab (from 30 days back to a year ahead).
  const oncall = useOncall(addDays(first < addDays(today, -30) ? first : addDays(today, -30), -7), addDays(last > addDays(today, 365) ? last : addDays(today, 365), 7));
  const people = usePeople();
  const pto = usePto();
  const oncallSettings = useOncallSettings();
  const away = useMemo(() => (pto.data ?? []).filter(isAway), [pto.data]); // what waits for an answer or was rejected is not time away
  const myPto = useMemo(() => away.filter(isFull).filter(p => p.mine), [away]);
  const peopleNames = useMemo(() => Object.fromEntries((people.data ?? []).map(p => [p.id, p.name])), [people.data]);
  const status = useStatus();
  const channels = useChannels();
  const checklists = useChecklists();


  // An event link carries its day: go there once, then open the event when its week has loaded.
  const jumped = useRef<string | null>(null);
  const opened = useRef<string | null>(null);
  // Where you are is in the address, so Back and Forward step through tabs, views and days; an open item adds one entry that Back closes first.
  const pushed = useRef(false);
  const seen = useRef(window.location.hash);
  const placeSet = useRef(false);
  const writeAddress = (kind: "pushState" | "replaceState", hash: string) => { try { window.history[kind](window.history.state, "", hash); seen.current = hash; } catch { /* shortcut: a refused write only loses a Back step */ } };
  const clearLink = () => {
    jumped.current = opened.current = null;
    if (!parseCalendarHash(window.location.hash)) return;
    if (pushed.current) { pushed.current = false; window.history.back(); } else writeAddress("replaceState", placeHash(tab, view, anchor));
  };
  useEffect(() => {
    const h = window.location.hash;
    if (parseCalendarHash(h)) return;
    const want = placeHash(tab, view, anchor);
    if (h === want || (offId && h === `${want}/${offId}`)) { placeSet.current = true; return; }
    writeAddress(placeSet.current && h.startsWith("#/calendar/") ? "pushState" : "replaceState", want);
    placeSet.current = true;
  }, [tab, view, anchor, offId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const back = () => {
      const h = window.location.hash;
      if (!h.startsWith("#/calendar")) return; // another app's address never closes or clears a form here
      const link = !!parseCalendarHash(h);
      // Back and links ask a form with typed text first: the address goes back where it was and the form shows its question.
      const stay = seen.current;
      const onward = () => { if (link || !parseCalendarHash(stay)) window.location.hash = h; }; // from an open item, closing it already steps back
      if (stay !== h && askToDiscard(onward)) { writeAddress("pushState", stay); return; }
      seen.current = h;
      const p = parseCalendarPlace(h);
      if (p) { setTabState(p.tab as (typeof TABS)[number]); setOffId(p.item); if (p.view) setViewState(p.view as View); if (p.day) setAnchor(p.day); }
      if (!parseCalendarHash(h)) { pushed.current = false; setPanel(null); setWinPanel(null); setTaskPanel(null); setWorkPanel(null); }
    };
    window.addEventListener("hashchange", back);
    return () => window.removeEventListener("hashchange", back);
  }, []);
  const linkNow = panel?.event ? `#/calendar/event/${encodeURIComponent(panel.event.key)}?day=${panel.event.start.slice(0, 10)}` : winPanel?.window ? `#/calendar/window/${encodeURIComponent(winPanel.window.id)}` : taskPanel?.task ? `#/calendar/task/${encodeURIComponent(taskPanel.task.id)}` : null;
  useEffect(() => { if (linkNow && window.location.hash !== linkNow) { writeAddress("pushState", linkNow); pushed.current = true; } }, [linkNow]); // eslint-disable-line react-hooks/exhaustive-deps
  // A link such as #/calendar/task/t_1 opens that task, whichever tab is showing.
  useEffect(() => {
    const open = () => {
      const link = parseCalendarHash(window.location.hash);
      if (link?.kind === "event") {
        const hash = window.location.hash;
        if (link.day && jumped.current !== hash) { jumped.current = hash; setAnchor(link.day); }
        const ev = events.data?.events.find(e => e.key === link.id);
        if (ev && opened.current !== hash) { opened.current = hash; setPanel({ event: ev }); }
      } else jumped.current = opened.current = null;
      const found = link?.kind === "task" ? tasks.data?.tasks.find(t => t.id === link.id) : undefined;
      if (found) setTaskPanel({ task: found, column: found.column });
      const win = link?.kind === "window" ? allWindows.data?.find(w => w.id === link.id) : undefined;
      if (win) setWinPanel({ window: win, kind: win.kind });
    };
    open();
    window.addEventListener("hashchange", open);
    return () => window.removeEventListener("hashchange", open);
  }, [tasks.data, allWindows.data, events.data]);

  // Tasks, checklists, rota and windows are Calendar's own: their changes never wait on a calendar server.
  const refresh = () => client.invalidateQueries({ queryKey: ["calendar"], predicate: q => q.queryKey[1] !== "events" });
  // A dismissed notice goes at once; if the server refuses it comes back with the reason. A second press finds it gone, so nothing is sent twice.
  const [gone, setGone] = useState<string[]>([]);
  const dismiss = (id: string, run: () => Promise<unknown>) => {
    setGone(g => [...g, id]);
    void run().then(refresh).catch(err => { setGone(g => g.filter(x => x !== id)); setNotice({ text: `The notice is back, it could not be dismissed. ${failure(err)}`, tone: "bad" }); });
  };
  // An event save changes the events, its reminder and the notices, nothing else: the other lists are not asked again.
  // The open event's own rule is marked old but not asked again: after "this and following" its key no longer exists.
  const refreshEvents = () => { void client.invalidateQueries({ queryKey: ["calendar", "event-rule"], refetchType: "none" }); return client.invalidateQueries({ queryKey: ["calendar"], predicate: q => ["events", "reminder", "status"].includes(q.queryKey[1] as string) }); };
  // shortcut: the undo recreates title, time and text only (not the reminder or notes), and a series is not undoable; upgrade when delete moves to the server as a trash.
  const deleted = (e: EventOut, scope: Scope) => {
    if (e.series_id) {
      const what = scope === "this" ? `the ${shortDay(e.start, e.all_day, zone)} occurrence of "${e.title}"` : scope === "following" ? `"${e.title}" from ${shortDay(e.start, e.all_day, zone)} on` : `all of "${e.title}"`;
      setNotice({ text: `Deleted ${what}. A repeating event can't be put back from here.` });
      return;
    }
    const at = e.calendar.indexOf("/");
    const back = () => createEvent(e.calendar.slice(0, at), e.calendar.slice(at + 1), { title: e.title, all_day: e.all_day, start: e.start, end: e.end, description: e.description, location: e.location, repeat: null, zone })
      .then(() => { setNotice({ text: `Put "${e.title}" back as a new event. Its guests, reminder and note are not restored.` }); return refreshEvents(); })
      .catch(err => setNotice({ text: `"${e.title}" could not be put back. ${failure(err)}`, tone: "bad" }));
    setNotice({ text: `Deleted "${e.title}". ${!e.invited && e.guests?.some(g => !g.organizer) && calendars.find(c => c.key === e.calendar)?.invites ? "The guests were sent a cancellation. " : ""}Undo brings back only its title, time, description and location.`, undo: () => void back() });
  };
  const calendars = events.data?.calendars ?? [];
  const q = options.query.trim().toLowerCase();
  const visible = (events.data?.events ?? []).map(e => { const m = moves.current.get(e.key); return m ? { ...e, start: m.start, end: m.end } : e; }).filter(e => kept.events && !hidden.has(e.calendar) && !(options.hideDeclined && e.status) && (!q || e.title.toLowerCase().includes(q)));
  const writable = Object.fromEntries(calendars.map(c => [c.key, c.writable && c.state === "ok"]));
  const colours = distinctColours(calendars);
  const names = Object.fromEntries(calendars.map(c => [c.key, c.name]));
  const toggle = (key: string) => setHidden(prev => { const n = new Set(prev); if (!n.delete(key)) n.add(key); keep("omnikrux.calendar.hidden", [...n]); return n; });
  const toggleKept = (k: keyof Kept) => setKept(prev => { const n = { ...prev, [k]: !prev[k] }; keep("omnikrux.calendar.kept", n); return n; });
  const overdue = (tasks.data?.tasks ?? []).filter(t => !t.done && t.due_date !== null && t.due_date < today).length;

  const setMove = (key: string, to: (Times & { job: number }) | null) => {
    if (to) moves.current.set(key, to);
    else moves.current.delete(key);
    redraw(n => n + 1);
  };
  // The event lands where it was dropped at once; the calendar is written in the background, one
  // move at a time, since a second move carries the times the first one wrote.
  const write = (e: EventOut, scope: Scope, next: Times, seen: Times, back?: Times, undoing = false, verb = "Moved") => {
    const job = ++jobs.current.last;
    setMove(e.key, { ...next, job });
    setNotice({ text: undoing ? `Put "${e.title}" back to ${whenText(next, e, zone)}.` : `${verb} "${e.title}" to ${whenText(next, e, zone)}.`, undo: back ? () => write(e, scope, back, next, undefined, true, verb) : undefined });
    const at = e.calendar.indexOf("/");
    jobs.current.pending += 1;
    jobs.current.chain = jobs.current.chain.then(async () => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      let timedOut = false;
      const skip = !moves.current.has(e.key); // an earlier move of this event failed and put it back
      const call = skip ? Promise.resolve() : editEvent(e.calendar.slice(0, at), e.calendar.slice(at + 1), e.id, { title: e.title, all_day: e.all_day, start: next.start, end: next.end, description: e.description, repeat: null, keep_text: true }, scope, seen);
      try {
        if (skip) return;
        // A request nobody answers fails into the rollback below, so it cannot hold up the moves after it.
        await Promise.race([
          call,
          new Promise<never>((_, no) => { timer = setTimeout(() => { timedOut = true; no(new Error("The calendar did not answer in time.")); }, MOVE_TIMEOUT); }),
        ]);
        jobs.current.done.push({ key: e.key, job });
      } catch (err) {
        // A conflict or any other refusal: nothing was written, so the event goes back to what the calendar has.
        setMove(e.key, null);
        if (timedOut) {
          // The call is not cancelled: it may still land, so look again once it ends.
          setNotice({ text: `"${e.title}" was not confirmed: the calendar did not answer in time, so the change may still have been saved.`, tone: "bad" });
          void call.catch(() => undefined).then(() => client.invalidateQueries({ queryKey: ["calendar", "events"] }));
        } else setNotice({ text: `"${e.title}" was not moved. ${failure(err)}`, tone: "bad" });
        void client.invalidateQueries({ queryKey: ["calendar", "events"] });
      } finally {
        clearTimeout(timer);
        // One refresh when the queue is empty; the moved events stay drawn where they were put until it arrives.
        if (--jobs.current.pending === 0) {
          const done = jobs.current.done.splice(0);
          await client.refetchQueries({ queryKey: ["calendar", "events"], type: "active" });
          // shortcut: when the reload fails the moves stay drawn and clear after the next move's reload; upgrade with a retry on the events query.
          if (client.getQueryCache().findAll({ queryKey: ["calendar", "events"], type: "active" }).some(q => q.state.status === "error")) {
            jobs.current.done.push(...done);
            setNotice({ text: "The calendar could not be reloaded, so moved events are shown where you put them.", tone: "bad" });
          } else for (const d of done) if (moves.current.get(d.key)?.job === d.job) setMove(d.key, null);
        }
      }
    });
  };
  const shift = (e: EventOut, days: number, minutes: number, resize: Resize, scope?: Scope, keyboard?: boolean) => {
    if (e.series_id && !scope) { opener.current = document.activeElement as HTMLElement | null; return setPick({ event: e, days, minutes, resize, keyboard }); }
    if (keyboard) refocus.current = e.key;
    const seen = { start: e.start, end: e.end };
    write(e, scope ?? "this", shiftedTimes(e, days, minutes, resize, zone), seen, scope === "all" ? undefined : seen, false, resize ? "Resized" : "Moved");
  };
  const step = (dir: 1 | -1) => setAnchor(a => (view === "month" ? shiftMonth(a, dir) : addDays(a, dir * span(view))));
  const needs = useNeeds("calendar", "operator", "Calendar");
  const data: ViewData = {
    zone, now, today, busy: view === "week" || view === "day" ? shownBusy : undefined, events: visible, colours, names, tasks: tasks.data?.tasks ?? [], work: work.items, onWork: (w: WorkItem) => swap(workPanel?.id === w.id, () => { setPanel(null); setWinPanel(null); setTaskPanel(null); setWorkPanel(w); }), keyDates: keyDates.data, onKeyDate: id => orAsk(() => { setTab("Key dates"); setOffId(id); }), windows: windows.data ?? [], windowsFailed: windows.isError, rota: oncall.isError ? undefined : (oncall.data?.shifts ?? []), pto: away, peopleNames, show: kept, query: options.query, writable, onShift: (e, days, minutes, resize, keyboard) => shift(e, days, minutes, resize, undefined, keyboard),
    onEvent: e => swap(panel?.event?.key === e.key, () => setPanel({ event: e })), onTask: t => swap(taskPanel?.task?.id === t.id, () => setTaskPanel({ task: t, column: t.column })), onWindow: w => swap(winPanel?.window?.id === w.id, () => setWinPanel({ window: w, kind: w.kind })), onPickDay: day => { setAnchor(day); setView("day"); }, onSlot: needs ? undefined : (day, time) => swap(false, () => setPanel({ event: null, slot: { day, time } })),
  };
  const search = options.query.trim();
  const nothing = !!search && !!events.data && !events.isPlaceholderData && !days.some(day => hasItems(data, day));
  const anyPanel = panel !== null || winPanel !== null || taskPanel !== null || workPanel !== null || pick !== null;
  const newSlot = () => (days.includes(today) && (view !== "month" || today.startsWith(month)) ? nextWorkHour(now, zone) : { day: view === "month" ? `${month}-01` : anchor, time: "09:00" });
  const loading = events.isPending;
  const latest = useRef({ step, setView, setAnchor, today, anyPanel, tab, newSlot, loading, needs });
  latest.current = { step, setView, setAnchor, today, anyPanel, tab, newSlot, loading, needs };
  // Calendar's own keys: w m d a for the views, t today, p and n for previous and next, c for a new event.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const c = latest.current;
      const el = e.target as HTMLElement | null;
      if (e.ctrlKey || e.metaKey || e.altKey || c.tab !== "Calendar" || c.anyPanel) return;
      if (el?.closest("input, textarea, select, [contenteditable='true'], [role='dialog'], [role='alertdialog'], [aria-modal='true']") || document.querySelector('[aria-modal="true"]')) return;
      const view = ({ w: "week", m: "month", d: "day", a: "agenda" } as Record<string, View>)[e.key];
      if (view) c.setView(view);
      else if (e.key === "t") c.setAnchor(c.today);
      else if (e.key === "p") c.step(-1);
      else if (e.key === "n") c.step(1);
      else if (e.key === "c") { if (!c.loading && !c.needs) setPanel({ event: null, slot: c.newSlot() }); }
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const settings = () => onOpenSettings("mail-accounts");
  // A list that failed to load (and has nothing older to show, so a form on screen keeps its typed text) is said so, never drawn as an empty one ("Nobody on call").
  const loadProblems = (lists: [string, { isError: boolean; data: unknown; error: unknown; refetch(): unknown }][]) => lists.filter(([, q]) => q.isError && q.data === undefined).map(([name, q]) => (
    <div key={name} className={styles.alert} data-tone="bad" role="alert"><div><b>{name} could not be loaded</b>{failure(q.error)}</div><button type="button" className={styles.btn} onClick={() => void q.refetch()}>Try again</button></div>
  ));
  const rotaProblems = loadProblems([["On-call shifts", oncall], ["Freezes and maintenance", allWindows], ["People", people]]);
  const boardProblems = loadProblems([["Tasks", tasks]]);
  const checklistProblems = loadProblems([["Checklists", checklists]]);
  const ptoProblems = loadProblems([["People", people], ["Days off", pto]]);
  const noticeBody = notice && (
    <>
      <span>{notice.text}</span>
      {notice.undo && <button type="button" className={styles.btn} onClick={() => { const u = notice.undo; setNotice(null); u?.(); }}>Undo</button>}
      <button type="button" className={styles.btn} onClick={() => setNotice(null)}>Dismiss</button>
    </>
  );

  return (
    <section className={styles.app} aria-label="Calendar">
      <div className={styles.top}>
        <div className={styles.views} role="tablist" aria-label="Calendar sections">
          {TABS.map(t => (
            <button key={t} role="tab" type="button" className={styles.tab} aria-selected={t === tab} ref={el => { if (t === tab) el?.scrollIntoView?.({ inline: "nearest", block: "nearest" }); }} onClick={() => { if (t !== tab) orAsk(() => setTab(t)); }}>
              {t}{t === "Board" && overdue > 0 && <span className={styles.badge}>{overdue} overdue</span>}
            </button>
          ))}
        </div>
      </div>
      {tab === "Calendar" && (
        <div className={styles.body}>
          <aside className={`${styles.island} ${styles.side}`} data-open={sideOpen} aria-label="Calendars and dates">
            <button type="button" className={`${styles.btn} ${styles.sideToggle}`} onClick={() => { setSideOpen(false); document.querySelector<HTMLElement>(`.${styles.sideToggle}[aria-expanded]`)?.focus(); }}>Close calendars</button>
            <button type="button" className={`${styles.btn} ${styles.btnPrimary} ${styles.newBtn}`} disabled={events.isPending || !!needs} title={needs ?? undefined} onClick={() => swap(false, () => { setSideOpen(false); setPanel({ event: null, slot: newSlot() }); })}>New event</button>
            <MiniMonth anchor={anchor} today={today} onMonth={by => setAnchor(a => shiftMonth(a, by))} onPick={(day, keyboard) => { setAnchor(day); if (!keyboard) setSideOpen(false); }} />
            <CalendarList loading={events.isPending} colours={colours} calendars={calendars} hidden={hidden} now={now} kept={kept} options={options} colleagues={colleagueList} shown={colleagues} onColleague={id => setColleagues(prev => { const n = new Set(prev); if (!n.delete(id)) n.add(id); return n; })} onToggle={toggle} onKept={toggleKept} onOptions={setOptions} onOpenSettings={settings} onRetry={() => void events.refetch()} />
          </aside>
          <div className={`${styles.island} ${styles.main} ${view === "day" ? styles.mainScroll : ""}`}>
            <div className={styles.alerts}>
              {work.notices.map(n => <p key={n} className={styles.hint} role="status">{n}</p>)}
              {status.data?.dropped.filter(d => !gone.includes(d.id)).map(d => (
                <div key={d.id} className={styles.alert} data-tone="warn"><div>{d.text}</div><button type="button" className={styles.btn} onClick={() => dismiss(d.id, () => dismissDropped(d.id))}>Dismiss</button></div>
              ))}
              {status.data?.reminder_problems.filter(r => !gone.includes(r.id)).map(r => (
                <div key={r.id} className={styles.alert} data-tone="bad" role="alert">
                  <div><b>A reminder could not be sent</b>{r.message ?? "No channel took it."} It was for: {r.title}.</div>
                  <button type="button" className={styles.btn} onClick={() => dismiss(r.id, () => reminderSeen(r.id))}>Dismiss</button>
                </div>
              ))}
              {events.data && !calendars.some(c => c.provider !== "team") && (
                <div className={styles.alert} data-tone="info">
                  <div><b>No calendars connected yet</b>{phone ? "Tasks, windows and on-call work without one." : <>Connect a calendar in Settings to see its events here. {calendars.length > 0 && "The Team calendar, "}tasks, maintenance windows and on-call already work without one.</>}</div>
                  <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} onClick={settings}>Open Settings</button>
                </div>
              )}
              {calendars.filter(c => c.state !== "ok").map(c => (
                <CalendarProblem key={c.key} c={c} hasEvents={visible.some(e => e.calendar === c.key)} now={now} onOpenSettings={settings} />
              ))}
              {loadProblems([["On-call shifts", oncall], ["Freezes and maintenance", windows], ["People", people], ["Days off", pto], ["Tasks", tasks]])}
              {events.isError && (
                <div className={styles.alert} data-tone="bad" role="alert"><div><b>Events could not be loaded</b>{failure(events.error)}</div><button type="button" className={styles.btn} onClick={() => void events.refetch()}>Try again</button></div>
              )}
            </div>
            <div className={styles.toolbar}>
              <button type="button" className={`${styles.btn} ${styles.sideToggle}`} aria-expanded={sideOpen} onClick={() => setSideOpen(o => !o)}>Calendars</button>
              <button type="button" className={styles.btn} onClick={() => setAnchor(today)}>Today</button>
              <button type="button" className={styles.btn} aria-expanded={finding} onClick={() => setFinding(f => !f)}>Find a time</button>
              <button type="button" className={`${styles.btn} ${styles.btnPrimary} ${styles.newNarrow}`} disabled={events.isPending || !!needs} title={needs ?? undefined} onClick={() => swap(false, () => setPanel({ event: null, slot: newSlot() }))}>Add event</button>
              <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Previous" onClick={() => step(-1)}>‹</button>
              <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label="Next" onClick={() => step(1)}>›</button>
              <h2 className={styles.range}>{heading(view, days, month)}</h2>
              {(events.isPlaceholderData || (events.data?.syncing && events.data.events.length === 0)) && <span className={styles.updating} role="status">Updating</span>}
              <div className={`${styles.seg} ${styles.push}`} role="group" aria-label="View">
                {VIEWS.map(([v, label]) => <button key={v} type="button" aria-pressed={view === v} title={`${label} (${v[0]})`} onClick={() => setView(v)}>{label}</button>)}
              </div>
            </div>
            {(view === "week" || view === "day") && <BusyNotice busy={shownBusy} />}
            {busyAll.isError && (colleagues.size > 0 || finding) && <div className={styles.alert} data-tone="warn" role="status"><div>Busy times could not be loaded, so colleagues are not shown as busy.</div></div>}
            {finding && <FindTime colleagues={colleagueList} calendars={calendars} zone={zone} today={today} onClose={() => setFinding(false)} onPick={(day, time, minutes) => { setFinding(false); swap(false, () => setPanel({ event: null, slot: { day, time, minutes } })); }} />}
            {search && !events.isPending && (
              <div className={styles.filtered} role="status">
                <span>{nothing ? `Nothing matches "${search}" in the ${days.length === 1 ? "day" : `${days.length} days`} shown.` : `Showing only what matches "${search}".`} Search covers the dates shown.</span>
                {view === "agenda" && nothing && !widen && <button type="button" className={styles.linkBtn} onClick={() => setWiden(true)}>Search the next 2 months</button>}
                <button type="button" className={styles.linkBtn} onClick={() => setOptions({ ...options, query: "" })}>Clear search</button>
              </div>
            )}
            {events.isPending ? (
              <div className={styles.scroll} aria-busy="true" aria-label="Loading events">
                <div className={styles.stack}>{[60, 90, 40, 75].map((w, i) => <div key={i} className={styles.skeleton} style={{ width: `${w}%` }} />)}</div>
              </div>
            ) : view === "month" ? <MonthView d={data} grid={days} month={month} />
              : view === "agenda" ? <div className={styles.scroll}><AgendaView d={data} days={days} /></div>
              : <WeekView d={data} days={days} />}
            {view === "day" && <DayNotes day={anchor} tasks={data.tasks} onTask={data.onTask} />}
          </div>
        </div>
      )}
      {needs && tab !== "Calendar" && tab !== "People and PTO" && <p className={styles.hint} role="note" style={{ margin: "0 18px 8px" }}>{needs}</p>}
      {tab === "Board" && (
        <div className={`${styles.island} ${styles.main}`}>
          {work.notices.map(n => <p key={n} className={styles.hint} role="status" style={{ margin: "8px 18px 0" }}>{n}</p>)}
          {boardProblems.length > 0 ? <div className={styles.alerts}>{boardProblems}</div> : tasks.isPending ? <div className={styles.scroll} aria-busy="true" aria-label="Loading tasks"><div className={styles.skeleton} style={{ width: "50%" }} /></div> : (
            <Board shifted={taskPanel !== null} work={work.items} onWork={w => swap(workPanel?.id === w.id, () => { setPanel(null); setWinPanel(null); setTaskPanel(null); setWorkPanel(w); })} tasks={data.tasks} today={today} onOpen={t => swap(taskPanel?.task?.id === t.id, () => setTaskPanel({ task: t, column: t.column }))} onNew={column => swap(false, () => setTaskPanel({ task: null, column: column ?? "" }))} onMoved={() => void refresh()} />
          )}
        </div>
      )}
      {tab === "Checklists" && <div className={`${styles.island} ${styles.main}`}>{checklistProblems.length > 0 ? <div className={styles.alerts}>{checklistProblems}</div> : <Checklists checklists={checklists.data ?? []} onChanged={() => void refresh()} />}</div>}
      {tab === "Key dates" && <div className={`${styles.island} ${styles.main}`}>{keyDates.isError ? <div className={styles.alerts}>{loadProblems([["Key dates", keyDates]])}</div> : <KeyDates keyDates={keyDates.data} open={offId} zone={zone} today={today} onChanged={() => void refresh()} />}</div>}
      {tab === "On call" && (
        <div className={`${styles.island} ${styles.main}`}>
          {rotaProblems.length > 0 ? <div className={styles.alerts}>{rotaProblems}</div> : <OnCall rota={data.rota ?? []} windows={allWindows.data ?? []} people={people.data ?? []} pto={myPto} away={pto.data ?? []} settings={oncallSettings.data} today={today} now={now} zone={zone}
            onWindow={w => swap(winPanel?.window?.id === w.id, () => setWinPanel({ window: w, kind: w.kind }))} onNewWindow={kind => swap(false, () => setWinPanel({ window: null, kind }))} onPeople={() => orAsk(() => setTab("People and PTO"))} onChanged={() => void refresh()} truncated={oncall.data?.truncated} />}
        </div>
      )}
      {tab === "People and PTO" && (
        <div className={`${styles.island} ${styles.main}`}>
          {ptoProblems.length > 0 ? <div className={styles.alerts}>{ptoProblems}</div> : <PeopleAndPto item={offId} people={people.data ?? []} pto={pto.data ?? []} settings={oncallSettings.data} rota={data.rota ?? []} today={today} now={now} zone={zone} onBack={() => setTab("On call")} onChanged={what => void (what === "people" ? refresh() : client.invalidateQueries({ queryKey: ["calendar", what] }))} />}
        </div>
      )}
      {pick && (
        <div className={styles.notice} role="alertdialog" aria-label="Which events?" onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); closePick(); } }}>
          <span>{pick.days === 0 ? "Move only this event, or all events in the series?" : "Moving to another day applies to this event only."}</span>
          <button type="button" className={styles.btn} onClick={() => { const p = pick; setPick(null); opener.current = null; shift(p.event, p.days, p.minutes, p.resize, "this", p.keyboard); }}>This event</button>
          {pick.days === 0 && <button type="button" className={styles.btn} onClick={() => { const p = pick; setPick(null); opener.current = null; shift(p.event, p.days, p.minutes, p.resize, "all", p.keyboard); }}>All events</button>}
          <button type="button" className={styles.btn} autoFocus onClick={closePick}>Cancel</button>
        </div>
      )}
      {/* The status region is always in the page, so a screen reader announces the text when it changes. */}
      <div role="status" onMouseEnter={() => setHold(true)} onMouseLeave={() => setHold(false)} onFocus={() => setHold(true)} onBlur={() => setHold(false)} className={notice && !pick && notice.tone !== "bad" ? styles.notice : undefined} style={notice && !pick && notice.tone !== "bad" ? undefined : { position: "absolute" }} data-tone={notice?.tone}>{notice && !pick && notice.tone !== "bad" && noticeBody}</div>
      {notice && !pick && notice.tone === "bad" && (
        <div className={styles.notice} role="alert" data-tone="bad">
          {noticeBody}
        </div>
      )}
      {panel && <EventPanel key={panel.event?.key ?? `new-${panel.slot?.day}-${panel.slot?.time}-${panel.slot?.minutes}`} calendars={calendars} none={events.data?.calendars.length === 0} event={panel.event} day={panel.slot?.day ?? anchor} time={panel.slot?.time} minutes={panel.slot?.minutes} zone={zone} channels={channels.data} onOpenChannels={() => onOpenSettings("channels")} onOpenSettings={settings} onClose={() => { clearLink(); setPanel(null); }} onChanged={() => void refreshEvents()} onDeleted={deleted} />}
      {winPanel && (
        <WindowPanel key={winPanel.window?.id ?? `new-${winPanel.kind}`} window={winPanel.window} live={[...(windows.data ?? []), ...(allWindows.data ?? [])].find(x => x.id === winPanel.window?.id)} kind={winPanel.kind} day={today} zone={zone} rota={data.rota ?? []} tasks={data.tasks} channels={channels.data}
          onOpenChannels={() => onOpenSettings("channels")} onClose={() => { clearLink(); setWinPanel(null); }} onChanged={() => void refresh()} />
      )}
      {workPanel && <WorkPanel item={workPanel} today={today} onClose={() => setWorkPanel(null)} />}
      {taskPanel && (
        <TaskPanel key={taskPanel.task?.id ?? `new-${taskPanel.column}`} task={taskPanel.task} column={taskPanel.column} labels={tasks.data?.labels ?? []} channels={channels.data}
          checklists={checklists.data ?? []} zone={zone} today={today} onOpenSettings={onOpenSettings} onClose={() => { clearLink(); setTaskPanel(null); }} onChanged={() => void refresh()} />
      )}
    </section>
  );
}
