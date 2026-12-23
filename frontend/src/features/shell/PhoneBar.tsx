import { useEffect, useRef, useState, type ComponentType } from "react";
import type { RailStatus } from "./railStatus";
import type { AppId } from "./workspace";
import s from "./Rail.module.css";

// Phone glance: these are shown by name in the bar, "More" lists every other app.
const GLANCE: AppId[] = ["email"];
const ASK = () => window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: "open" }));
const Dot = ({ st }: { st: RailStatus }) => <i className={s.dot} data-tone={st.tone} data-testid="app-warn-dot" aria-hidden="true" />;
// shortcut: reads the Calendar app's saved tab when the bar renders, so a tab change inside Calendar shows on the next render; upgrade when Calendar puts its tab in the hash.
const onCallTab = () => { try { return JSON.parse(localStorage.getItem("omnikrux.calendar.tab") ?? "null") === "On call"; } catch { return false; } };

/** The phone's bottom bar and its More sheet. Its own chunk: the wide screen never loads it. */
export default function PhoneBar({ app, shown, stateOf, onSelect, assistant }: {
  app: AppId;
  shown: { id: AppId; title: string; Icon: ComponentType }[];
  stateOf: (id: string) => RailStatus | undefined;
  onSelect: (app: AppId) => void;
  assistant: boolean;
}) {
  // The assistant (a lazy chunk) tells how many proposals wait; its store is not pulled into the startup.
  const [waiting, setWaiting] = useState(0);
  useEffect(() => {
    const on = (e: Event) => setWaiting((e as CustomEvent<number>).detail);
    window.addEventListener("omnikrux:proposals", on);
    window.dispatchEvent(new Event("omnikrux:proposals-ask"));
    return () => window.removeEventListener("omnikrux:proposals", on);
  }, []);
  const [more, setMore] = useState(false);
  // The browser's Back changes the address under an open sheet: it closes when the app or the address changes.
  useEffect(() => {
    const close = () => setMore(false);
    window.addEventListener("hashchange", close);
    return () => window.removeEventListener("hashchange", close);
  }, []);
  useEffect(() => setMore(false), [app]);
  const bar = useRef<HTMLElement>(null);
  const has = (id: string) => shown.some((a) => a.id === id);
  useEffect(() => {
    if (!more) return;
    const away = (e: Event) => { if (!bar.current?.contains(e.target as Node)) setMore(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setMore(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [more]);
  const go = (id: AppId) => { setMore(false); onSelect(id); };
  const rest = shown.filter((a) => !GLANCE.includes(a.id));
  const mon = stateOf("monitoring");
  const alerts = mon?.count;
  const item = (label: string, on: boolean, click: () => void, extra?: Record<string, unknown>) =>
    <button className={s.glance} aria-current={on ? "page" : undefined} onClick={click} {...extra}>{label}</button>;
  return <nav ref={bar} className={s.rail} aria-label="Apps" data-page-keys>
    {item("Today", app === "today", () => go("today"))}
    {has("monitoring") && <button className={s.glance} aria-label={mon ? `Alerts, ${alerts || mon.text}` : "Alerts"} onClick={() => { setMore(false); location.hash = "#/monitoring/alerts"; }}>Alerts{!!alerts && <b className={s.badge} data-tone={mon?.tone} aria-hidden="true">{alerts}</b>}{mon && !alerts && <Dot st={mon} />}</button>}
    {has("calendar") && item("On call", app === "calendar" && onCallTab(), () => { try { localStorage.setItem("omnikrux.calendar.tab", JSON.stringify("On call")); } catch { /* tab not preset, Calendar still opens */ } window.dispatchEvent(new CustomEvent("omnikrux:calendar-tab", { detail: "On call" })); go("calendar"); })}
    {has("email") && item("Mail", app === "email", () => go("email"))}
    {item("More", more || rest.some((a) => a.id === app && a.id !== "monitoring") && !(app === "calendar" && onCallTab()), () => setMore((m) => !m), { "aria-expanded": more, "aria-haspopup": "true" })}
    {more && <div className={s.more} role="group" aria-label="More apps">
      <i className={s.handle} aria-hidden="true" />
      {rest.map(({ id, title, Icon }) => { const st = stateOf(id); return <button key={id} className={s.moreItem} aria-label={st ? `${title}, ${st.text}` : undefined} aria-current={app === id ? "page" : undefined} onClick={() => go(id)}><Icon />{title}{st && <Dot st={st} />}</button>; })}
      {assistant && <button className={s.moreItem} aria-label={waiting ? `OmniKrux assistant, ${waiting} waiting for you` : undefined} onClick={() => { setMore(false); ASK(); }}><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M5 5h14v10H10l-4 4v-4H5z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /></svg>OmniKrux assistant{waiting > 0 && <b className={s.badge} aria-hidden="true">{waiting}</b>}</button>}
    </div>}
  </nav>;
}
