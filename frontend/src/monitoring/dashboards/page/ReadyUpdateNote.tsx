// Under a saved copy's header when the ready-made view it came from has changed since: the offer
// (Update to the newer version, Not now) and, once the update is in the draft, what to do next.
// Nothing changes until the user updates; the update is one draft edit that Undo or Discard takes
// back. "Not now" is remembered per viewer for that version of the view, in this browser only.
import type { RefObject } from "react";
import s from "./DashboardPage.module.css";

/** Said when Update is pressed over a draft that already differs from the saved dashboard. */
export const SAVE_FIRST = "Save or discard your changes first: the update starts from the saved dashboard.";

export const offerWords = (title: string) =>
  `This is a copy of the ready-made view ${title}, which has changed since. Nothing here changes until you update.`;
export const appliedWords = (title: string) =>
  `Updated to the newer version of ${title}. Check the panels, then save, or undo.`;

/** In the update's panel map: that view panel isn't a panel of the copy (it names no id). */
export const READY_REMOVED = "-";

const storageKey = (dashboardId: string) => `omnikrux.monitoring.readyUpdate.${dashboardId}`;

/** The view version this viewer said "Not now" to; null when none, or the browser keeps nothing. */
export function laterDigest(dashboardId: string): string | null {
  try {
    return globalThis.localStorage?.getItem(storageKey(dashboardId)) ?? null;
  } catch {
    return null;
  }
}

/** Remembers "Not now" for this version of the view (nothing happens where storage is blocked). */
export function rememberLater(dashboardId: string, digest: string): void {
  try {
    globalThis.localStorage?.setItem(storageKey(dashboardId), digest);
  } catch {
    // The note still hides for this visit.
  }
}

export function ReadyUpdateNote({ title, blocked, applied, refused, onUpdate, onLater, noteRef, updateRef }: {
  /** The ready-made view's title. */
  title: string;
  /** Why the update can't be taken: said in place of the offer, with no buttons. */
  blocked?: string | null;
  /** The update is in the draft: the note says what to do next, with no buttons. */
  applied: boolean;
  /** Why the last Update did nothing (the JSON, or changes not saved yet); null otherwise. */
  refused: string | null;
  onUpdate(): void;
  onLater(): void;
  noteRef: RefObject<HTMLDivElement | null>;
  updateRef?: RefObject<HTMLButtonElement | null>;
}) {
  return (
    <div ref={noteRef} role="status" tabIndex={-1} className={s.readyUpdate} data-applied={applied || undefined}>
      <div className={s.readyUpdateText}>
        <p className={s.readyUpdateLine}>{blocked ?? (applied ? appliedWords(title) : offerWords(title))}</p>
        {!applied && refused && <p className={s.readyUpdateRefused}>{refused}</p>}
      </div>
      {!applied && !blocked && (
        <div className={s.readyUpdateActions}>
          <button ref={updateRef} type="button" className={s.readyUpdateGo} onClick={onUpdate}>Update to the newer version</button>
          <button type="button" className={s.readyUpdateLater} onClick={onLater}>Not now</button>
        </div>
      )}
    </div>
  );
}
