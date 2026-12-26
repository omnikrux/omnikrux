import { deleteEmpty, fail, getJson, postEmpty, postJson, putJson } from "../../api/http";
import type {
  Answer, BusyAccount, FindTimeIn, FindTimeOut,
  KeyDateIn,
  KeyDateOut,
  ChecklistIn, ChecklistOut, WindowIn,
  ChannelsOut, InviteCalendarOut, EventIn, EventOut, EventsOut, NoteOut, ReminderIn, ReminderOut, RotationIn, PersonIn, PersonOut, AwayOut, PtoIn, PtoOut, TimeOffIn, OncallSettings, Scope, ShiftIn, ShiftOut, StatusOut, TaskIn, TaskOut, TasksOut, Column, BoardColumn, ColumnsIn, WindowOut,
} from "./types";

const BASE = "/api/calendar";
const enc = encodeURIComponent;

export const listEvents = (start: string, end: string) => getJson<EventsOut>(`${BASE}/events?start=${enc(start)}&end=${enc(end)}`);
export const listBusy = (start: string, end: string) => getJson<{ accounts: BusyAccount[] }>(`${BASE}/busy?start=${enc(start)}&end=${enc(end)}`);
export const findTime = (body: FindTimeIn) => postJson<FindTimeOut>(`${BASE}/find-time`, body);
export const getEvent = (account_id: string, calendar_id: string, event_id: string) =>
  getJson<EventOut>(`${BASE}/events/one?account_id=${enc(account_id)}&calendar_id=${enc(calendar_id)}&event_id=${enc(event_id)}`);
export const createEvent = (account_id: string, calendar_id: string, event: EventIn) => postJson<EventOut>(`${BASE}/events`, { account_id, calendar_id, event });
/** `seen` is the start and end the person saw: when the server has a different time now, the edit is refused (a conflict). */
export const editEvent = (account_id: string, calendar_id: string, event_id: string, event: EventIn, scope: Scope, seen?: { start: string; end: string }, etag?: string | null) =>
  putJson<EventOut>(`${BASE}/events`, { account_id, calendar_id, event_id, event, scope, ...(seen ? { seen } : {}), ...(etag ? { etag } : {}) });
export const removeEvent = (account_id: string, calendar_id: string, event_id: string, scope: Scope) =>
  postEmpty(`${BASE}/events/delete`, { account_id, calendar_id, event_id, scope });
export const answerEvent = (account_id: string, calendar_id: string, event_id: string, answer: Answer, scope: Scope) =>
  postJson<EventOut>(`${BASE}/events/answer`, { account_id, calendar_id, event_id, answer, scope });
export const suggestGuests = (query: string) => postJson<{ guests: { address: string; events: number }[] }>(`${BASE}/guests/suggest`, { query });

/** Open tasks and done ones of the last 30 days; `done: "older"` asks for the older done ones instead. */
export const listTasks = (due_from?: string, due_to?: string, done?: "older", offset = 0) => {
  const q = [due_from && `due_from=${due_from}`, due_to && `due_to=${due_to}`, done && `done=${done}`, offset > 0 && `offset=${offset}`].filter(Boolean).join("&");
  return getJson<TasksOut>(`${BASE}/tasks${q ? `?${q}` : ""}`);
};
export const createTask = (body: TaskIn) => postJson<TaskOut>(`${BASE}/tasks`, body);
export const updateTask = (id: string, body: TaskIn) => putJson<TaskOut>(`${BASE}/tasks/${enc(id)}`, body);
export const listColumns = () => getJson<BoardColumn[]>(`${BASE}/columns`);
export const saveColumns = (body: ColumnsIn) => putJson<BoardColumn[]>(`${BASE}/columns`, body);
export const moveTask = (id: string, column: Column) => postJson<TaskOut>(`${BASE}/tasks/${enc(id)}/move`, { column });
export const removeTask = (id: string) => deleteEmpty(`${BASE}/tasks/${enc(id)}`);

export const setReminder = (target_kind: "task" | "event" | "window", target_key: string, reminder: ReminderIn | null) =>
  putJson<ReminderOut | null>(`${BASE}/reminders`, { target_kind, target_key, reminder });
/** Asks the server whether a task's reminder would be accepted, before the task is saved. */
export const checkTaskReminder = (reminder: ReminderIn, due_date: string | null) => postEmpty(`${BASE}/reminders/check`, { reminder, due_date });
export const reminderSeen = (id: string) => postEmpty(`${BASE}/reminders/${enc(id)}/seen`);

export const listWindows = (from: string, to: string) => getJson<WindowOut[]>(`${BASE}/windows?from=${enc(from)}&to=${enc(to)}`);
/** Shifts that touch the window `from` to `to` (days); move the window to see others. */
export async function listOncall(from: string, to: string): Promise<{ shifts: ShiftOut[]; truncated: boolean }> {
  const res = await fetch(`${BASE}/oncall?from=${enc(from)}&to=${enc(to)}`);
  if (!res.ok) return fail(res);
  // The server cuts the list at 2000 shifts and says so in this header.
  return { shifts: (await res.json()) as ShiftOut[], truncated: res.headers?.get("X-Truncated") === "1" };
}
export const getStatus = () => getJson<StatusOut>(`${BASE}/status`);
export const dismissDropped = (id: string) => deleteEmpty(`${BASE}/status/dropped/${enc(id)}`);
export const getChannels = () => getJson<ChannelsOut>(`${BASE}/channels`);
export const putZone = (zone: string) => putJson<{ zone: string }>(`${BASE}/zone`, { zone, explicit: true });

export const getNote = (kind: "day" | "event", key: string) => getJson<NoteOut>(`${BASE}/notes?kind=${kind}&key=${enc(key)}`);
export const saveNote = (kind: "day" | "event", key: string, text: string, version?: string) => putJson<NoteOut>(`${BASE}/notes`, { kind, key, text, version });

export const listChecklists = () => getJson<ChecklistOut[]>(`${BASE}/checklists`);

export const getReminder = (target_kind: "task" | "event" | "window", target_key: string) =>
  getJson<ReminderOut | null>(`${BASE}/reminders?target_kind=${target_kind}&target_key=${enc(target_key)}`);

export const createChecklist = (body: ChecklistIn) => postJson<ChecklistOut>(`${BASE}/checklists`, body);
export const updateChecklist = (id: string, body: ChecklistIn) => putJson<ChecklistOut>(`${BASE}/checklists/${enc(id)}`, body);
export const removeChecklist = (id: string) => deleteEmpty(`${BASE}/checklists/${enc(id)}`);
export const listKeyDates = () => getJson<KeyDateOut[]>(`${BASE}/key-dates`);
export const createKeyDate = (body: KeyDateIn) => postJson<KeyDateOut>(`${BASE}/key-dates`, body);
export const updateKeyDate = (id: string, body: KeyDateIn) => putJson<KeyDateOut>(`${BASE}/key-dates/${enc(id)}`, body);
export const removeKeyDate = (id: string) => deleteEmpty(`${BASE}/key-dates/${enc(id)}`);
export const decideKeyDate = (id: string, task_id: string, answer: "kept" | "cancelled") => postJson<KeyDateOut>(`${BASE}/key-dates/${enc(id)}/decide`, { task_id, answer });
export const quietNames = (names: string[]) => getJson<{ allowed: boolean; known: string[] }>(`${BASE}/windows/quiet?${names.map(n => `name=${enc(n)}`).join("&")}`);
export const createWindow = (body: WindowIn) => postJson<WindowOut>(`${BASE}/windows`, body);
export const updateWindow = (id: string, body: WindowIn) => putJson<WindowOut>(`${BASE}/windows/${enc(id)}`, body);
export const removeWindow = (id: string) => deleteEmpty(`${BASE}/windows/${enc(id)}`);
export const addShifts = (body: RotationIn) => postJson<ShiftOut[]>(`${BASE}/oncall`, body);
export const updateShift = (id: string, body: ShiftIn) => putJson<ShiftOut>(`${BASE}/oncall/${enc(id)}`, body);
export const removeShift = (id: string) => deleteEmpty(`${BASE}/oncall/${enc(id)}`);
export const listPeople = () => getJson<PersonOut[]>(`${BASE}/people`);
export const addPerson = (body: PersonIn) => postJson<PersonOut>(`${BASE}/people`, body);
export const updatePerson = (id: string, body: PersonIn) => putJson<PersonOut>(`${BASE}/people/${enc(id)}`, body);
export const removePerson = (id: string) => deleteEmpty(`${BASE}/people/${enc(id)}`);
/** The accounts a Calendar admin can join to a person or set as approver. */
export const listTeam = () => getJson<{ id: string; name: string }[]>(`${BASE}/team`);
export const setTimeOff = (id: string, body: TimeOffIn) => putJson<Partial<PersonOut>>(`${BASE}/people/${enc(id)}/time-off`, body);
export const listPto = () => getJson<(AwayOut | PtoOut)[]>(`${BASE}/pto`);
export const decidePto = (id: string, body: { approve: boolean; reason: string; version: string }) => postJson<PtoOut>(`${BASE}/pto/${enc(id)}/decide`, body);
export const addPto = (body: PtoIn) => postJson<PtoOut>(`${BASE}/pto`, body);
export const updatePto = (id: string, body: PtoIn) => putJson<PtoOut>(`${BASE}/pto/${enc(id)}`, body);
export const removePto = (id: string) => deleteEmpty(`${BASE}/pto/${enc(id)}`);
export const getOncallSettings = () => getJson<OncallSettings>(`${BASE}/oncall-settings`);
export const putOncallSettings = (body: Pick<OncallSettings, "handover">) => putJson<OncallSettings>(`${BASE}/oncall-settings`, body);

export const getInviteCalendar = () => getJson<InviteCalendarOut>(`${BASE}/invite-calendar`);
export const putInviteCalendar = (choice: { account_id: string; calendar_id: string } | null) =>
  putJson<unknown>(`${BASE}/invite-calendar`, choice ?? { account_id: null, calendar_id: null });

/** C21: links without sign-in. `boards` is null for someone who may not make board links. */
export type LinkPart = "tasks" | "oncall" | "daysoff" | "team";
export interface LinkOut { id: string; kind: "feed" | "board"; parts: LinkPart[]; title: string; ends_at: string | null; created_at: string; last_used_at: string | null }
export const listLinks = () => getJson<{ feed: LinkOut | null; boards: LinkOut[] | null }>(`${BASE}/links`);
/** The answer holds the secret once; it is never shown again. */
export const makeLink = (body: { kind: "feed"; parts: LinkPart[] } | { kind: "board"; title: string; days: number }) => postJson<LinkOut & { secret: string }>(`${BASE}/links`, body);
export const removeLink = (id: string) => deleteEmpty(`${BASE}/links/${enc(id)}`);
