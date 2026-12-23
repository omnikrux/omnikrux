import { useEffect, useRef, useState } from "react";
import { HttpError } from "./http";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import s from "./Changed.module.css";

/** The server refused a save because the thing was changed since the form was opened (409 `changed`). */
export const isChanged = (e: unknown) => e instanceof HttpError && e.status === 409 && e.code === "changed";

/**
 * Put inside the form. Shows when `error` is a `changed` refusal: the form keeps what was typed,
 * focus moves here, and each choice asks first. `onLoad` shows the saved version; `onKeep` saves
 * the typed one over it (leave it out when nothing was typed, as for Publish).
 */
export function ChangedNotice({ error, onLoad, onKeep, busy }: { error: unknown; onLoad: () => void; onKeep?: () => void; busy?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const [asked, setAsked] = useState<"load" | "keep">();
  const on = isChanged(error);
  useEffect(() => { if (on) box.current?.focus(); }, [on]);
  if (!on) return null;
  const go = (run: () => void) => {
    // back into the form once the sheet has closed: the notice goes away with the choice
    // (the form may start again from the saved text, so look it up after, from the part that stays)
    const around = box.current?.closest("form")?.parentElement;
    setAsked(undefined);
    run();
    // shortcut: looks for 2 seconds, only while focus is on the page itself, so a refresh that starts the form
    // again from the saved text gets its focus back; upgrade if a save ever takes longer than that to settle.
    let tries = 0;
    const back = () => {
      if (!document.activeElement || document.activeElement === document.body) around?.querySelector<HTMLElement>("form input,form textarea,form select")?.focus();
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
