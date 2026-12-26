// The public status page (Admin, M25): its title, which website checks it shows and the public name
// somebody types for each, the preview of the exact file, and the two ways to get it.

import { useEffect, useRef, useState } from "react";
import { failure } from "../../api/http";
import { DeleteReviewDialog } from "../DeleteReviewDialog";
import { useChecks } from "../checks/api";
import { STATUS_FILE, useSaveStatusPage, useStatusFile, useStatusPage } from "./api";
import v from "../alerts/silences/Silences.module.css";
import s from "./Incidents.module.css";

export function StatusPageSettings() {
  const read = useStatusPage();
  const checks = useChecks();
  const save = useSaveStatusPage();
  const on = typeof read.data?.title === "string";
  const file = useStatusFile(on);
  const [title, setTitle] = useState<string | null>(null);
  const [names, setNames] = useState<Record<string, string>>({}); // check id -> public name, only the ticked ones
  const [saved, setSaved] = useState(false);
  const [off, setOff] = useState(false);
  const data = read.data;
  const offButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!data) return; // filled again only when the saved setup itself changed
    setTitle(data.title ?? "");
    setNames(Object.fromEntries(data.checks.map((c) => [c.id, c.name])));
  }, [data]);

  const failed = read.isError && !data ? read : checks.isError && !checks.data ? checks : null;
  if (failed) return <div className={v.note} role="alert"><p>The status page couldn't be read. {failure(failed.error, "try again")}</p><div><button type="button" className={v.small} onClick={() => void failed.refetch()}>Try again</button></div></div>;
  if (title === null || !checks.data) return <p className={v.empty} role="status">Loading…</p>;

  const web = checks.data.filter((c) => c.kind === "web");
  const chosen = web.filter((c) => c.id in names);
  const ok = title.trim().length > 0 && chosen.every((c) => names[c.id].trim().length > 0);
  const tick = (id: string, ticked: boolean) => {
    setSaved(false);
    setNames((n) => {
      const { [id]: _, ...rest } = n;
      return ticked ? { ...rest, [id]: "" } : rest;
    });
  };

  return (
    <div className={s.page}>
      <form className={v.form} aria-label="Status page" onSubmit={(e) => {
        e.preventDefault();
        if (ok && !save.isPending) save.mutate({ title: title.trim(), checks: chosen.map((c) => ({ id: c.id, name: names[c.id].trim() })) }, { onSuccess: () => setSaved(true) });
      }}>
        <p className={s.reason}>One file that anyone can read once you put it on a web host. OmniKrux does not serve it to people who are not signed in and uploads it nowhere.</p>
        <label className={v.field}>
          <span className={v.label}>Page title</span>
          <input className={v.input} maxLength={100} value={title} onChange={(e) => { setSaved(false); setTitle(e.target.value); }} />
        </label>
        <fieldset className={s.shown}>
          <legend className={v.label}>Website checks to show, each with a name the public reads</legend>
          {web.length === 0 && <p className={v.empty}>There are no website checks yet.</p>}
          {web.map((c) => (
            <div key={c.id} className={s.shown}>
              <label className={s.check}>
                <input type="checkbox" checked={c.id in names} onChange={(e) => tick(c.id, e.target.checked)} />
                <span>{c.name}</span>
              </label>
              {c.id in names && (
                <label className={v.field}>
                  <span className={v.label}>Public name for {c.name}</span>
                  <input className={v.input} maxLength={80} value={names[c.id]} onChange={(e) => { setSaved(false); setNames({ ...names, [c.id]: e.target.value }); }} />
                </label>
              )}
            </div>
          ))}
        </fieldset>
        {save.isError && <p className={v.formError} role="alert">{save.error.message}</p>}
        <div className={v.actions}>
          {saved && <span className={v.keyHint} role="status">Saved.</span>}
          {on && <button ref={offButton} type="button" className={v.secondary} onClick={() => setOff(true)}>Turn off…</button>}
          <button type="submit" className={v.primary} aria-disabled={!ok || save.isPending || undefined}>{save.isPending ? "Saving…" : on ? "Save status page" : "Set up status page"}</button>
        </div>
      </form>

      {on && (
        <>
          <div className={s.section}>
            <h3 className={s.sectionTitle}>Get the file</h3>
            <p className={s.reason}>The file is written at the moment you fetch it and does not update by itself.</p>
            <div className={s.buttons}><a className={v.secondary} href={STATUS_FILE} download="status.html">Download</a></div>
            <p className={s.reason}>Or let a scheduled job fetch it, with a read token that includes Monitoring, and upload it:</p>
            <pre className={s.code}><code>{`curl -fsS -H "Authorization: Bearer YOUR_READ_TOKEN" -o status.html ${window.location.origin}${STATUS_FILE}`}</code></pre>
          </div>
          <div className={s.section}>
            <h3 className={s.sectionTitle}>Preview</h3>
            {file.isError && <p className={v.problem} role="alert">The preview couldn't be read. {failure(file.error, "try again")}</p>}
            {file.data !== undefined && <iframe className={s.frame} sandbox="" srcDoc={file.data} title="Preview of the status page file" />}
          </div>
        </>
      )}

      {off && (
        <DeleteReviewDialog title="Turn off the status page?" action="Turn off" busy={save.isPending} error={null} restoreFocusTo={offButton}
          onCancel={() => setOff(false)} onConfirm={() => save.mutate(null, { onSuccess: () => { setOff(false); setSaved(false); }, onError: () => setOff(false) })}>
          <p>The title and the public names are forgotten. A file you already uploaded stays on your web host until you remove it there. Incidents keep their public texts.</p>
        </DeleteReviewDialog>
      )}
    </div>
  );
}
