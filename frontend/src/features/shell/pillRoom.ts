// The two floating pills share the bottom right corner: each tells the page how much of it it takes (its width and the
// 8px gap), so the terminal's can stand beside the assistant's and the key strip can end before both.
import { useCallback, useRef } from "react";

export function usePillRoom(name: "--okx-assist-pill" | "--okx-term-pill") {
  const stop = useRef<(() => void) | null>(null);
  return useCallback((el: HTMLElement | null) => {
    stop.current?.();
    stop.current = null;
    if (!el) return;
    const root = document.documentElement.style, put = () => root.setProperty(name, `${el.offsetWidth + 8}px`);
    put();
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(put) : null;
    watch?.observe(el);
    stop.current = () => { watch?.disconnect(); root.removeProperty(name); };
  }, [name]);
}
