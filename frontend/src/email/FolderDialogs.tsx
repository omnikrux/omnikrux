import { useState } from "react";
import { api, EmailError, words, type MailFolder } from "./api";
import { Dialog } from "./Dialog";
import s from "./EmailApp.module.css";

export type FolderJob =
  | { kind: "new"; account: string }
  | { kind: "rename" | "delete"; account: string; folder: MailFolder };

/** New folder, rename and delete in one box. `done(oldId, newId, toast)`: newId is null after a delete. */
const NAME_RULE = "Use up to 100 characters, with no slashes.";
const nameProblem = (name: string) => (name.length > 100 || /[\/]/.test(name) ? NAME_RULE : null);

export function FolderDialog({ job, onClose, done }: { job: FolderJob; onClose(): void; done(oldId: string | null, newId: string | null, message?: string): void }) {
  const [name, setName] = useState(job.kind === "rename" ? job.folder.name : "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [touched, setTouched] = useState(false);
  const trimmed = name.trim();
  // a name typed and cleared again says why Create is off
  const problem = nameProblem(trimmed) ?? (touched && !trimmed ? "Give the folder a name." : null);
  const unchanged = job.kind === "rename" && trimmed === job.folder.name;
  const submit = async () => {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      if (job.kind === "new") { const made = await api.createFolder(job.account, name); done(null, made.folder_id, "Folder created"); }
      else if (job.kind === "rename") { const made = await api.renameFolder(job.account, job.folder.folder_id, name); done(job.folder.folder_id, made.folder_id, `Renamed to ${made.name}`); }
      else { await api.deleteFolder(job.account, job.folder.folder_id); done(job.folder.folder_id, null, `Deleted ${job.folder.name}`); }
      onClose();
    } catch (e) {
      // the folder is gone on the server: say so and bring the list up to date
      if (e instanceof EmailError && e.status === 404 && job.kind !== "new") { setError("This folder no longer exists, refresh the list."); done(null, null); }
      else setError(words(e));
      setBusy(false);
    }
  };
  if (job.kind === "delete") {
    const n = job.folder.total ?? 0;
    return (
      <Dialog label="Delete folder" onClose={onClose} onSubmit={() => void submit()}>
        <h2 className={s.dialogTitle}>Delete “{job.folder.name}”?</h2>
        <p>{job.folder.role === "label" ? "The label is removed. Its mail stays in All mail." : n > 0 ? `${n} ${n === 1 ? "message goes" : "messages go"} to Trash first, then the folder is removed.` : "Any messages in it go to Trash first, then the folder is removed."}</p>
        {error && <p className={s.error} role="alert">{error}</p>}
        <div className={s.actions}>
          <button type="button" className={s.ghost} data-first onClick={onClose}>Cancel</button>
          <button type="button" className={s.danger} disabled={busy} onClick={() => void submit()}>{busy ? "Deleting…" : "Delete folder"}</button>
        </div>
      </Dialog>
    );
  }
  return (
    <Dialog label={job.kind === "new" ? "New folder" : "Rename folder"} onClose={onClose}>
      <form className={s.form} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <h2 className={s.dialogTitle}>{job.kind === "new" ? "New folder" : "Rename folder"}</h2>
        <label className={s.field}>Folder name
          <input data-first value={name} onFocus={(e) => { if (job.kind === "rename") e.currentTarget.select(); }} onChange={(e) => { setName(e.target.value); setTouched(true); setError(null); }} aria-invalid={error || problem ? true : undefined} aria-describedby="folder-name-error" />
        </label>
        <p id="folder-name-error" className={s.error} role="alert" style={{ minHeight: "1.45em" }}>{problem ?? error}</p>
        <div className={s.actions}>
          <button type="button" className={s.ghost} onClick={onClose}>Cancel</button>
          <button type="submit" className={s.primary} disabled={busy || !trimmed || !!problem || unchanged}>{job.kind === "new" ? (busy ? "Creating…" : "Create folder") : busy ? "Renaming…" : "Rename folder"}</button>
        </div>
      </form>
    </Dialog>
  );
}
