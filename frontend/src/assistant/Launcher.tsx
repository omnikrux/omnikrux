import { lazy, Suspense, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { getJson } from "../api/http";
import { appName } from "../features/shell/apps";
import { chip } from "./chip";
import { Icon } from "./Icon";
import { get, put, setWin, toggleAssistant, useAssistant, type Proposal, type WinState } from "../features/shell/assistant";
import { useContext_ } from "./ctx";
import { useMe } from "../api/session";
import { usePillRoom } from "../features/shell/pillRoom";
import { canDo } from "../api/useCan";
import { settingsHash } from "../route";
import s from "./Launcher.module.css";

// The window itself is a lazy chunk; only this pill, the keys and the stores are in the startup bundle.
const Frame = lazy(() => import("./Frame"));
const WIN_KEY = "omnikrux.assistant.window";
const PHONE = "(max-width: 767px)";

/** The pill, and the window when it is not minimized. Admins see "Set up the assistant" until a provider exists; others see nothing until then (D3). */
const watchPhone = (f: () => void) => { const m = window.matchMedia?.(PHONE); m?.addEventListener("change", f); return () => m?.removeEventListener("change", f); };
const isPhone = () => window.matchMedia?.(PHONE).matches ?? false;
// Where the apps are a bottom bar nothing floats over the page: the assistant is in its More sheet and the search page.
const BAR = "(max-width: 720px)";
const watchBar = (f: () => void) => { const m = window.matchMedia?.(BAR); m?.addEventListener("change", f); return () => m?.removeEventListener("change", f); };
const isBar = () => window.matchMedia?.(BAR).matches ?? false;

export default function Launcher({ app, page }: { app: string; page?: string }) {
  const room = usePillRoom("--okx-assist-pill");
  const win = useAssistant("win"), hold = useAssistant("hold"), ctx = useContext_(), count = useAssistant("proposals").length;
  useEffect(() => put({ base: { app, page } }), [app, page]);
  // The phone bar mounts late (a lazy chunk), so it asks once and gets the current count; it is also sent on every change.
  useEffect(() => {
    const send = () => window.dispatchEvent(new CustomEvent("omnikrux:proposals", { detail: count }));
    send();
    window.addEventListener("omnikrux:proposals-ask", send);
    return () => window.removeEventListener("omnikrux:proposals-ask", send);
  }, [count]);
  // The place and state per browser: read once, written on every change.
  const saved = useRef(false);
  useEffect(() => {
    try {
      if (!saved.current) { saved.current = true; const o = JSON.parse(localStorage.getItem(WIN_KEY) ?? "null") as WinState | null; if (o && get("win").mode === "min") { setWin(o); return; } }
      localStorage.setItem(WIN_KEY, JSON.stringify(win));
    } catch { /* no storage: the window starts as its pill */ }
  }, [win]);
  const grants = useMe().data?.grants, admin = !!grants && canDo(grants, "omnikrux", "admin"), onSetup = () => { location.hash = settingsHash("assistant"); };
  const status = useQuery({ queryKey: ["assistant", "status"], queryFn: ({ signal }) => getJson<{ configured: boolean }>("/api/assistant/status", signal), retry: false, staleTime: 60_000,
    // Poll only while nothing is set up yet; a refusal or a configured assistant stops it.
    refetchInterval: q => (q.state.status === "success" && !q.state.data?.configured ? 30_000 : false) });
  const configured = status.data?.configured === true;
  const waiting = useQuery({
    queryKey: ["assistant", "proposals"], enabled: status.isSuccess, retry: false, refetchInterval: 30_000,
    queryFn: ({ signal }) => getJson<Proposal[] | { proposals: Proposal[] }>("/api/assistant/proposals", signal),
  });
  useEffect(() => {
    const d = waiting.data;
    put({ proposals: d ? (Array.isArray(d) ? d : d.proposals) : [] });
  }, [waiting.data]);
  // Changes prepared by the person's own agent can be reviewed with no model connected. The window then stays until it is closed, even after the last change is applied.
  const latch = useRef(false);
  latch.current = count > 0 || (latch.current && win.mode !== "min");
  const usable = configured || latch.current;
  // Alt+A and the palette entry (Shell) arrive as an event; until a provider exists an admin goes to its setup and others get nothing.
  const ready = useRef(0);
  ready.current = usable ? 1 : admin ? 2 : 0;
  // A person who cannot set it up is told once, where they look for it (the key or the search entry), not by a pill that stays.
  const [told, setTold] = useState(false);
  const answered = useRef(false);
  answered.current = status.isSuccess;
  useEffect(() => { if (!told) return; const t = setTimeout(() => setTold(false), 8000); return () => clearTimeout(t); }, [told]);
  useEffect(() => {
    const on = (e: Event) => { if (ready.current === 0 && answered.current) setTold(true); else if (ready.current === 2) location.hash = settingsHash("assistant"); else if (ready.current) (e as CustomEvent).detail === "toggle" ? toggleAssistant() : setWin({ mode: get("win").mode === "full" ? "full" : "normal" }); };
    window.addEventListener("omnikrux:assistant", on);
    return () => window.removeEventListener("omnikrux:assistant", on);
  }, []);
  // A link from Today (#/assistant, #/assistant/<id>) opens the window, then the hash goes back to the page the user was on so the same link works again.
  const back = useRef("");
  useEffect(() => {
    const open = () => {
      if (!/^#\/assistant(\/|$)/.test(location.hash)) { back.current = location.hash; return; }
      setWin({ mode: get("win").mode === "min" ? "normal" : get("win").mode });
      history.replaceState(null, "", location.pathname + location.search + back.current);
    };
    open();
    window.addEventListener("hashchange", open);
    return () => window.removeEventListener("hashchange", open);
  }, []);
  const opened = useRef(false);
  // A dialog or review sheet is open: the window waits as its pill (D26), then comes back. Throttled to a frame.
  const open = usable && win.mode !== "min";
  useEffect(() => {
    if (!open) return;
    let frame = 0;
    // A sheet inside the window (Monitoring's review) must not send the window away: it would take the sheet with it.
    const look = () => { frame = 0; put({ hold: [...document.querySelectorAll('[aria-modal="true"]')].some(m => !m.closest('[role="dialog"][aria-label="OmniKrux assistant"]')) }); };
    const watch = new MutationObserver(() => { frame ||= requestAnimationFrame(look); });
    look();
    watch.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-modal"] });
    return () => { watch.disconnect(); cancelAnimationFrame(frame); put({ hold: false }); };
  }, [open]);
  const phone = useSyncExternalStore(watchPhone, isPhone), bar = useSyncExternalStore(watchBar, isBar);
  if (!(configured || status.isSuccess || (admin && status.isFetched))) return null;
  const framed = usable && win.mode !== "min";
  // Once opened the window stays mounted, hidden while minimized or held by a dialog: a running answer and the typed text survive.
  opened.current = usable && (opened.current || framed);
  // A person with the grant but no provider and no admin role can only be told to ask one.
  if (!usable && !admin) return !told ? null : <p ref={room} className={s.pill} role="status" data-phone={phone || undefined}><Icon name="assistant" /><span className={s.name}>The assistant is not set up. Ask an admin.</span></p>;
  const frame = opened.current && <Suspense fallback={null}><Frame phone={phone} /></Suspense>;
  return (<>
    {frame}
    {(!framed || hold) && !bar && <button type="button" ref={room} className={s.pill} data-phone={phone || undefined} onClick={usable ? () => setWin({ mode: win.mode === "full" ? "full" : "normal" }) : onSetup}
      aria-label={usable ? `Open the OmniKrux assistant, ${chip(ctx, ctx ? appName(ctx.app) : "", true)}` : "Set up the OmniKrux assistant"}>
      <Icon name="assistant" /><span className={s.name}>{usable ? "OmniKrux assistant" : "Set up the OmniKrux assistant"}</span>
      {usable && ctx && <span className={s.ctx}>{chip(ctx, appName(ctx.app), true)}</span>}
      {count > 0 && <span className={s.wait} role="status"><i className={s.dot} aria-hidden="true" />{count} {count === 1 ? "change" : "changes"} waiting</span>}
    </button>}
  </>);
}
