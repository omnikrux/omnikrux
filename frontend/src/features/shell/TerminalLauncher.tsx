// The agent terminal as a floating window over every page, and its pill. A lazy chunk: the shell mounts it only for an
// administrator on a hub that runs the terminal, and it asks the server nothing while the terminal is a page.
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import { AppEntry } from "./AppEntry";
import { APPS } from "./apps";
import { fitTo, FloatWindow, HEADER, type Limits, type Place } from "./FloatWindow";
import { roomLeft, useAssistantBox } from "./assistantBox";
import type { HubApp } from "./hubApps";
import { usePillRoom } from "./pillRoom";
import { setTermWin, usePhone, useTermWin } from "./terminalWin";
import s from "./TerminalLauncher.module.css";

const LIMITS: Limits = { minW: 480, minH: 280, w: 900, h: 560 };
const Ico = APPS.find((a) => a.id === "agents")!.Icon;
interface Seen { shell: string; mine: boolean; sessions: unknown[] }
const setPlace = setTermWin as (p: Partial<Place>) => void;

export default function TerminalLauncher({ app, onRetry }: { app: HubApp; onRetry: () => void }) {
  const t = useTermWin(), phone = usePhone(), room = usePillRoom("--okx-term-pill");
  const pillEl = useRef<HTMLButtonElement | null>(null), box = useAssistantBox();
  const win = t.where === "window" && !phone;
  const shown = win && (t.mode === "normal" || t.mode === "full");
  // Slow while the window is closed or a pill; the open window's own page logic reads the same status every 5 s.
  const st = useQuery({ queryKey: ["agents", "status"], queryFn: ({ signal }) => getJson<Seen>("/api/agents/status", signal), enabled: win, retry: false, refetchInterval: 30_000 });
  const ready = win && st.data?.mine === true && st.data.shell === "ready";
  const sessions = st.data?.sessions.length ?? 0;
  // Once opened it stays mounted (hidden) so the programs' screens and typed text survive a close or a minimize.
  const [opened, setOpened] = useState(false);
  useEffect(() => { if (shown && ready) setOpened(true); }, [shown, ready]);
  useEffect(() => { if (!win) setOpened(false); }, [win]);
  // A dialog or review sheet is open: the window waits, like the assistant's does.
  const [hold, setHold] = useState(false);
  useEffect(() => {
    if (!shown) return;
    let frame = 0;
    const look = () => { frame = 0; setHold([...document.querySelectorAll('[aria-modal="true"]')].some((m) => !m.closest('section[aria-label="Agent terminal"]'))); };
    const watch = new MutationObserver(() => { frame ||= requestAnimationFrame(look); });
    look();
    watch.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-modal"] });
    return () => { watch.disconnect(); cancelAnimationFrame(frame); setHold(false); };
  }, [shown]);
  // Showing the window again (pill, Ctrl and backquote) puts the cursor back in the terminal; the first show after a page load does not take focus.
  const now = shown && !hold, was = useRef(now);
  useEffect(() => {
    if (now && !was.current) setTimeout(() => { const sec = document.querySelector<HTMLElement>('section[aria-label="Agent terminal"]'); (sec?.querySelector<HTMLElement>("textarea.xterm-helper-textarea") ?? sec?.querySelector<HTMLElement>("input, button"))?.focus(); }, 50);
    was.current = now;
  }, [now]);
  // The first time the window opens it starts beside the assistant's window when there is room; a place the person chose stays.
  useEffect(() => {
    if (!shown || !ready || !box || t.x !== undefined || t.mode !== "normal") return;
    const g = fitTo({}, LIMITS), x = box.left - 12 - g.w;
    if (x >= roomLeft()) setTermWin({ x, y: g.y, w: g.w, h: g.h });
  }, [shown, ready, box, t.x, t.mode]);
  // The pill never sits behind the assistant's window: left of it, or above it when the left has no room and the top buttons stay clear.
  const hid = t.mode === "min" || (t.mode === "closed" && sessions > 0);
  useEffect(() => {
    const el = pillEl.current;
    if (!el) return;
    el.style.right = el.style.bottom = "";
    if (!box) return;
    const vw = innerWidth, vh = innerHeight, w = el.offsetWidth;
    const right = vw - 20 - (parseFloat(document.documentElement.style.getPropertyValue("--okx-assist-pill")) || 0);
    if (box.right < right - w || box.left > right || box.top > vh - 20 || box.bottom < vh - 64) return; // clear of it already
    if (box.left - 8 - w >= roomLeft()) el.style.right = `${vw - box.left + 8}px`;
    else if (box.top - 8 - el.offsetHeight >= HEADER) el.style.bottom = `${vh - box.top + 8}px`; // else it stays put: a full screen assistant covers it, and it is back when that gets smaller
  }, [box, hid, shown, hold, sessions]);
  if (!ready) return null;
  return (<>
    {opened && (
      <FloatWindow win={t} setWin={setPlace} limits={LIMITS} phone={false} label="Agent terminal" title={<><Ico />Agent terminal</>} hidden={!shown || hold}
        closeLabel="Close the window. Your sessions keep running." onMin={() => setTermWin({ mode: "min" })} onClose={() => setTermWin({ mode: "closed" })}>
        <div className={s.body}>
          <AppEntry app={app} onRetry={onRetry} render={(Entry) => <Entry place="window" where="window" idle={!shown || hold} canWindow onWhere={(where: "page" | "window") => { setTermWin({ where, mode: "normal" }); if (where === "page") location.hash = "#/agents"; }} />} />
        </div>
      </FloatWindow>
    )}
    {(hid || (shown && hold)) && (
      <button type="button" ref={(el) => { pillEl.current = el; room(el); }} className={s.pill} title="Agent terminal" onClick={() => setTermWin({ mode: t.mode === "full" ? "full" : "normal" })}
        aria-label={`Open the agent terminal window, ${sessions} ${sessions === 1 ? "terminal" : "terminals"}`}>
        <Ico /><span className={s.count}>{sessions}</span>
      </button>
    )}
  </>);
}
