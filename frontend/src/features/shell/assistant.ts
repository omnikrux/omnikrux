// The assistant's startup-side state: what is in view, the prepared changes and where its window is.
// Every app imports `useAssistantContext` and `useProposals` from here (the hub shares this module with them).
// Kept small on purpose: the startup bundle has about 1,000 bytes to spare. The pill and window are lazy chunks (`assistant/`).
import { useEffect, useSyncExternalStore } from "react";

export interface AssistantRef { kind?: string; cluster?: string; namespace?: string; name?: string; id?: string }
export interface AssistantContext { app: string; page?: string; ref?: AssistantRef; selection?: AssistantRef[]; filters?: Record<string, string> }
/** A change the assistant prepared and the person has not reviewed. The window and the app fill the rest. */
export interface Proposal { id: string; app: string; kind: string; title: string; ref?: AssistantRef; [more: string]: unknown }
export interface WinState { mode: "min" | "normal" | "full"; x?: number; y?: number; w?: number; h?: number }
/** base: the shell's app and page. detail: what the shown app adds (`assistant/ctx.ts` joins them). hold: a dialog is open, the window waits as its pill (not saved). */
interface State { base: AssistantContext | null; detail: AssistantContext | null; proposals: Proposal[]; win: WinState; hold: boolean }

const s: State = { base: null, detail: null, proposals: [], win: { mode: "min" }, hold: false };
const subs = new Set<() => void>();
export const get = <K extends keyof State>(k: K): State[K] => s[k];
export function put(patch: Partial<State>) {
  Object.assign(s, patch);
  subs.forEach(f => f());
}
export const useAssistant = <K extends keyof State>(k: K): State[K] => useSyncExternalStore(f => { subs.add(f); return () => { subs.delete(f); }; }, () => s[k]);
export const setWin = (patch: Partial<WinState>) => put({ win: { ...s.win, ...patch } });
/** Alt+A: pill and window swap. */
export const toggleAssistant = () => setWin({ mode: s.win.mode === "min" ? "normal" : "min" });

/** An app says what is in view (the object, selected rows, the filters); cleared when its page goes away. The window keeps the first 20 rows. */
export function useAssistantContext(c: AssistantContext | null) {
  const key = JSON.stringify(c);
  // null: a pane that is not in front says nothing, so it cannot overwrite the pane that is.
  useEffect(() => { if (key === "null") return; put({ detail: JSON.parse(key) }); return () => put({ detail: null }); }, [key]);
}

/** The prepared changes for an app, or for one object of it (every field `ref` names must match). */
export function useProposals(app: string, ref?: AssistantRef): Proposal[] {
  return useAssistant("proposals").filter(p => p.app === app && (!ref || Object.entries(ref).every(([k, v]) => v === undefined || p.ref?.[k as keyof AssistantRef] === v)));
}
