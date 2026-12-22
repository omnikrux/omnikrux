import { useEffect, useRef, useState } from "react";
import { APPS } from "./apps";
import type { HubApp } from "./hubApps";
import type { AppId } from "./workspace";
import { useRailStatus, type RailStatus } from "./railStatus";
import mark from "../../design/brand/omnikrux-mark.svg";
import s from "./Rail.module.css";

const KEY = "omnikrux.rail.names";
const NARROW = "(max-width: 720px)";
const saved = () => { try { return localStorage.getItem(KEY) === "1"; } catch { return false; } };
const narrowNow = () => window.matchMedia?.(NARROW).matches ?? false;
// Phone glance: these are shown by name in the bar, "More" lists every other app.
const GLANCE: AppId[] = ["email"];
const DOWN: RailStatus = { tone: "unread", count: 0, text: "not responding" };
const ASK = () => window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: "open" }));
const Dot = ({ st }: { st: RailStatus }) => <i className={s.dot} data-tone={st.tone} data-testid="app-warn-dot" aria-hidden="true" />;

function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(narrowNow);
  useEffect(() => {
    const q = window.matchMedia?.(NARROW);
    const on = () => setNarrow(q.matches);
    q?.addEventListener("change", on);
    return () => q?.removeEventListener("change", on);
  }, []);
  return narrow;
}

/** The rail lists the hub's own views and the apps the hub reports; none shows while the list loads. */
// shortcut: reads the Calendar app's saved tab when the bar renders, so a tab change inside Calendar shows on the next render; upgrade when Calendar puts its tab in the hash.
const onCallTab = () => { try { return JSON.parse(localStorage.getItem("omnikrux.calendar.tab") ?? "null") === "On call"; } catch { return false; } };

export function Rail({ app, apps, onSelect, audit = true, assistant = false }: { app: AppId; apps: readonly HubApp[] | undefined; onSelect: (app: AppId) => void; audit?: boolean; /** The assistant exists: the phone sheet lists it, since nothing floats over the page there. */ assistant?: boolean }) {
  const narrow = useNarrow();
  const status = useRailStatus();
  const [names, setNames] = useState(saved);
  const [more, setMore] = useState(false);
  const bar = useRef<HTMLElement>(null);
  const shown = APPS.filter((a) => (a.place === "bottom" && (audit || a.id !== "audit")) || apps?.some((h) => h.id === a.id));
  const has = (id: string) => shown.some((a) => a.id === id);
  const stateOf = (id: string) => (apps?.find((h) => h.id === id)?.state === "not_responding" ? DOWN : status.get(id));
  useEffect(() => {
    if (!more) return;
    const away = (e: Event) => { if (!bar.current?.contains(e.target as Node)) setMore(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setMore(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [more]);
  const toggle = () => setNames((on) => { try { localStorage.setItem(KEY, on ? "0" : "1"); } catch { /* not saved, still works */ } return !on; });
  const go = (id: AppId) => { setMore(false); onSelect(id); };

  if (narrow) {
    const rest = shown.filter((a) => !GLANCE.includes(a.id));
    const mon = stateOf("monitoring");
    const alerts = mon?.count;
    const item = (label: string, on: boolean, click: () => void, extra?: Record<string, unknown>) =>
      <button className={s.glance} aria-current={on ? "page" : undefined} onClick={click} {...extra}>{label}</button>;
    return <nav ref={bar} className={s.rail} aria-label="Apps" data-page-keys>
      {item("Today", app === "today", () => go("today"))}
      {has("monitoring") && <button className={s.glance} aria-label={mon ? `Alerts, ${alerts || mon.text}` : "Alerts"} onClick={() => { setMore(false); location.hash = "#/monitoring/alerts"; }}>Alerts{!!alerts && <b className={s.badge} aria-hidden="true">{alerts}</b>}{mon && !alerts && <Dot st={mon} />}</button>}
      {has("calendar") && item("On call", app === "calendar" && onCallTab(), () => { try { localStorage.setItem("omnikrux.calendar.tab", JSON.stringify("On call")); } catch { /* tab not preset, Calendar still opens */ } window.dispatchEvent(new CustomEvent("omnikrux:calendar-tab", { detail: "On call" })); go("calendar"); })}
      {has("email") && item("Mail", app === "email", () => go("email"))}
      {item("More", more || rest.some((a) => a.id === app && a.id !== "monitoring") && !(app === "calendar" && onCallTab()), () => setMore((m) => !m), { "aria-expanded": more, "aria-haspopup": "true" })}
      {more && <div className={s.more} role="group" aria-label="More apps">
        <i className={s.handle} aria-hidden="true" />
        {rest.map(({ id, title, Icon }) => { const st = stateOf(id); return <button key={id} className={s.moreItem} aria-label={st ? `${title}, ${st.text}` : undefined} aria-current={app === id ? "page" : undefined} onClick={() => go(id)}><Icon />{title}{st && <Dot st={st} />}</button>; })}
        {assistant && <button className={s.moreItem} onClick={() => { setMore(false); ASK(); }}><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M5 5h14v10H10l-4 4v-4H5z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /></svg>Assistant</button>}
      </div>}
    </nav>;
  }
  return <nav ref={bar} className={s.rail} data-names={names || undefined} aria-label="Apps" data-page-keys>
    <button className={s.mark} aria-label="Today" aria-current={app === "today" ? "page" : undefined} aria-keyshortcuts="Alt+0" onClick={() => onSelect("today")}><img src={mark} alt="" width="32" height="32" /><span className={s.tip}>Today <kbd>Alt 0</kbd></span></button>
    {shown.map(({ id, title, label, key, Icon, place }) => { const st = stateOf(id); return <button key={id} className={`${s.item} ${place === "bottom" && id === "audit" ? s.bottom : ""}`} aria-label={st ? `${title}, ${st.text}` : title} aria-current={app === id ? "page" : undefined} aria-keyshortcuts={`Alt+${key}`} onClick={() => onSelect(id)}><Icon /><span className={s.label}>{label}</span>{!!st?.count && <b className={s.count} data-tone={st.tone} aria-hidden="true">{st.count}</b>}{st && <Dot st={st} />}<span className={s.tip}>{title}{st && `, ${st.text}`} <kbd>Alt {key}</kbd></span></button>; })}
    <button className={s.fold} aria-label={names ? "Hide app names" : "Show app names"} aria-expanded={names} onClick={toggle}><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d={names ? "M15 6l-6 6 6 6" : "M9 6l6 6-6 6"} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></svg>{names && <span>Hide names</span>}</button>
  </nav>;
}
