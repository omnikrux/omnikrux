import type { ChannelsOut, ReminderIn, ReminderOut, ReminderWhen } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import { invalidProps, type FormError } from "../Panel";
import { fromZoned, zonedParts } from "../time";

const two = (n: number) => String(n).padStart(2, "0");
const toLocal = (iso: string | null, zone: string) => { if (!iso) return ""; const p = zonedParts(new Date(iso), zone); return `${p.y}-${two(p.m)}-${two(p.d)}T${two(p.h)}:${two(p.min)}`; };
const toUtc = (local: string, zone: string) => {
  if (!local) return null;
  const [y, m, d, h, min] = local.split(/[-T:]/).map(Number);
  return fromZoned(y, m, d, h, min, zone).toISOString().replace(/\.\d{3}Z$/, "Z");
};

interface Props {
  value: ReminderIn | null;
  channels: ChannelsOut | undefined;
  anchor: "task" | "event" | "window";
  /** A task without a due date has nothing to count back from. */
  hasDate: boolean;
  zone: string;
  /** All-day events have no hour to count back from. */
  allDay?: boolean;
  /** The panel's current error, so the date field can say it is the one at fault. */
  error?: FormError | null;
  onChange(value: ReminderIn | null): void;
  onOpenChannels(): void;
}

/** The default for a new reminder: the day before at 09:00, through the hub's default channel. */
export const defaultReminder = (channels: ChannelsOut | undefined): ReminderIn => ({
  when: "day_before", time: "09:00", at: null, channels: channels?.default_id ? [channels.default_id] : null,
});

/** What is wrong with a reminder before anything is saved, or null. */
export function reminderProblem(value: ReminderIn | null, now = new Date()): FormError | null {
  if (value?.when !== "at") return null;
  if (!value.at) return { field: "rem-at", text: "Pick a date and time for the reminder, or choose No reminder." };
  if (new Date(value.at) <= now) return { field: "rem-at", text: "That reminder time has already passed. Pick a later time." };
  return null;
}

export default function ReminderPicker({ value, channels, anchor, hasDate, zone, allDay, error, onChange, onOpenChannels }: Props) {
  const time = value?.time ?? "09:00";
  const relative = anchor === "task" ? hasDate : true;
  const at = anchor === "task" ? "At the due time" : "At the start";
  const options: [ReminderWhen | "", string, boolean][] = [
    ["day_before", `1 day before, ${time}`, relative], ["hour_before", "1 hour before", relative && !allDay], ["15_min_before", "15 minutes before", relative && !allDay],
    ["at_due", at, relative], ["at", "Pick a date and time", true], ["", "No reminder", true],
  ];
  const set = (patch: Partial<ReminderIn>) => value && onChange({ ...value, ...patch });
  const picked = new Set(value?.channels ?? []);
  const toggle = (id: string) => { const n = new Set(picked); if (!n.delete(id)) n.add(id); set({ channels: [...n] }); };
  return (
    <fieldset className={styles.field} style={{ border: "1px solid var(--rule)", borderRadius: 6 }}>
      <legend>Reminder</legend>
      <label htmlFor="rem-when">When</label>
      <select id="rem-when" value={value?.when ?? ""} onChange={e => onChange(e.target.value ? { ...(value ?? defaultReminder(channels)), when: e.target.value as ReminderWhen } : null)}>
        {options.map(([v, l, ok]) => <option key={v} value={v} disabled={!ok}>{l}</option>)}
      </select>
      {!relative && <span className={styles.hint}>Pick a due date first.</span>}
      {value?.when === "day_before" && (<><label htmlFor="rem-time">Time</label><DateField id="rem-time" mode="time" zone={zone} value={time} onChange={v => set({ time: v || "09:00" })} /></>)}
      {value?.when === "at" && (<><label htmlFor="rem-at">Date and time</label><DateField id="rem-at" mode="datetime" zone={zone} {...invalidProps(error ?? null, "rem-at")} value={toLocal(value.at, zone)} onChange={v => set({ at: toUtc(v, zone) })} /></>)}
      {value && (
        <>
          <span>Send through</span>
          {(channels?.channels ?? []).map(c => c.kind === "omnikrux"
            ? <label key={c.id} className={styles.switch}><input type="checkbox" checked disabled />OmniKrux (always on)</label>
            : <label key={c.id} className={styles.switch}><input type="checkbox" checked={picked.has(c.id)} onChange={() => toggle(c.id)} />{c.name}{c.is_default ? " (Default)" : ""}</label>)}
          <span className={styles.hint}>Channels are managed in <button type="button" className={styles.link} onClick={onOpenChannels}>Settings</button>.</span>
        </>
      )}
    </fieldset>
  );
}

export const reminderIn = (r: ReminderOut | null | undefined): ReminderIn | null => (r ? { when: r.when, time: r.time, at: r.at, channels: r.channels } : null);
