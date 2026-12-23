import { useCallback, useEffect, useRef } from "react";
import type { Terminal } from "@xterm/xterm";
import { useTerminal } from "../features/shell/Terminal";
import { useSession } from "./useSession";
import css from "./Agents.module.css";

const copy = (term: Terminal | null) => { const text = term?.getSelection(); if (text) void navigator.clipboard?.writeText(text).catch(() => undefined); };

/**
 * One running session in a terminal that fills its pane. The server keeps the program alive: this view only
 * attaches, and attaches again by itself when the connection drops. Alt and Up Arrow leave the terminal (to the
 * tabs); the pane keys (`onKey`) and the window key (Ctrl and the backquote key) are taken before the program;
 * every other key belongs to the program.
 */
export function Session({ id, onAgain, onEnded, onPrograms, onLeave, onKey }: { id: string; onAgain: () => void; onEnded: () => void; onPrograms: () => void; onLeave: () => void; onKey: (e: KeyboardEvent) => boolean }) {
  const termRef = useRef<Terminal | null>(null);
  const write = useCallback((d: string) => termRef.current?.write(d), []);
  const clear = useCallback(() => termRef.current?.reset(), []);
  const s = useSession(id, write, clear);
  useEffect(() => { if (s.state === "ended") onEnded(); }, [s.state, onEnded]);
  const hooks = useRef({ onLeave, onKey }); hooks.current = { onLeave, onKey };
  const filter = useCallback((e: KeyboardEvent) => {
    const plain = !e.altKey && !e.metaKey;
    if (e.altKey && !e.ctrlKey && !e.shiftKey && e.key === "ArrowUp") { e.preventDefault(); e.stopPropagation(); hooks.current.onLeave(); return false; }
    if (plain && e.ctrlKey && e.code === "Backquote") return false; // the window key: the page takes it, the program never sees it
    if (plain && e.ctrlKey && e.shiftKey && e.code === "KeyC") { e.preventDefault(); copy(termRef.current); return false; }
    if (plain && e.ctrlKey && e.shiftKey && e.code === "KeyV") return false; // the browser pastes it, the terminal takes the paste
    if (hooks.current.onKey(e)) { e.preventDefault(); e.stopPropagation(); return false; }
    if (plain && e.ctrlKey && !e.shiftKey && e.code === "KeyC" && termRef.current?.hasSelection()) { e.preventDefault(); copy(termRef.current); termRef.current.clearSelection(); return false; }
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
    </>
  );
}
