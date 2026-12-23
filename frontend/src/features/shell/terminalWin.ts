// Where the agent terminal is: on its page, or in a floating window over every page. Startup side, tiny;
// the window and its pill are a lazy chunk (`TerminalLauncher`). Kept per browser.
import { useSyncExternalStore } from "react";

export interface TermWin { where: "page" | "window"; mode: "closed" | "min" | "normal" | "full"; x?: number; y?: number; w?: number; h?: number }
const KEY = "omnikrux.terminal.window";
const read = (): TermWin => {
  try { const o = JSON.parse(localStorage.getItem(KEY) ?? "null") as Partial<TermWin> | null; if (o && (o.where === "page" || o.where === "window")) return { ...o, where: o.where, mode: o.mode ?? "normal" }; } catch { /* no storage: the page */ }
  return { where: "page", mode: "normal" };
};
let s = read();
const subs = new Set<() => void>();
export const getTermWin = () => s;
export function setTermWin(patch: Partial<TermWin>) {
  s = { ...s, ...patch };
  try { localStorage.setItem(KEY, JSON.stringify(s)); } catch { /* the place is just not remembered */ }
  subs.forEach(f => f());
}
export const useTermWin = (): TermWin => useSyncExternalStore(f => { subs.add(f); return () => { subs.delete(f); }; }, () => s);
/** Ctrl and the backquote key: on the page it opens the terminal page, as a window it shows or minimizes it. */
export const toggleTerminal = () => {
  if (s.where === "page") { location.hash = "#/agents"; return; }
  setTermWin({ mode: s.mode === "min" || s.mode === "closed" ? "normal" : "min" });
};
/** Phones have no floating windows: the terminal is its page there. */
const PHONE = "(max-width: 767px)";
export const usePhone = () => useSyncExternalStore(f => { const m = window.matchMedia?.(PHONE); m?.addEventListener("change", f); return () => m?.removeEventListener("change", f); }, () => window.matchMedia?.(PHONE).matches ?? false);
