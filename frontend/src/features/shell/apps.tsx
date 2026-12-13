import type { JSX } from "react";
import type { AppId } from "./workspace";
export interface AppDef { id: AppId; label: string; title: string; key: string; place: "top" | "bottom"; tabs: boolean; Icon: () => JSX.Element }
const Kube = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 2 21 7v10l-9 5-9-5V7z M12 2v20M3 7l18 10M21 7 3 17" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
const Pulse = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M2 12h4l3-7 4 14 3-7h6" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" /></svg>;
const Cal = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M4 6h16v14H4z M4 10h16M8 3v5M16 3v5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /></svg>;
const Cloud = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M7 18a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 18 10.5 3.8 3.8 0 0 1 17.5 18z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /></svg>;
const Shield = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M8.5 12l2.5 2.5 4.5-5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" /></svg>;
const Audit = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M5 3h14v18H5z M8 8h8M8 12h8M8 16h5" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
const Settings = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" strokeWidth="1.5"/><circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" strokeWidth="1.5"/></svg>;
const Mail = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M3 6h18v12H3z M3 7l9 6 9-6" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /></svg>;
export const APPS: readonly AppDef[] = [
  { id:"kubernetes",label:"Kubernetes",title:"Kubernetes",key:"1",place:"top",tabs:true,Icon:Kube },
  { id:"monitoring",label:"Monitoring",title:"Monitoring",key:"2",place:"top",tabs:true,Icon:Pulse },
  { id:"email",label:"Email",title:"Email",key:"3",place:"top",tabs:false,Icon:Mail },
  { id:"calendar",label:"Calendar",title:"Calendar",key:"4",place:"top",tabs:false,Icon:Cal },
  { id:"infra",label:"Cloud",title:"Cloud",key:"5",place:"top",tabs:false,Icon:Cloud },
  { id:"compliance",label:"Compliance",title:"Compliance",key:"6",place:"top",tabs:false,Icon:Shield },
  { id:"audit",label:"Audit",title:"Audit log",key:"8",place:"bottom",tabs:false,Icon:Audit },
  { id:"settings",label:"Settings",title:"Settings",key:"9",place:"bottom",tabs:false,Icon:Settings },
];
export function appForKey(e: KeyboardEvent): AppId | undefined { return e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey ? APPS.find(a => e.code === `Digit${a.key}`)?.id : undefined; }
