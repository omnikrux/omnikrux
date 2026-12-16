import { useCallback, useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import type { ShellSession } from "../../api/types";
import { ReasonField } from "../actions/ReasonField";
import { pressed } from "../chrome/shortcuts";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import pc from "../territories/provider.module.css";
import { useExec } from "./useExec";
import s from "./ShellPane.module.css";

/** The dark palette of the Territories terminal. */
const THEME = {
  background: "#05070C",
  foreground: "#B8C0D4",
  cursor: "#B8C0D4",
  cursorAccent: "#05070C",
  selectionBackground: "rgba(43, 209, 209, 0.28)",
  black: "#0B0E17",
  red: "#FF5F6D",
  green: "#3DDC97",
  yellow: "#F2B14A",
  blue: "#5B8CFF",
  magenta: "#8EA6FF",
  cyan: "#2BD1D1",
  white: "#9AA3B8",
  brightBlack: "#646D84",
  brightRed: "#FF9AA3",
  brightGreen: "#7FE8BE",
  brightYellow: "#FFE3A0",
  brightBlue: "#7DB4FF",
  brightMagenta: "#B4C4FF",
  brightCyan: "#B2E6FD",
  brightWhite: "#E9EDF5",
};

const FONT_FAMILY = '"JetBrains Mono Variable", ui-monospace, Consolas, monospace';
const FONT_SIZE = 12.5;

/** Runs `open` once JetBrains Mono can be drawn (at once if it already can, or there's no font API). */
function whenFontReady(open: () => void): () => void {
  const fonts = typeof document === "undefined" ? undefined : document.fonts;
  const spec = `${FONT_SIZE}px "JetBrains Mono Variable"`;
  if (!fonts || fonts.check(spec)) {
    open();
    return () => {};
  }
  let live = true;
  fonts
    .load(spec)
    .catch(() => []) // can't load it: open with the fallback font rather than not at all
    .then(() => {
      if (live) open();
    });
  return () => {
    live = false;
  };
}

/** Enter alone, not mid-composition: the key that closes an ended shell's tab. */
function isPlainEnter(e: KeyboardEvent): boolean {
  return e.key === "Enter" && !e.isComposing && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey;
}

/** The server's refusal for a container that isn't running (see backend `running_container`). */
export function isNotRunning(message: string | null): boolean {
  return message !== null && message.startsWith("Can't open a shell:") && message.includes("isn't running");
}

/**
 * The server's sentence for a shell that ended with no exit code (backend `exec/session.py`):
 * it already says the shell ended, so the pane shows it alone.
 */
function endedInWords(message: string | null): boolean {
  return message !== null && message.startsWith("The shell ended");
}

/**
 * An interactive shell for one session. The header and the 2px top border always name and colour
 * the session's own cluster, so you can see where your keystrokes go.
 * `active`: whether the terminal takes keyboard focus (the dock passes it for the focused tab).
 * `onStartDebug`: shown as a button when the container isn't running, or the shell can't run in it (no
 * shell in the image); the dock starts the debug container.
 * `onRestart`: replaces Start again / Reconnect; a node shell needs a new node-shell pod, since the
 * server deleted the old one when its session ended.
 * `note`: a standing line under the terminal, e.g. what a debug container is attached to.
 * `onClose`: closes this shell's tab; once the shell has ended, Enter in the terminal calls it.
 */
export function ShellPane({
  session,
  active = true,
  onStartDebug,
  onRestart,
  note,
  onClose,
}: {
  session: ShellSession;
  active?: boolean;
  onStartDebug?: () => void;
  onRestart?: () => void;
  note?: string;
  onClose?: () => void;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);

  const [reason, setReason] = useState(session.reason);
  const [typed, setTyped] = useState("");

  const exec = useExec(
    {
      cluster: session.clusterId,
      namespace: session.namespace,
      pod: session.pod,
      container: session.container,
      cleanupPod: session.cleanupPod,
      reason,
    },
    useCallback((data: string) => termRef.current?.write(data), []),
  );
  const { send, resize, reconnect } = exec;

  const activeRef = useRef(active);
  activeRef.current = active;
  // The key handler is attached once, with the terminal: it reads these, so it sees the latest.
  const endedRef = useRef(false);
  endedRef.current = exec.status === "exited";
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const term = new Terminal({
      fontFamily: FONT_FAMILY,
      fontSize: FONT_SIZE,
      lineHeight: 1.45,
      cursorBlink: true,
      scrollback: 5000,
      theme: THEME,
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    termRef.current = term; // output written before the terminal opens is kept and shown

    const refit = () => {
      try {
        fit.fit();
      } catch {
        // Not laid out yet (hidden tab); the next resize fits it.
      }
    };
    // Alt+Up leaves the shell for the table: not sent to the shell, so it reaches the dock.
    // Once the shell has ended, a plain Enter closes its tab (held, it closes once).
    // Every other key, Esc included (vim, less), is the shell's.
    term.attachCustomKeyEventHandler?.((e) => {
      if (e.type !== "keydown") return true;
      if (pressed("leaveLogs", e)) return false;
      if (endedRef.current && isPlainEnter(e)) {
        e.preventDefault();
        if (!e.repeat) onCloseRef.current?.();
        return false;
      }
      return true;
    });
    const typed = term.onData((d) => send(d));
    const sized = term.onResize(({ cols, rows }) => resize(cols, rows));
    let watcher: ResizeObserver | null = null;

    // xterm measures its cells once, when it opens: open it after JetBrains Mono has loaded, or the
    // cells take the fallback font's width and the text runs past them.
    const cancelOpen = whenFontReady(() => {
      term.open(host);
      refit();
      resize(term.cols, term.rows);
      if (activeRef.current) term.focus();
      if (typeof ResizeObserver !== "undefined") {
        watcher = new ResizeObserver(refit);
        watcher.observe(host);
      }
    });

    return () => {
      cancelOpen();
      watcher?.disconnect();
      typed.dispose();
      sized.dispose();
      termRef.current = null;
      term.dispose();
    };
  }, [send, resize]);

  useEffect(() => {
    if (active) termRef.current?.focus();
  }, [active]);

  const submitReason = () => {
    if (!typed.trim()) return;
    fresh(typed.trim());
    termRef.current?.focus();
  };

  /** `why`: a reason just given, which reconnects this same pod. */
  const fresh = (why?: string) => {
    // A node shell's pod is gone once its socket closed: it restarts even with a reason given.
    if (onRestart && (why === undefined || session.cleanupPod)) {
      onRestart();
      return;
    }
    termRef.current?.reset();
    // A new reason reconnects by itself; the same one again needs asking.
    if (why === undefined || why === reason) reconnect();
    else setReason(why);
  };

  const target = `${session.clusterName} / ${session.namespace} / ${session.pod}`;
  const provider = knownProvider(session.provider);

  return (
    <section
      className={`${s.pane} ${pc[provider]}`}
      data-provider={provider}
      aria-label={`Shell in ${target}`}
    >
      <header className={s.head}>
        <ProviderBadge provider={session.provider} />
        <span className={s.path}>{target}</span>
        {session.container && <span className={s.one}>({session.container})</span>}
      </header>

      <div className={s.termWrap}>
        {/* A shell that could not start: the runtime's raw error is hidden, the sentence below says it plainly. */}
        <div ref={hostRef} hidden={exec.cannotRun} className={`${s.term}${exec.status === "connecting" ? ` ${s.wait}` : ""}`} />
      </div>

      {note && <div className={s.aside}>{note}</div>}

      {exec.status === "exited" && (
        <div className={s.note} role="status">
          {endedInWords(exec.message) ? (
            // An end with no code: the server's sentence already says the shell ended.
            <span>{exec.message}</span>
          ) : (
            <span>
              {"Shell ended."}
              {/* A shell that couldn't run: the server's words already carry its code. */}
              {exec.exitCode !== null && exec.exitCode !== 0 && !exec.cannotRun ? ` Exit code ${exec.exitCode}.` : ""}
              {exec.cannotRun ? " This container couldn’t start a shell." : exec.message ? ` ${exec.message}` : ""}
              {exec.cannotRun && onStartDebug ? " A debug container brings its own shell." : ""}
            </span>
          )}
          {exec.cannotRun && exec.message && <details><summary>Details</summary>{exec.message}</details>}
          {onClose && <span className={s.keys}>Enter closes this tab · Alt ↑ back to the table</span>}
          {exec.cannotRun && onStartDebug && (
            <button type="button" className={s.btn} onClick={onStartDebug}>Start a debug container</button>
          )}
          <button type="button" className={s.btn} onClick={() => fresh()}>Start again</button>
        </div>
      )}
      {exec.status === "disconnected" && (
        <div className={`${s.note} ${s.warn}`} role="status">
          <span>Disconnected</span>
          <button type="button" className={s.btn} onClick={() => fresh()}>Reconnect</button>
        </div>
      )}
      {exec.needsReason && (
        <form
          className={s.note}
          onSubmit={(e) => {
            e.preventDefault();
            submitReason();
          }}
        >
          <ReasonField value={typed} onChange={setTyped} onEnter={submitReason}
            action={<button type="submit" className={s.btn} disabled={!typed.trim()}>Open shell</button>} />
        </form>
      )}
      {exec.status === "error" && !exec.needsReason && (
        <div className={`${s.note} ${s.bad}`} role="alert">
          <span>{exec.message ?? "The shell failed."}</span>
          {isNotRunning(exec.message) && onStartDebug && (
            <button type="button" className={s.btn} onClick={onStartDebug}>Start a debug container</button>
          )}
          {exec.canRetry && (
            <button type="button" className={s.btn} onClick={() => fresh()}>Reconnect</button>
          )}
        </div>
      )}
    </section>
  );
}
