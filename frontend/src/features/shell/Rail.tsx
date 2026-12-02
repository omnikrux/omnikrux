import { APPS } from "./apps";
import type { HubApp } from "./hubApps";
import type { AppId } from "./workspace";
import s from "./Rail.module.css";
/** The rail lists the hub's own views and the apps the hub reports; none shows while the list loads. */
export function Rail({app,apps,onSelect}:{app:AppId;apps:readonly HubApp[]|undefined;onSelect:(app:AppId)=>void}) {
 const shown = APPS.filter(a => a.place === "bottom" || apps?.some(h => h.id === a.id));
 const down = (id: string) => apps?.find(h => h.id === id)?.state === "not_responding";
 return <nav className={s.rail} aria-label="Apps" data-page-keys><div className={s.mark} aria-label="OmniKrux"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18M3 12h18"/></svg></div>{shown.map(({id,title,label,key,Icon,place}) => <button key={id} className={`${s.item} ${place === "bottom" && id === "audit" ? s.bottom : ""}`} aria-label={down(id) ? `${title}, not responding` : title} aria-current={app===id?"page":undefined} aria-keyshortcuts={`Alt+${key}`} onClick={()=>onSelect(id)}><Icon/><span>{label}</span>{down(id) && <i className={s.dot} data-testid="app-warn-dot" aria-hidden="true"/>}<span className={s.tip}>{title} <kbd>Alt {key}</kbd></span></button>)}</nav>;
}
