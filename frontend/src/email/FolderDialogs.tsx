import { useState } from "react";
import { api, words, type MailFolder } from "./api";
import { Dialog } from "./Dialog";
import s from "./EmailApp.module.css";

export type FolderJob =
  | { kind: "new"; account: string }
  | { kind: "rename" | "delete"; account: string; folder: MailFolder };

/** New folder, rename and delete in one box. `done(oldId, newId)`: newId is null after a delete. */
export function FolderDialog({ job, onClose, done }: { job: FolderJob; onClose(): void; done(oldId: string | null, newId: string | null): void }) {
  const [name, setName] = useState(job.kind === "rename" ? job.folder.name : "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      if (job.kind === "new") { const made = await api.createFolder(job.account, name); done(null, made.folder_id); }
      else if (job.kind === "rename") { const made = await api.renameFolder(job.account, job.folder.folder_id, name); done(job.folder.folder_id, made.folder_id); }
      else { await api.deleteFolder(job.account, job.folder.folder_id); done(job.folder.folder_id, null); }
      onClose();
    } catch (e) { setError(words(e)); setBusy(false); }
  };
  if (job.kind === "delete") {
    const n = job.folder.total ?? 0;
    return (
      <Dialog label="Delete folder" onClose={onClose} onSubmit={() => void submit()}>
        <h2 className={s.dialogTitle}>Delete “{job.folder.name}”?</h2>
        <p>{n > 0 ? `${n} ${n === 1 ? "message goes" : "messages go"} to Trash first, then the folder is removed.` : "Any messages in it go to Trash first, then the folder is removed."}</p>
        {error && <p className={s.error} role="alert">{error}</p>}
        <div className={s.actions}>
          <button type="button" className={s.ghost} data-first onClick={onClose}>Cancel</button>
          <button type="button" className={s.primary} disabled={busy} onClick={() => void submit()}>Delete folder</button>
        </div>
      </Dialog>
    );
  }
  return (
    <Dialog label={job.kind === "new" ? "New folder" : "Rename folder"} onClose={onClose}>
      <form className={s.form} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <h2 className={s.dialogTitle}>{job.kind === "new" ? "New folder" : "Rename folder"}</h2>
        <label className={s.field}>Folder name
          <input data-first value={name} maxLength={100} onChange={(e) => setName(e.target.value)} aria-invalid={error ? true : undefined} />
        </label>
        {error && <p className={s.error} role="alert">{error}</p>}
        <div className={s.actions}>
          <button type="button" className={s.ghost} onClick={onClose}>Cancel</button>
          <button type="submit" className={s.primary} disabled={busy || !name.trim()}>{job.kind === "new" ? "Create folder" : "Rename folder"}</button>
        </div>
      </form>
    </Dialog>
  );
}
