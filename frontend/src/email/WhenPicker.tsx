import { useMemo, useState } from "react";
import { useNow } from "../hooks/useNow";
import { Dialog } from "./Dialog";
import { fromInputs, localZone, whenOptions, whenText, type WhenKind } from "./when";
import s from "./EmailApp.module.css";

const HINT = {
  snooze: () => "The conversation leaves your inbox and comes back on top at that time.",
  later: (address: string) => `Sends from ${address} at that time. Until then it waits in Scheduled.`,
};

/** Quick choices and a custom date and time; `onPick` does the work and may throw words. */
export function WhenPicker({ kind, address, onPick, onCancel, now: fixed, initial, move }: {
  kind: WhenKind; address?: string; initial?: Date; move?: boolean; onPick(at: Date): Promise<void>; onCancel(): void; now?: Date;  // now: fixed by tests; otherwise the clock moves and the quick choices follow
}) {
  const ticking = useNow(30000);
  const now = fixed ?? ticking;
  const options = useMemo(() => whenOptions(now, kind), [now, kind]);
  const [label, setLabel] = useState<string | null>(null);  // by label: the choice follows the moving clock
  const chosen = options.find((o) => o.label === label)?.at ?? null;
  // a time given to start from (Change time) shows in the date and time boxes, when it is still ahead
  const start = initial && initial.getTime() > Date.now() ? initial : null;
  const two = (n: number) => String(n).padStart(2, "0");
  const [date, setDate] = useState(start ? `${start.getFullYear()}-${two(start.getMonth() + 1)}-${two(start.getDate())}` : "");
  const [time, setTime] = useState(start ? `${two(start.getHours())}:${two(start.getMinutes())}` : "09:00");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const custom = fromInputs(date, time);
  const at = date ? custom : chosen;
  const past = !!at && at.getTime() <= Date.now();
  const confirm = async () => {
    if (!at || past) return;
    setBusy(true); setError(null);
    try { await onPick(at); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not set that time."); setBusy(false); }
  };
  const title = kind === "snooze" ? "Snooze" : move ? "Change time" : "Send later";
  return (
    <Dialog label={title} onClose={onCancel}>
      <h2 className={s.dialogTitle}>{title}</h2>
      <p className={s.hint}>{HINT[kind](address ?? "")}</p>
      <div className={s.options} role="group" aria-label="Quick choices">
        {options.map((o, i) => (
          <button key={o.label} type="button" data-first={i === 0 ? "" : undefined} className={s.option}
            aria-pressed={!date && label === o.label} onClick={() => { setDate(""); setLabel(o.label); setError(null); }}>
            <span>{o.label}</span><span className={s.dim}>{whenText(o.at)}</span>
          </button>
        ))}
      </div>
      <div className={s.row}>
        <label className={s.field}>Pick a date<input type="date" value={date} onChange={(e) => { setDate(e.target.value); setError(null); }} /></label>
        <label className={s.field}>Time<input type="time" value={time} onChange={(e) => setTime(e.target.value)} /></label>
      </div>
      <p className={s.hint}>Times are in your time zone, {localZone()}.</p>
      {(past || error) && <p className={s.error} role="alert">{past ? "Pick a time in the future." : error}</p>}
      <div className={s.actions}>
        <button type="button" className={s.ghost} onClick={onCancel}>Cancel</button>
        <button type="button" className={s.primary} disabled={!at || past || busy} onClick={() => void confirm()}>
          {busy ? (kind === "snooze" ? "Snoozing…" : move ? "Changing…" : "Scheduling…") : at ? `${kind === "snooze" ? "Snooze until" : move ? "Send at" : "Schedule for"} ${whenText(at)}` : kind === "snooze" ? "Snooze" : "Schedule"}
        </button>
      </div>
    </Dialog>
  );
}
