import { useEffect, useRef } from "react";
import { pageKey, pressed } from "../chrome/shortcuts";

export type PaletteMode = "all" | "kinds";

/**
 * `Ctrl K` opens the palette on everything, `:` on kinds only. Neither is a shortcut while you type
 * in a field, the YAML editor or a terminal (a shell keeps its Ctrl K), nor under another dialog.
 * Ctrl K's browser default (the address bar's search) never fires when it opens the palette.
 */
export function usePaletteKeys(open: (mode: PaletteMode) => void): void {
  const openRef = useRef(open);
  openRef.current = open;
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      const mode = pressed("palette", e) ? "all" : pressed("kinds", e) ? "kinds" : null;
      // Ctrl K is no field's own key, so a search box doesn't swallow it; ":" is typed text there.
      if (mode === null || !pageKey(e, mode === "all" && e.target instanceof HTMLInputElement)) return;
      e.preventDefault();
      openRef.current(mode);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
}
