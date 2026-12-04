export type Provider = "google" | "microsoft" | "caldav" | "imap";
export type CalendarState = "ok" | "sign_in_expired" | "need_missing" | "unreachable";

export interface CalendarOut {
  key: string; account_id: string; name: string; provider: Provider; address: string | null; colour: string | null;
  writable: boolean; state: CalendarState; message: string | null; updated_at: string | null;
}
export interface EventOut {
  key: string; calendar: string; id: string; series_id: string | null; title: string;
  start: string; end: string; all_day: boolean; description: string | null; status?: "declined" | "cancelled" | null;
  /** The provider's version of the event; sent back with an edit so a change made elsewhere is not overwritten. */
  etag?: string | null;
}
export interface EventsOut { calendars: CalendarOut[]; events: EventOut[]; syncing?: boolean }
export type Repeat = "daily" | "weekly" | "monthly" | "yearly";
export type Scope = "this" | "all";
export interface EventIn { title: string; start: string; end: string; all_day: boolean; description: string | null; repeat: Repeat | null; keep_text?: boolean; zone?: string }

/** A column key: todo, doing, waiting and done to begin with, then whatever the person made. */
export type Column = string;
export interface BoardColumn { key: string; name: string }
export interface ColumnsIn { columns: { key: string | null; name: string }[]; move: Record<string, string> }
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
  /** Changes with every edit or move; sent back on save so a task changed elsewhere is not overwritten. */
  version: number;
}
export interface TaskIn { title: string; column: Column; due_date: string | null; label: string | null; notes: string; steps: Step[]; version?: number }
export interface TasksOut { tasks: TaskOut[]; labels: string[] }

export interface FreezeOut { id: string; kind: "code_freeze" | "maintenance_freeze"; title: string; notes: string; start_date: string; end_date: string; applies_to: string | null; exceptions: string | null }
export interface MaintenanceOut {
  id: string; kind: "maintenance"; title: string; notes: string; starts_at: string; ends_at: string; change_ref: string | null;
  systems: { name: string; impact: string }[]; linked_task_id: string | null;
}
export type WindowOut = FreezeOut | MaintenanceOut;
export interface ShiftOut { id: string; name: string; starts_at: string; ends_at: string; added_at: string }
export interface ShiftIn { name: string; starts_at: string; ends_at: string }
export interface RotationIn extends ShiftIn { names: string[]; repeat: { cycle_days: number; count: number } | null }

export interface StatusOut {
  zone: string;
  dropped: { id: string; text: string; created_at: string }[];
  reminder_problems: { id: string; target_kind: string; target_key: string; title: string; fire_at: string | null; message: string | null }[];
}
export interface ChannelOut { id: string; kind: string; name: string; is_default: boolean }
export interface ChannelsOut { channels: ChannelOut[]; default_id: string | null }
export interface NoteOut { text: string; updated_at: string | null }

export interface Schedule {
  every: "day" | "week" | "month" | "quarter" | "custom"; day: number; due_after_days: number;
  every_n?: number; every_unit?: "day" | "week" | "month" | "weekdays" | null; weekdays?: number[] | null;
}
export interface ChecklistIn { title: string; label: string | null; steps: { text: string; done: boolean }[]; schedule: Schedule; during_freeze: boolean }
export interface ChecklistOut extends ChecklistIn {
  id: string; next: string; last: { occurrence: string; state: string; task_id: string | null } | null;
}

export interface WindowIn {
  kind: WindowKind; title: string; starts_at?: string; ends_at?: string; start_date?: string; end_date?: string;
  change_ref?: string | null; systems?: { name: string; impact: string }[]; applies_to?: string | null; exceptions?: string | null;
  linked_task_id?: string | null; notes: string;
}

export interface InviteChoice { account_id: string; calendar_id: string; name: string; account: string }
export interface InviteCalendarOut { current: { account_id: string; calendar_id: string; name: string } | null; choices: InviteChoice[]; unavailable: string[]; connected: number }
