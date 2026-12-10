import { useSyncExternalStore } from "react";

export type Mode = "interactive" | "code";
const KEY = "okx.infra.mode";
const listeners = new Set<() => void>();
const read = (): Mode => { try { return localStorage.getItem(KEY) === "code" ? "code" : "interactive"; } catch { return "interactive"; } };
const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };

export function setMode(mode: Mode) {
  try { localStorage.setItem(KEY, mode); } catch { /* remembered only for this page */ }
  listeners.forEach(fn => fn());
}
export const useMode = (): Mode => useSyncExternalStore(subscribe, read);
