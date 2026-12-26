export type Provider = "google" | "microsoft" | "caldav" | "imap" | "team";
export type CalendarState = "ok" | "sign_in_expired" | "need_missing" | "unreachable";

export interface CalendarOut {
  key: string; account_id: string; name: string; provider: Provider; address: string | null; colour: string | null;
  writable: boolean; state: CalendarState; message: string | null; updated_at: string | null;
  /** The calendar sends invites and answers itself. */
  invites?: boolean;
  /** Whose account it is: false when somebody shared it with you in full. */
  mine?: boolean;
}
export interface EventOut {
  key: string; calendar: string; id: string; series_id: string | null; title: string;
  start: string; end: string; all_day: boolean; description: string | null; status?: "declined" | "cancelled" | null;
  /** The provider's version of the event; sent back with an edit so a change made elsewhere is not overwritten. */
  etag?: string | null;
  location?: string | null;
  /** The series' rule, set only on the answer of `getEvent`: "custom" is a rule made elsewhere that is kept as it is. */
  repeat?: Repeat | "custom" | null; until?: string | null; count?: number | null;
  guests?: Guest[];
  /** Someone else organizes the event. */
  invited?: boolean;
  my_answer?: Answer | "none" | null;
}
export type Answer = "accepted" | "maybe" | "declined";
export interface Guest { address: string; name: string | null; answer: Answer | null; organizer: boolean; me: boolean }
/** A colleague's account shared "only when I am busy": blocks of time, nothing else. `unknown`: its calendar could not be read. */
export interface BusyAccount { id: string; name: string; owner_name: string; unknown: boolean; blocks: { start: string; end: string; all_day: boolean }[] }
export interface FindTimeIn { accounts: string[]; start: string; end: string; minutes: number; from_hour: number; to_hour: number; weekends: boolean; zone: string }
export interface FindTimeOut { slots: { start: string; end: string }[]; unknown: string[] }
export interface EventsOut { calendars: CalendarOut[]; events: EventOut[]; syncing?: boolean }
export type Repeat = "daily" | "weekly" | "monthly" | "yearly";
export type Scope = "this" | "following" | "all";
export interface EventIn { title: string; start: string; end: string; all_day: boolean; description: string | null; repeat: Repeat | null; until?: string | null; count?: number | null; location?: string | null; keep_text?: boolean; zone?: string; guests?: string[] }

/** A column key: todo, doing, waiting and done to begin with, then whatever the person made. */
export type Column = string;
/** `version` is the whole list's, the same on every column: sent back on save so a board changed elsewhere is not overwritten. */
export interface BoardColumn { key: string; name: string; version?: string }
export interface ColumnsIn { columns: { key: string | null; name: string }[]; move: Record<string, string>; version?: string }
export type WindowKind = "maintenance" | "code_freeze" | "maintenance_freeze";
export interface Step { text: string; done: boolean }
export type ReminderWhen = "day_before" | "hour_before" | "15_min_before" | "at_due" | "at";
export interface ReminderOut {
  id: string; when: ReminderWhen; time: string | null; at: string | null; channels: string[] | null; fire_at: string | null;
  state: "pending" | "sent" | "failed" | "late"; late: boolean; message: string | null; sent_at: string | null;
}
export interface ReminderIn { when: ReminderWhen; time: string | null; at: string | null; channels: string[] | null }
export interface TaskOut {
  id: string; title: string; column: Column; /** In the last column of the board. */ done: boolean; position: number; due_date: string | null; label: string | null; notes: string;
  steps: Step[]; checklist: { id: string } | null; reminder: ReminderOut | null;
  owner?: { id: string; name: string } | null;
  /** The mail this task was made from, an Email address. */
  link?: string | null;
  /** Set on the task that asks whether to keep a key date, while it waits for the answer. */
  key_date?: { id: string; name: string } | null;
  /** Changes with every edit or move; sent back on save so a task changed elsewhere is not overwritten. */
  version: number;
}
export interface TaskIn { title: string; column: Column; due_date: string | null; label: string | null; notes: string; steps: Step[]; version?: number; owner_id?: string | null }
export type Repeats = "never" | "monthly" | "yearly";
export interface KeyDateIn { name: string; date: string; repeats: Repeats; notice_days: number; owner_id: string | null; amount: string; link: string; note: string; version?: number }
export interface KeyDateOut extends Omit<KeyDateIn, "owner_id" | "version"> {
  id: string; version: number;
  /** The date less the days of notice. */
  last_day: string; owner: { id: string; name: string }; state: "active" | "done" | "cancelled"; task: { id: string } | null;
  /** Monitoring keeps the name, date, repeats and link of a managed date. */
  managed?: boolean;
}
export interface TasksOut { tasks: TaskOut[]; labels: string[]; more?: boolean }

export interface FreezeOut { version: string; id: string; kind: "code_freeze" | "maintenance_freeze"; title: string; notes: string; start_date: string; end_date: string; applies_to: string | null; exceptions: string | null }
export interface MaintenanceOut {
  version: string; id: string; kind: "maintenance"; title: string; notes: string; starts_at: string; ends_at: string; change_ref: string | null;
  systems: { name: string; impact: string }[]; linked_task_id: string | null; quiet?: boolean;
}
export type WindowOut = FreezeOut | MaintenanceOut;
export type Role = "primary" | "secondary";
/** `name` is a snapshot of the person's name; `override_of` is the shift this one covers part of. */
export interface ShiftOut { id: string; person_id: string | null; name: string; role: Role; override_of: string | null; starts_at: string; ends_at: string; added_at: string; version: string }
export interface ShiftIn { person_id: string; role: Role; starts_at: string; ends_at: string; version?: string }
export interface RotationIn { person_ids: string[]; role: Role; override_of?: string | null; starts_at: string; ends_at: string; repeat: { cycle_days: number; count: number } | null }
export interface PersonIn { name: string; email: string; phone: string; pager: string; role: string; version?: string }
/** `is_me` is the caller's own record. The allowance and approver come only for one's own record, for its approver and for Calendar admins; the accounts only for admins. */
export interface PersonOut extends PersonIn {
  id: string; version: string; is_me: boolean;
  pto_days?: number | null; national_days?: number | null; approver?: string | null;
  account_id?: string | null; approver_id?: string | null; time_off_version?: string;
}
export interface TimeOffIn { account_id: string | null; approver_id: string | null; pto_days: number | null; national_days: number | null; version?: string }
export type PtoKind = "vacation" | "national" | "sick" | "other";
export interface PtoIn { kind: PtoKind; start_date: string; end_date: string; note: string; version?: string }
/** All that others see of someone's approved days off: that the person is away. */
export interface AwayOut { id: string; person_id: string; start_date: string; end_date: string }
/** Days off in full: only for the person, their approver and Calendar admins. `on_call` and `also_away` come only on a request the caller can answer. */
export interface PtoOut extends AwayOut {
  kind: PtoKind; note: string; version: string; state: "requested" | "approved" | "rejected"; reason: string; decided_by: string | null; mine: boolean;
  on_call?: Role[]; also_away?: string[];
}
export interface OncallSettings { handover: string; pto_days: number | null; national_days: number | null }

export interface StatusOut {
  zone: string;
  dropped: { id: string; text: string; created_at: string }[];
  reminder_problems: { id: string; target_kind: string; target_key: string; title: string; fire_at: string | null; message: string | null }[];
}
export interface ChannelOut { id: string; kind: string; name: string; is_default: boolean }
export interface ChannelsOut { channels: ChannelOut[]; default_id: string | null }
export interface NoteOut { text: string; updated_at: string | null; version: string }

export interface Schedule {
  every: "day" | "week" | "month" | "quarter" | "custom"; day: number; due_after_days: number;
  every_n?: number; every_unit?: "day" | "week" | "month" | "weekdays" | null; weekdays?: number[] | null;
}
export interface ChecklistIn { title: string; label: string | null; steps: { text: string; done: boolean }[]; schedule: Schedule; during_freeze: boolean; version?: string }
export interface ChecklistOut extends ChecklistIn {
  version: string; id: string; next: string; last: { occurrence: string; state: string; task_id: string | null } | null;
}

export interface WindowIn {
  kind: WindowKind; title: string; starts_at?: string; ends_at?: string; start_date?: string; end_date?: string;
  change_ref?: string | null; systems?: { name: string; impact: string }[]; applies_to?: string | null; exceptions?: string | null;
  linked_task_id?: string | null; quiet?: boolean; notes: string; version?: string;
}

export interface InviteChoice { account_id: string; calendar_id: string; name: string; account: string }
export interface InviteCalendarOut { current: { account_id: string; calendar_id: string; name: string } | null; chosen_elsewhere?: boolean; choices: InviteChoice[]; unavailable: string[]; connected: number }
