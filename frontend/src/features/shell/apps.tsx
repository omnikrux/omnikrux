import type { JSX, SVGProps } from "react";
import type { AppId } from "./workspace";
export interface AppDef { id: AppId; label: string; title: string; key: string; place: "logo" | "top" | "bottom"; tabs: boolean; Icon: () => JSX.Element }
// One outline icon per app; the shared attributes are written once to keep the startup bundle small.
const icon = (d: string, p?: SVGProps<SVGPathElement>) => () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d={d} fill="none" stroke="currentColor" strokeWidth="1.5" {...p} /></svg>;
const round = { strokeLinejoin: "round" } as const;
const Kube = icon("M12 2 21 7v10l-9 5-9-5V7z M12 2v20M3 7l18 10M21 7 3 17");
const Pulse = icon("M2 12h4l3-7 4 14 3-7h6", { ...round, strokeLinecap: "round" });
const Cal = icon("M4 6h16v14H4z M4 10h16M8 3v5M16 3v5", round);
const Cloud = icon("M7 18a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 18 10.5 3.8 3.8 0 0 1 17.5 18z", round);
const Clipboard = icon("M6 5h12v16H6z M9 3h6v4H9z M9 14l2 2 4-4.5", round);
const Shield = icon("M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M12 8v5 M12 16v.5", round);
const Audit = icon("M5 3h14v18H5z M8 8h8M8 12h8M8 16h5");
const Settings = icon("M4 12a8 8 0 1 0 16 0a8 8 0 1 0-16 0M9 12a3 3 0 1 0 6 0a3 3 0 1 0-6 0");
const Terminal = icon("M3 5h18v14H3z M7 10l3 2.5L7 15 M12.5 15H17", round);
const Chat = icon("M5 5h14v10H10l-4 4v-4H5z", round);
const Mail = icon("M3 6h18v12H3z M3 7l9 6 9-6", round);
export const APPS: readonly AppDef[] = [
  // The logo opens Today; it has no rail button of its own.
  { id:"today",label:"Today",title:"Today",key:"0",place:"logo",tabs:false,Icon:Audit },
  { id:"kubernetes",label:"Kubernetes",title:"Kubernetes",key:"1",place:"top",tabs:true,Icon:Kube },
  { id:"monitoring",label:"Monitoring",title:"Monitoring",key:"2",place:"top",tabs:true,Icon:Pulse },
  { id:"email",label:"Email",title:"Email",key:"3",place:"top",tabs:false,Icon:Mail },
  { id:"calendar",label:"Calendar",title:"Calendar",key:"4",place:"top",tabs:false,Icon:Cal },
  { id:"infra",label:"Cloud",title:"Cloud",key:"5",place:"top",tabs:false,Icon:Cloud },
  { id:"compliance",label:"Compliance",title:"Compliance",key:"6",place:"top",tabs:false,Icon:Clipboard },
  { id:"secops",label:"Security",title:"Security",key:"7",place:"top",tabs:false,Icon:Shield },
  // The Chat page (Alt A still opens the window elsewhere).
  { id:"assistant",label:"Chat",title:"Chat",key:"",place:"top",tabs:false,Icon:Chat },
  // No Alt+digit is left: it opens from the rail, the palette and #/agents.
  { id:"agents",label:"Agent terminal",title:"Agent terminal",key:"",place:"top",tabs:false,Icon:Terminal },
  { id:"audit",label:"Audit",title:"Audit log",key:"8",place:"bottom",tabs:false,Icon:Audit },
  { id:"settings",label:"Settings",title:"Settings",key:"9",place:"bottom",tabs:false,Icon:Settings },
];
export function appForKey(e: KeyboardEvent): AppId | undefined { return e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey ? APPS.find(a => e.code === `Digit${a.key}`)?.id : undefined; }
/** An app's name as the rail writes it; the hub's own records are OmniKrux's. */
export const appName = (id: string) => (id === "hub" ? "OmniKrux" : APPS.find((a) => a.id === id)?.title ?? id);
