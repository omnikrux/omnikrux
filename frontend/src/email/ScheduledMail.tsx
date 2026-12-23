import { useQuery } from "@tanstack/react-query";
import { api, words, type ScheduledJob } from "./api";
import { Dialog } from "./Dialog";
import { MessageBody } from "./MessageBody";
import s from "./EmailApp.module.css";

/** A scheduled mail, read only: it stays as it was saved until it goes out or is discarded. */
export function ScheduledMail({ job, due, onClose }: { job: ScheduledJob; due: string; onClose(): void }) {
  const q = useQuery({ queryKey: ["email", "scheduled-mail", job.account_id, job.draft_id], queryFn: () => api.thread(job.account_id, job.draft_id, { ids: [job.draft_id] }), retry: false });
  const m = q.data?.messages.at(-1);
  return (
    <Dialog label={job.subject || "(no subject)"} onClose={onClose} wide>
      <h2 className={s.dialogTitle}>{job.subject || "(no subject)"}</h2>
      <p className={s.dim}>{job.state !== "pending" ? `Not sent: it was due at ${due}` : `Due at ${due}`}{job.to ? `. To ${job.to}` : ""}</p>
      {q.isError && <p className={s.error} role="alert">{words(q.error)}</p>}
      {!m && !q.isError && <p className={s.empty} role="status">Opening the mail…</p>}
      {m && (m.error ? <p className={s.error} role="alert">{m.error}</p> : <MessageBody message={{ ...m, blocked_images: 0 }} imagesShown={false} onShowImages={() => {}} />)}
      <div className={s.actions}><button type="button" className={s.ghost} data-first onClick={onClose}>Close</button></div>
    </Dialog>
  );
}
