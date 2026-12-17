import { APPS } from "./apps";
import type { HubApp } from "./hubApps";
import type { AppId } from "./workspace";
import mark from "../../design/brand/omnikrux-mark.svg";
import s from "./Rail.module.css";
/** The rail lists the hub's own views and the apps the hub reports; none shows while the list loads. */
export function Rail({app,apps,onSelect}:{app:AppId;apps:readonly HubApp[]|undefined;onSelect:(app:AppId)=>void}) {
 const shown = APPS.filter(a => a.place === "bottom" || apps?.some(h => h.id === a.id));
 const down = (id: string) => apps?.find(h => h.id === id)?.state === "not_responding";
 return <nav className={s.rail} aria-label="Apps" data-page-keys><button className={s.mark} aria-label="Today" aria-current={app==="today"?"page":undefined} aria-keyshortcuts="Alt+0" onClick={()=>onSelect("today")}><img src={mark} alt="" width="32" height="32"/><span className={s.tip}>Today <kbd>Alt 0</kbd></span></button>{shown.map(({id,title,label,key,Icon,place}) => <button key={id} className={`${s.item} ${place === "bottom" && id === "audit" ? s.bottom : ""}`} aria-label={down(id) ? `${title}, not responding` : title} aria-current={app===id?"page":undefined} aria-keyshortcuts={`Alt+${key}`} onClick={()=>onSelect(id)}><Icon/><span className={s.label}>{label}</span>{down(id) && <i className={s.dot} data-testid="app-warn-dot" aria-hidden="true"/>}<span className={s.tip}>{title} <kbd>Alt {key}</kbd></span></button>)}</nav>;
}
