import { createContext } from "react";
import type { ScopeCluster } from "../chrome/TopBar";
import type { PaletteSelection } from "../palette/CommandPalette";
import type { RowAction } from "../actions/tools";
export interface PaletteTarget { selection:PaletteSelection|null; onKind:(key:string)=>void; onRowAction:(action:RowAction)=>void; onNewYaml:()=>void }
export const ShellBridge=createContext<{setScope:(scope:ScopeCluster[]|null)=>void;setPaletteTarget:(target:PaletteTarget|null)=>void}>({setScope:()=>{},setPaletteTarget:()=>{}});
// "New from YAML" asked for where no resource list is open (Home): the list that opens next takes it.
let asked = false;
export const askNewYaml = () => { asked = true; };
export const takeNewYaml = () => { const was = asked; asked = false; return was; };
