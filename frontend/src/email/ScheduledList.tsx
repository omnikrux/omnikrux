import { localZone } from "./when";
import type { MailAccount, ScheduledJob } from "./api";
import s from "./EmailApp.module.css";

/** A job's time, always in this person's own zone (named once under the title). */
export function dueIn(job: ScheduledJob): string {
  return new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(job.due_at)).replace(",", "");
}
const BADGE = { pending: ["Waiting", "info"], missed: ["Missed", "warning"], failed: ["Failed", "danger"] } as const;

/** The Scheduled page: one row per mail, what it is and when, then what can be done with it. */
export function ScheduledList({ jobs, accounts, busy, editing, needs, onRead, onSendNow, onChange, onEdit, onDiscard, onWrite }: {
  jobs: ScheduledJob[]; accounts: MailAccount[]; busy: number[]; editing: boolean; needs: string | null;
  onRead(j: ScheduledJob): void; onSendNow(j: ScheduledJob): void; onChange(j: ScheduledJob): void; onEdit(j: ScheduledJob): void; onDiscard(j: ScheduledJob): void; onWrite(): void;
}) {
  const many = accounts.length > 1;  // the mailbox is only named when there is a choice
  if (jobs.length === 0) return (
    <div className={s.empty}>
      <p>Nothing is scheduled. Write a mail and choose Send later.</p>
      <button type="button" className={s.primary} disabled={Boolean(needs) || editing} title={needs ?? undefined} onClick={onWrite}>Write</button>
      {needs && <p className={s.dim}>{needs}</p>}
    </div>
  );
  return (
    <>
      <p className={s.jobsHead}>Times are in your time zone, {localZone()}.</p>
      <ul className={s.plain_list}>
        {jobs.map((j) => {
          const [label, tone] = BADGE[j.state];
          const name = j.subject || "(no subject)";
          const off = Boolean(needs) || busy.includes(j.id);
          const unsure = Boolean(j.unsure);  // it may have gone out: only Edit and Discard are safe
          const why = needs ?? (unsure ? "It may already have been sent. Check Sent first." : undefined);
          const from = many ? accounts.find((a) => a.id === j.account_id)?.address : undefined;
          return (
            <li key={j.id} className={s.job}>
              <div><button type="button" className={s.jobSubject} aria-label={`Read: ${name}`} onClick={() => onRead(j)}>{name}</button></div>
              <div className={s.jobMeta}>
                <span className={s.badge} data-tone={tone}>{label}</span>
                {j.to && <span>To {j.to}</span>}
                {from && <span>from {from}</span>}
                <span>{j.state === "pending" ? "Sends" : "Was due"} {dueIn(j)}</span>
              </div>
              {j.state !== "pending" && j.reason && <p className={s.jobReason} id={`job-why-${j.id}`}>{j.reason}</p>}
              <div className={s.jobButtons}>
                <button type="button" className={s.ghost} disabled={off || unsure} title={why} aria-describedby={unsure ? `job-why-${j.id}` : undefined} aria-label={`${j.state === "failed" ? "Try again" : "Send now"}: ${name}`} onClick={() => onSendNow(j)}>{j.state === "failed" ? "Try again" : "Send now"}</button>
                <button type="button" className={s.ghost} disabled={off || unsure} title={why} aria-describedby={unsure ? `job-why-${j.id}` : undefined} aria-label={`Change time: ${name}`} onClick={() => onChange(j)}>Change time</button>
                <button type="button" className={s.ghost} disabled={off || editing} title={needs ?? undefined} aria-label={`Edit: ${name}`} onClick={() => onEdit(j)}>Edit</button>
                <button type="button" className={s.discard} disabled={off} title={needs ?? undefined} aria-label={`Discard: ${name}`} onClick={() => onDiscard(j)}>Discard</button>
              </div>
            </li>
          );
        })}
      </ul>
    </>
  );
}
