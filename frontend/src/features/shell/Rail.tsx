import { lazy, Suspense, useEffect, useRef, useState } from "react";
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
const DOWN: RailStatus = { tone: "unread", count: 0, text: "not responding" };
const Dot = ({ st }: { st: RailStatus }) => <i className={s.dot} data-tone={st.tone} data-testid="app-warn-dot" aria-hidden="true" />;
// The phone bar and its sheet are a chunk of their own: a wide screen never loads them.
const PhoneBar = lazy(() => import("./PhoneBar"));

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
export function Rail({ app, apps, onSelect, audit = true, assistant = false }: { app: AppId; apps: readonly HubApp[] | undefined; onSelect: (app: AppId) => void; audit?: boolean; /** The assistant exists: the phone sheet lists it, since nothing floats over the page there. */ assistant?: boolean }) {
  const narrow = useNarrow();
  const status = useRailStatus((apps ?? []).map((h) => h.id));
  const [names, setNames] = useState(saved);
  const bar = useRef<HTMLElement>(null);
  const shown = APPS.filter((a) => (a.place === "bottom" && (audit || a.id !== "audit")) || apps?.some((h) => h.id === a.id));
  const stateOf = (id: string) => (apps?.find((h) => h.id === id)?.state === "not_responding" ? DOWN : status.get(id));
  const toggle = () => setNames((on) => { try { localStorage.setItem(KEY, on ? "0" : "1"); } catch { /* not saved, still works */ } return !on; });

  if (narrow) return <Suspense fallback={null}><PhoneBar app={app} shown={shown} stateOf={stateOf} onSelect={onSelect} assistant={assistant} /></Suspense>;
  return <nav ref={bar} className={s.rail} data-names={names || undefined} aria-label="Apps" data-page-keys>
    <button className={s.mark} aria-label="Today" aria-current={app === "today" ? "page" : undefined} aria-keyshortcuts="Alt+0" onClick={() => onSelect("today")}><img src={mark} alt="" width="32" height="32" /><span className={s.tip}>Today <kbd>Alt 0</kbd></span></button>
    {shown.map(({ id, title, label, key, Icon, place }) => { const st = stateOf(id); return <button key={id} className={`${s.item} ${place === "bottom" && id === "audit" ? s.bottom : ""}`} aria-label={st ? `${title}, ${st.text}` : title} aria-current={app === id ? "page" : undefined} aria-keyshortcuts={key ? `Alt+${key}` : undefined} onClick={() => onSelect(id)}><Icon /><span className={s.label}>{label}</span>{!!st?.count && <b className={s.count} data-tone={st.tone} aria-hidden="true">{st.count}</b>}{st && <Dot st={st} />}<span className={s.tip}>{title}{st && `, ${st.text}`} {key && <kbd>Alt {key}</kbd>}</span></button>; })}
    <button className={s.fold} aria-label={names ? "Hide app names" : "Show app names"} aria-expanded={names} onClick={toggle}><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d={names ? "M15 6l-6 6 6 6" : "M9 6l6 6-6 6"} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></svg>{names && <span>Hide names</span>}</button>
  </nav>;
}
