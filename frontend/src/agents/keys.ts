import type { Side } from "./layout";

/** What a pane key asks for. Split, go and size carry the side the arrow points to. */
export type PaneKey = { k: "split" | "go" | "size"; side: Side } | { k: "zoom" | "window" | "close" };
export const ARROW_SIDE: Record<string, Side> = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };
type Keys = Pick<KeyboardEvent, "key" | "code" | "ctrlKey" | "shiftKey" | "altKey" | "metaKey">;

/**
 * Ctrl Shift with an arrow splits, Alt with an arrow goes to the pane on that side, Alt Shift with an arrow moves the
 * divider that way. Ctrl Shift X fills the area, O opens the window, K closes the terminal. The browser keeps Ctrl Shift
 * W, T and N for itself, so none of those is used.
 */
export function paneKey(e: Keys): PaneKey | null {
  if (e.metaKey) return null;
  const side = ARROW_SIDE[e.key];
  if (side) {
    if (e.ctrlKey && e.shiftKey && !e.altKey) return { k: "split", side };
    if (e.altKey && !e.ctrlKey) return { k: e.shiftKey ? "size" : "go", side };
    return null;
  }
  if (!e.ctrlKey || !e.shiftKey || e.altKey) return null;
  const l = e.code.startsWith("Key") ? e.code.slice(3) : e.key.toUpperCase(); // the code survives other layouts
  return l === "X" ? { k: "zoom" } : l === "O" ? { k: "window" } : l === "K" ? { k: "close" } : null;
}

/** The keys as the Keys list and the tooltips show them. */
export const SPLIT_KEYS: Record<Side, string> = { left: "Ctrl Shift Left Arrow", right: "Ctrl Shift Right Arrow", up: "Ctrl Shift Up Arrow", down: "Ctrl Shift Down Arrow" };
