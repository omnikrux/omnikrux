import { useCallback, useEffect, useRef, useState } from "react";
import type { ExecMessage } from "../api/types";
import { wsUrl } from "../api/ws";

export type SessionState = "connecting" | "open" | "reconnecting" | "ended" | "refused";

const LOCKED = 4403;
const GONE = 4404;
const WAIT_MS = [1000, 2000, 4000, 8000];

/**
 * One agent session over `WS /api/agents/sessions/{id}/socket`. The server keeps the program running and
 * replays its last output on every attach, so a lost socket opens again by itself with a clean screen
 * (`onReset`), and the same hook serves the first visit and a return. Typed text and output go straight
 * between the socket and the terminal, never through React state.
 */
export function useSession(id: string, onOutput: (data: string) => void, onReset: () => void) {
  const [state, setState] = useState<SessionState>("connecting");
  const [message, setMessage] = useState<string | null>(null);
  const [code, setCode] = useState<number | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const openRef = useRef(false);
  const sizeRef = useRef<{ cols: number; rows: number } | null>(null);
  const out = useRef(onOutput); out.current = onOutput;
  const reset = useRef(onReset); reset.current = onReset;

  useEffect(() => {
    let disposed = false;
    let finished = false;
    let tries = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const connect = () => {
      reset.current();
      const socket = new WebSocket(wsUrl(`/api/agents/sessions/${encodeURIComponent(id)}/socket`, new URLSearchParams()));
      socketRef.current = socket;
      socket.onopen = () => {
        if (disposed) return;
        openRef.current = true; tries = 0;
        setState("open"); setMessage(null);
        const size = sizeRef.current;
        if (size) socket.send(JSON.stringify({ type: "resize", ...size }));
      };
      socket.onmessage = (ev: MessageEvent) => {
        if (disposed) return;
        let msg: ExecMessage;
        try { msg = JSON.parse(ev.data as string) as ExecMessage; if (msg === null || typeof msg !== "object") return; } catch { return; }
        if (msg.type === "stdout" || msg.type === "stderr") out.current(msg.data);
        else if (msg.type === "exit") { finished = true; openRef.current = false; setState("ended"); setMessage(msg.message ?? null); setCode(msg.code); }
        else if (msg.type === "error") setMessage(msg.message); // the close that follows says whether to try again
      };
      socket.onclose = (ev: CloseEvent) => {
        if (disposed) return;
        openRef.current = false;
        if (finished) return; // the program ended: the server closes the socket after saying so
        if (ev.code === LOCKED || ev.code === GONE) { setState("refused"); setCode(ev.code); return; }
        setState("reconnecting");
        timer = setTimeout(connect, WAIT_MS[Math.min(tries++, WAIT_MS.length - 1)]);
      };
    };
    connect();
    return () => {
      disposed = true; openRef.current = false;
      clearTimeout(timer);
      const socket = socketRef.current;
      if (socket) { socket.onopen = socket.onmessage = socket.onclose = null; socket.close(); }
      socketRef.current = null;
    };
  }, [id]);

  const send = useCallback((data: string) => { if (openRef.current) socketRef.current?.send(JSON.stringify({ type: "stdin", data })); }, []);
  const resize = useCallback((cols: number, rows: number) => {
    sizeRef.current = { cols, rows };
    if (openRef.current) socketRef.current?.send(JSON.stringify({ type: "resize", cols, rows }));
  }, []);
  return { state, message, code, send, resize, locked: state === "refused" && code === LOCKED };
}
