import { useEffect, useRef, useState } from "react";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import s from "./Changed.module.css";

/** The server refused a save because the thing was changed since the form was opened (409 `changed`). */
// Duck typed so Email's own error class (same status and code) works too.
const coded = (e: unknown) => (e && typeof e === "object" ? (e as { status?: number; code?: string }) : {});
export const isChanged = (e: unknown) => coded(e).status === 409 && coded(e).code === "changed";

/**
 * Put inside the form. Shows when `error` is a `changed` refusal: the form keeps what was typed,
 * focus moves here, and each choice asks first. `onLoad` shows the saved version; `onKeep` saves
 * the typed one over it (leave it out when nothing was typed, as for Publish).
 * With `reread` the choices wait until the saved copy has been read again (so Load never shows an old
 * copy and Save mine never carries an old stamp); a failed read says so and offers to try again.
 * `ready` is false when the saved copy is not among what is loaded (it may have moved out of range).
 */
export function ChangedNotice({ error, onLoad, onKeep, busy, reread, ready = true }: { error: unknown; onLoad: () => void; onKeep?: () => void; busy?: boolean; reread?: () => Promise<unknown>; ready?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const [asked, setAsked] = useState<"load" | "keep">();
  const [reading, setReading] = useState<"reading" | "failed" | "done">(reread ? "reading" : "done");
  const on = isChanged(error);
  const again = useRef(reread);
  again.current = reread;
  const read = () => {
    if (!again.current) return;
    setReading("reading");
    box.current?.focus(); // the Try again button is gone now; keep focus in the notice
    // the extra tick lets the lists that were just read reach the form before the choices appear
    again.current().then(() => new Promise(r => setTimeout(r, 0))).then(() => setReading("done"), () => setReading("failed"));
  };
  useEffect(() => { if (on) { box.current?.focus(); read(); } }, [on, error]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!on) return null;
  if (reread && reading !== "done") {
    return (
      <div ref={box} className={s.notice} role="alert" tabIndex={-1}>
        {reading === "reading" ? <p>This was changed by someone else since you opened it. Reading the saved copy…</p>
          : <><p>This was changed by someone else, and the saved copy could not be read. Your text is still here.</p><button type="button" onClick={read}>Try again</button></>}
      </div>
    );
  }
  if (!ready) {
    return (
      <div ref={box} className={s.notice} role="alert" tabIndex={-1}>
        <p>This was changed by someone else, and the saved copy is not in what is loaded here. Your text is still here, copy it if you need it.</p>
        {reread && <button type="button" onClick={read}>Try again</button>}
      </div>
    );
  }
  const go = (run: () => void) => {
    // back into the form once the sheet has closed: the notice goes away with the choice
    // (the form may start again from the saved text, so look it up after, from the part that stays)
    const form = box.current?.closest("form");
    const around = form?.parentElement ?? box.current?.parentElement;
    const fields = form ? "form input:enabled,form textarea:enabled,form select:enabled" : "input:enabled,textarea:enabled,select:enabled";
    setAsked(undefined);
    run();
    // shortcut: looks for 2 seconds, only while focus is on the page itself, so a refresh that starts the form
    // again from the saved text gets its focus back; upgrade if a save ever takes longer than that to settle.
    let tries = 0;
    const back = () => {
      if (!document.activeElement || document.activeElement === document.body) around?.querySelector<HTMLElement>(fields)?.focus();
      if (++tries < 20) setTimeout(back, 100);
    };
    setTimeout(back, 0);
  };
  return (
    <div ref={box} className={s.notice} role="alert" tabIndex={-1}>
      <p>This was changed by someone else since you opened it.{onKeep && " Your text is still here."}</p>
      <button type="button" disabled={busy} onClick={() => setAsked("load")}>Load the saved one</button>
      {onKeep && <button type="button" disabled={busy} onClick={() => setAsked("keep")}>Save mine over it</button>}
      {asked === "load" && <ReviewSheet title="Load the saved one?" confirmLabel="Load it" cancelLabel="Keep mine open" onConfirm={() => go(onLoad)} onCancel={() => setAsked(undefined)}
        facts={[["What changes", onKeep ? "What you typed is replaced by the saved version." : "The saved version is shown."]]} />}
      {asked === "keep" && onKeep && <ReviewSheet title="Save yours over the saved one?" confirmLabel="Save mine" cancelLabel="Keep editing" onConfirm={() => go(onKeep)} onCancel={() => setAsked(undefined)}
        facts={[["What changes", "The other person’s change is replaced by your text."]]} />}
    </div>
  );
}

/** The thing was deleted while the form was open (the save found nothing, 404). */
export const isGone = (e: unknown) => coded(e).status === 404;

/** The last copy of a thing a form was opened on, and whether it has vanished from the list since. */
export function useLastSeen<T>(found: T | null | undefined, expected: boolean) {
  const last = useRef<T | null>(null);
  if (found) last.current = found;
  return { seen: found ?? (expected ? last.current : null), gone: expected && !found && !!last.current };
}

/**
 * Rows of a list, plus the ones someone else deleted after text was typed in them: those stay
 * (marked `gone`, in their place) until `release`d. Put `typed(id)` on the row's onChange.
 */
export function useKept<T extends { id: string }>(items: T[] | undefined) {
  const last = useRef<T[]>([]);
  const touched = useRef(new Set<string>());
  const [, again] = useState(0);
  const now = items ?? [];
  const rows: (T & { gone?: boolean })[] = [...now];
  last.current.forEach((r, i) => { if (items && touched.current.has(r.id) && !now.some(x => x.id === r.id)) rows.splice(Math.min(i, rows.length), 0, { ...r, gone: true }); });
  if (items) last.current = rows.map(({ gone: _gone, ...r }) => r as unknown as T);
  return {
    rows,
    typed: (id: string) => { touched.current.add(id); },
    release: (id: string) => { touched.current.delete(id); last.current = last.current.filter(r => r.id !== id); again(n => n + 1); },
  };
}

/** Put inside the form of a thing someone else deleted: what was typed stays on screen until closed. */
export function GoneNotice({ on, onClose }: { on: boolean; onClose?: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { if (on) box.current?.focus(); }, [on]);
  if (!on) return null;
  return (
    <div ref={box} className={s.notice} role="alert" tabIndex={-1}>
      <p>This was deleted by someone else. Your text is still here, copy it if you need it.</p>
      {onClose && <button type="button" onClick={onClose}>Close</button>}
    </div>
  );
}
