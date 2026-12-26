import { useState } from "react";
import { Dialog } from "./Dialog";
import { OwnerPicker } from "../features/people/OwnerPicker";
import { failure, postJson } from "../api/http";
import s from "./EmailApp.module.css";

/** The task's link back to the mail: the same address the Email app opens a mail from. */
export const mailLink = (account: string, thread: string) => `#/email/inbox?open=${encodeURIComponent(`${account}|${thread}`)}`;
const today = () => new Date().toLocaleDateString("en-CA");

/** Make a Calendar task from the open mail. Only the title, due date and owner leave Email, never the mail text. */
export function TaskFromMail({ account, thread, subject, onClose, onDone }: { account: string; thread: string; subject: string; onClose(): void; onDone(text: string): void }) {
  const [title, setTitle] = useState(subject.trim().slice(0, 200) || "(no subject)");
  const [due, setDue] = useState(today());
  const [owner, setOwner] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    if (!title.trim()) { setError("Give the task a title."); return; }
    setBusy(true); setError(null);
    try {
      await postJson("/api/calendar/tasks", { title: title.trim(), due_date: due || null, ...(owner ? { owner_id: owner } : {}), link: mailLink(account, thread) });
      onDone("Task made in Calendar");
    } catch (e) { setError(failure(e)); setBusy(false); }  // what was typed stays
  };
  return (
    <Dialog label="Make a task" onClose={onClose} onSubmit={save}>
      <h2 className={s.dialogTitle}>Make a task</h2>
      <p>Everyone who can open Calendar sees this title.</p>
      {error && <p className={s.errorTop} role="alert">{error}</p>}
      <label className={s.field}>Title<input data-first maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
      <label className={s.field}>Due date<input type="date" value={due} onChange={(e) => setDue(e.target.value)} /></label>
      <OwnerPicker name="owner" optional className={s.field} onPick={setOwner} />
      <div className={s.actions}>
        <button type="button" className={s.ghost} onClick={onClose}>Cancel</button>
        <button type="button" className={s.primary} disabled={busy} onClick={() => void save()}>Make task</button>
      </div>
    </Dialog>
  );
}
