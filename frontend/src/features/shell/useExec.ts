import { useCallback, useEffect, useRef, useState } from "react";
import type { ExecMessage } from "../../api/types";
import { canRetryAfterClose, refusalWords, wsUrl } from "../../api/ws";

export interface ExecTarget {
  cluster: string;
  namespace: string;
  pod: string;
  /** Null or absent: the server picks the pod's first container. */
  container?: string | null;
  /** Node shells: the server deletes the pod when the session ends. */
  cleanupPod?: boolean;
  /** Compliance mode: why the shell is opened. */
  reason?: string;
}

export type ExecStatus = "connecting" | "open" | "exited" | "disconnected" | "error";

export interface ExecState {
  status: ExecStatus;
  /** The server's words for an error, or ours for a refused connection. */
  message: string | null;
  /** The shell's exit code once `status` is "exited"; null when the server didn't know it. */
  exitCode: number | null;
  /** Exited because the command couldn't start in the container (no shell there, say). */
  cannotRun: boolean;
  /** Whether a new session could help after an error; false for a refusal. */
  canRetry: boolean;
  /** Refused because compliance mode wants a reason first. */
  needsReason: boolean;
  /** Refused or closed because the cluster is read only until this person unlocks it. */
  locked: boolean;
  /** Sends keystrokes. Dropped unless the session is open. */
  send: (data: string) => void;
  /** Tells the remote terminal its size. Held until the session opens, then sent. */
  resize: (cols: number, rows: number) => void;
  /** Opens a new session: a fresh shell, with none of the old output replayed. */
  reconnect: () => void;
}

/** No `command`: the server picks bash or sh, or a shell on the node for a node-shell pod. */
export function execUrl(t: ExecTarget): string {
  const q = new URLSearchParams({ cluster: t.cluster, namespace: t.namespace, pod: t.pod });
  if (t.container) q.set("container", t.container);
  if (t.cleanupPod) q.set("cleanup_pod", "true");
  if (t.reason) q.set("reason", t.reason);
  return wsUrl("/api/exec", q);
}

/** The server's close code for a shell that needs a reason (`exec/api.py`). */
const REASON_REQUIRED = 4422;
/** And for a read-only cluster nobody unlocked, or that locked again under an open terminal. */
const LOCKED = 4423;

/** What the pane shows; the rest of `ExecState` is the calls. */
type Shown = Pick<ExecState, "status" | "message" | "exitCode" | "cannotRun" | "canRetry" | "needsReason" | "locked">;

const shown = (status: ExecStatus, message: string | null = null, more: Partial<Shown> = {}): Shown => ({
  status,
  message,
  exitCode: null,
  cannotRun: false,
  canRetry: true,
  needsReason: false,
  locked: false,
  ...more,
});

/**
 * One shell session over `WS /api/exec`. Output goes straight to `onOutput` (the terminal), never
 * through React state. A close the server didn't explain is "disconnected": the hook never
 * reconnects by itself, since a new connection is a new shell.
 */
export function useExec(target: ExecTarget, onOutput: (data: string) => void): ExecState {
  const [state, setState] = useState<Shown>(() => shown("connecting"));
  const [generation, setGeneration] = useState(0);
  const socketRef = useRef<WebSocket | null>(null);
  const openRef = useRef(false);
  const waitingRef = useRef(""); // typed while the socket connects; sent once it opens
  const sizeRef = useRef<{ cols: number; rows: number } | null>(null);
  const outputRef = useRef(onOutput);
  outputRef.current = onOutput;
  const { cluster, namespace, pod, container, cleanupPod, reason } = target;

  useEffect(() => {
    let disposed = false;
    let finished = false;
    openRef.current = false;
    waitingRef.current = "";
    setState(shown("connecting"));
    let ws: WebSocket | null = null;
    const connect = () => {
      const socket = new WebSocket(execUrl({ cluster, namespace, pod, container, cleanupPod, reason }));
      ws = socket;
      socketRef.current = socket;

      socket.onopen = () => {
        if (disposed) return;
        openRef.current = true;
        setState((s) => (s.status === "connecting" ? { ...s, status: "open" } : s));
        const size = sizeRef.current;
        if (size) socket.send(JSON.stringify({ type: "resize", ...size }));
        if (waitingRef.current) socket.send(JSON.stringify({ type: "stdin", data: waitingRef.current }));
        waitingRef.current = "";
      };
      socket.onmessage = (ev: MessageEvent) => {
        if (disposed) return;
        let msg: ExecMessage;
        try {
          msg = JSON.parse(ev.data as string) as ExecMessage;
          if (msg === null || typeof msg !== "object") throw new Error("not an object");
        } catch {
          console.warn("useExec: ignoring malformed frame");
          return;
        }
        switch (msg.type) {
          case "stdout":
          case "stderr":
            outputRef.current(msg.data);
            break;
          case "exit":
            finished = true;
            openRef.current = false;
            setState(shown("exited", msg.message, { exitCode: msg.code, cannotRun: msg.cannot_run === true }));
            break;
          case "error":
            finished = true;
            openRef.current = false;
            setState(shown("error", msg.message));
            break;
        }
      };
      socket.onclose = (ev: CloseEvent) => {
        if (disposed) return;
        openRef.current = false;
        if (finished) {
          // The server said why; its close code says whether trying again can help.
          if (ev.code === REASON_REQUIRED) setState((s) => ({ ...s, needsReason: true }));
          if (ev.code === LOCKED) setState((s) => ({ ...s, locked: true }));
          if (!canRetryAfterClose(ev.code)) setState((s) => (s.status === "error" ? { ...s, canRetry: false } : s));
          return;
        }
        const refused = refusalWords(ev.code, "shell");
        if (refused !== null) {
          setState(shown("error", refused, { canRetry: canRetryAfterClose(ev.code) }));
          return;
        }
        setState(shown("disconnected"));
      };
    };
    // A node shell's pod is deleted when its socket closes, so a mount that's undone at once
    // (React StrictMode in development) must not connect: wait until this commit has settled.
    if (cleanupPod) queueMicrotask(() => !disposed && connect());
    else connect();

    return () => {
      disposed = true;
      openRef.current = false;
      const socket = ws as WebSocket | null;
      if (!socket) return;
      socket.onopen = null;
      socket.onmessage = null;
      socket.onclose = null;
      if (socketRef.current === socket) socketRef.current = null;
      socket.close();
    };
  }, [cluster, namespace, pod, container, cleanupPod, reason, generation]);

  const send = useCallback((data: string) => {
    if (openRef.current) socketRef.current?.send(JSON.stringify({ type: "stdin", data }));
    else if (waitingRef.current.length < 4096) waitingRef.current += data;
  }, []);

  const resize = useCallback((cols: number, rows: number) => {
    sizeRef.current = { cols, rows };
    if (openRef.current) socketRef.current?.send(JSON.stringify({ type: "resize", cols, rows }));
  }, []);

  const reconnect = useCallback(() => setGeneration((g) => g + 1), []);

  return { ...state, send, resize, reconnect };
}
