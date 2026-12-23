import { useCallback, useEffect, useRef } from "react";
import type { Terminal } from "@xterm/xterm";
import { useTerminal } from "../features/shell/Terminal";
import { useSession } from "./useSession";
import css from "./Agents.module.css";

/**
 * One running session in a terminal that fills the stage. The server keeps the program alive: this view only
 * attaches, and attaches again by itself when the connection drops. Alt and Up Arrow leave the terminal.
 */
export function Session({ id, onAgain, onEnded, onPrograms }: { id: string; onAgain: () => void; onEnded: () => void; onPrograms: () => void }) {
  const termRef = useRef<Terminal | null>(null);
  const write = useCallback((d: string) => termRef.current?.write(d), []);
  const clear = useCallback(() => termRef.current?.reset(), []);
  const s = useSession(id, write, clear);
  useEffect(() => { if (s.state === "ended") onEnded(); }, [s.state, onEnded]);
  const leave = useRef<HTMLButtonElement>(null);
  // Alt and Up Arrow take the focus out of the terminal; every other key belongs to the program.
  const filter = useCallback((e: KeyboardEvent) => {
    if (e.altKey && e.key === "ArrowUp") { leave.current?.focus(); return false; }
    return true;
  }, []);
  const host = useTerminal({ termRef, send: s.send, resize: s.resize, active: s.state === "open", filter });

  return (
    <>
      {s.state === "reconnecting" && <p className={css.note} role="status">The connection dropped. Reconnecting by itself; the program is still running.</p>}
      {s.state === "refused" && (
        <p className={css.note} role="alert">
          {s.message ?? (s.locked ? "The terminal is locked. Reload the page and enter your password to open it again." : "This session is gone. Start a new one.")}
        </p>
      )}
      {s.state === "ended" && (
        <p className={css.note} role="status">
          The program ended{s.message ? `: ${s.message}` : "."} Its last output stays below.
          <button type="button" className="okx-btn okx-btn--sm" onClick={onAgain}>Start again</button>
          <button type="button" className="okx-btn okx-btn--sm" onClick={onPrograms}>Programs</button>
        </p>
      )}
      <div className={css.stage}><div ref={host} className={css.host} role="group" aria-label="Agent terminal" /></div>
      <p className={css.hint}>
        The terminal takes every key.{" "}
        <button ref={leave} type="button" onClick={() => document.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus()} className="okx-btn okx-btn--ghost okx-btn--sm">Press Alt and Up Arrow to leave it</button>
      </p>
    </>
  );
}
