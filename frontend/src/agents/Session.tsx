import { useCallback, useEffect, useMemo, useRef, type RefObject } from "react";
import type { Terminal } from "@xterm/xterm";
import { useTerminal, type TermFind } from "../features/shell/Terminal";
import { useSession } from "./useSession";
import css from "./Agents.module.css";

const copy = (term: Terminal | null) => { const text = term?.getSelection(); if (text) void navigator.clipboard?.writeText(text).catch(() => undefined); };

export interface SessionHooks {
  onLeave: () => void;
  /** A pane key (split, next pane): true when it was one. */
  onKey: (e: KeyboardEvent) => boolean;
  /** Text size: +1, -1, or 0 for the default. */
  onSize: (step: number) => void;
  onFind: () => void;
}

/**
 * One running terminal that fills its pane. The server keeps the program alive: this view only attaches, and
 * attaches again by itself when the connection drops. Alt and Up Arrow leave the terminal (to the tabs); the pane
 * keys, the find key, the text size keys and the window key (Ctrl and the backquote key) are taken before the
 * program; every other key belongs to the program. Notices sit over the bottom of the terminal, never in its way.
 */
export function Session({ id, label, size, current, find, hooks, onAgain, onEnded, onPrograms }: { id: string; label: string; size: number; current: boolean; find: RefObject<TermFind | null>; hooks: SessionHooks; onAgain: () => void; onEnded: () => void; onPrograms: () => void }) {
  const termRef = useRef<Terminal | null>(null);
  const write = useCallback((d: string) => termRef.current?.write(d), []);
  const clear = useCallback(() => termRef.current?.reset(), []);
  const s = useSession(id, write, clear);
  useEffect(() => { if (s.state === "ended") onEnded(); }, [s.state, onEnded]);
  const now = useRef(hooks); now.current = hooks;
  const filter = useCallback((e: KeyboardEvent) => {
    const h = now.current, plain = !e.altKey && !e.metaKey;
    if (e.altKey && !e.ctrlKey && !e.shiftKey && e.key === "ArrowUp") { e.preventDefault(); e.stopPropagation(); h.onLeave(); return false; }
    if (plain && e.ctrlKey && e.code === "Backquote") return false; // the window key: the page takes it, the program never sees it
    if (plain && e.ctrlKey && e.shiftKey && e.code === "KeyC") { e.preventDefault(); copy(termRef.current); return false; }
    if (plain && e.ctrlKey && e.shiftKey && e.code === "KeyV") return false; // the browser pastes it, the terminal takes the paste
    if (plain && e.ctrlKey && e.shiftKey && e.code === "KeyF") { e.preventDefault(); e.stopPropagation(); h.onFind(); return false; }
    if (plain && e.ctrlKey && !e.shiftKey && (e.key === "=" || e.key === "+" || e.key === "-" || e.key === "0")) { e.preventDefault(); h.onSize(e.key === "0" ? 0 : e.key === "-" ? -1 : 1); return false; }
    if (h.onKey(e)) { e.preventDefault(); e.stopPropagation(); return false; }
    if (plain && e.ctrlKey && !e.shiftKey && e.code === "KeyC" && termRef.current?.hasSelection()) { e.preventDefault(); copy(termRef.current); termRef.current.clearSelection(); return false; }
    return true;
  }, []);
  const extras = useMemo(() => ({ fontSize: size, find, links: true, rightClick: true }), [size, find]);
  const host = useTerminal({ termRef, send: s.send, resize: s.resize, active: s.state === "open" && current, filter, extras });

  return (
    <div className={css.stage}>
      <div ref={host} className={css.host} role="group" aria-label={`Terminal: ${label}`} />
      {s.state === "reconnecting" && <p className={css.note} role="status">{label}: the connection dropped. Reconnecting by itself; the program is still running.</p>}
      {s.state === "refused" && (
        <p className={css.note} role="alert">
          {s.message ?? (s.locked ? "The terminal is locked. Reload the page and enter your password to open it again." : `${label} is gone. Start a new one.`)}
        </p>
      )}
      {s.state === "ended" && (
        <p className={css.note} role="status">
          {label}: the program ended{s.message ? `: ${s.message}` : "."} Its last output stays here.
          <button type="button" className="okx-btn okx-btn--sm" onClick={onAgain}>Start again</button>
          <button type="button" className="okx-btn okx-btn--sm" onClick={onPrograms}>Programs</button>
        </p>
      )}
    </div>
  );
}
