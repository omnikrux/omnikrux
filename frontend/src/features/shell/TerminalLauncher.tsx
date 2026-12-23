// The agent terminal as a floating window over every page, and its pill. A lazy chunk: the shell mounts it only for an
// administrator on a hub that runs the terminal, and it asks the server nothing while the terminal is a page.
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import { AppEntry } from "./AppEntry";
import { APPS } from "./apps";
import { FloatWindow, type Limits, type Place } from "./FloatWindow";
import type { HubApp } from "./hubApps";
import { setTermWin, usePhone, useTermWin } from "./terminalWin";
import s from "./TerminalLauncher.module.css";

const LIMITS: Limits = { minW: 480, minH: 280, w: 900, h: 560 };
const Ico = APPS.find((a) => a.id === "agents")!.Icon;
interface Seen { shell: string; mine: boolean; sessions: unknown[] }
const setPlace = setTermWin as (p: Partial<Place>) => void;

export default function TerminalLauncher({ app, stack, onRetry }: { app: HubApp; stack: boolean; onRetry: () => void }) {
  const t = useTermWin(), phone = usePhone();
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
  if (!ready) return null;
  const pill = t.mode === "min" || (t.mode === "closed" && sessions > 0);
  return (<>
    {opened && (
      <FloatWindow win={t} setWin={setPlace} limits={LIMITS} phone={false} label="Agent terminal" title={<><Ico />Agent terminal</>} hidden={!shown || hold}
        closeLabel="Close the window. Your sessions keep running." onMin={() => setTermWin({ mode: "min" })} onClose={() => setTermWin({ mode: "closed" })}>
        <div className={s.body}>
          <AppEntry app={app} onRetry={onRetry} render={(Entry) => <Entry place="window" where="window" idle={!shown || hold} canWindow onWhere={(where: "page" | "window") => { setTermWin({ where, mode: "normal" }); if (where === "page") location.hash = "#/agents"; }} />} />
        </div>
      </FloatWindow>
    )}
    {(pill || (shown && hold)) && (
      <button type="button" className={s.pill} data-stack={stack || undefined} onClick={() => setTermWin({ mode: t.mode === "full" ? "full" : "normal" })}
        aria-label={`Open the agent terminal window, ${sessions} ${sessions === 1 ? "session" : "sessions"} running`}>
        <Ico /><span className={s.name}>Agent terminal</span><span className={s.count}>{sessions} {sessions === 1 ? "session" : "sessions"}</span>
      </button>
    )}
  </>);
}
