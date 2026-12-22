// A save refused because another save landed first (409): a bar under the header says so, and
// Review differences compares the saved version with the draft before anything is overwritten.
// The draft is never dropped here.
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import { failure } from "../../../api/http";
import { DialogShell } from "../../../features/dock/ConfirmDialog";
import type { DashboardOut, DashboardRequestError } from "../api";
import { ChangedInWords } from "../ChangedInWords";
import { changeWords } from "../changeWords";
import { draftTime } from "../drafts/DraftBanner";
import type { DashboardSpec } from "../schema";
import s from "./EditBar.module.css";

export function SaveConflict({ version, saved, draft, base, saving, error, onSaveOver }: {
  /** The version the server says is current. */
  version: number;
  /** The dashboard as last read: the saved side once it has caught up with `version`. */
  saved: DashboardOut | undefined;
  draft: DashboardSpec;
  /** The version this edit started from. */
  base: DashboardSpec;
  saving: boolean;
  /** The latest save failure, if it isn't this conflict. */
  error: DashboardRequestError | null;
  onSaveOver(version: number, base: DashboardSpec): void;
}) {
  const [open, setOpen] = useState(false);
  const review = useRef<HTMLButtonElement>(null);
  // The refusal appears with the keyboard on its action (W12): reviews open with focus on their
  // action, and wherever the save was pressed from (a tile, Save dashboard) gets nothing from it.
  useLayoutEffect(() => { review.current?.focus({ preventScroll: true }); }, []);
  return (
    <>
      <div className={s.notice} data-kind="conflict" role="alert">
        <p className={s.noticeLine}>
          {saved?.updated_at && !Number.isNaN(Date.parse(saved.updated_at))
            ? `Someone saved this dashboard at ${draftTime(Date.parse(saved.updated_at))}, after you started.`
            : "Someone saved this dashboard after you started."}{" "}
          Review what changed before saving yours.
        </p>
        <button ref={review} type="button" className={s.noticeAction} onClick={() => setOpen(true)}>Review differences</button>
      </div>
      {open && (
        <ReviewDialog version={version} saved={saved} draft={draft} base={base} saving={saving} error={error} restoreFocusTo={review}
          onKeep={() => setOpen(false)} onSaveOver={onSaveOver} />
      )}
    </>
  );
}

function ReviewDialog({ version, saved, draft, base, saving, error, restoreFocusTo, onKeep, onSaveOver }: {
  version: number;
  saved: DashboardOut | undefined;
  draft: DashboardSpec;
  base: DashboardSpec;
  saving: boolean;
  error: DashboardRequestError | null;
  restoreFocusTo: RefObject<HTMLElement | null>;
  onKeep(): void;
  onSaveOver(version: number, base: DashboardSpec): void;
}) {
  const id = useId();
  const keep = useRef<HTMLButtonElement>(null);
  const theirs = saved && saved.version >= version ? saved : null;
  const n = theirs?.version ?? version;
  const mine = useMemo(() => (theirs ? changeWords(theirs.spec, draft) : []), [theirs, draft]);
  const other = useMemo(() => (theirs ? changeWords(base, theirs.spec) : []), [theirs, base]);
  // The keyboard starts on Keep editing, never on Save over it (an Enter must not overwrite the
  // other save), and returns there from a save that didn't go through. Ctrl+Enter still saves over.
  useEffect(() => { if (!saving) keep.current?.focus(); }, [saving]);
  const confirm = () => { if (theirs && !saving) onSaveOver(theirs.version, theirs.spec); };
  return (
    <DialogShell provider="monitoring" role="dialog" busy={saving} onCancel={onKeep} onConfirm={confirm} first={keep}
      restoreFocusTo={restoreFocusTo} labelledBy={`${id}-t`} className={s.review}>
      <h2 id={`${id}-t`} className={s.dialogTitle}>Saved version {n} and your draft</h2>
      {theirs
        ? (
          <>
            <p className={s.reviewLine}>The other save changed:</p>
            <ul className={s.reviewList}>{(other.length ? other : ["Nothing you can see here"]).map((w) => <li key={w}>{w}</li>)}</ul>
            <p className={s.reviewLine}>{mine.length === 0 ? "Your draft matches the saved version." : "Saving yours changes it back:"}</p>
            <ChangedInWords before={theirs.spec} after={draft} beforeLabel={`Saved version ${n}`} afterLabel="Your draft" none="Nothing to save over." />
            <p className={s.reviewLine}>Saving yours keeps the other change in Versions.</p>
          </>
        )
        : <p className={s.reviewNote} role="status">Loading the saved version…</p>}
      {error && <p className={s.dialogError} role="alert">{failure(error, "save again")}</p>}
      <div className={s.dialogActions}>
        <button ref={keep} type="button" className={s.secondary} aria-disabled={saving || undefined} onClick={() => { if (!saving) onKeep(); }}>Keep editing</button>
        <button type="button" className={s.primary} aria-disabled={!theirs || saving || undefined} onClick={confirm}>Save mine over it</button>
      </div>
    </DialogShell>
  );
}
