// Where the assistant's open window is, so the terminal's pill and first window can stay clear of it.
// The two are separate lazy chunks; the page is the one place they meet.
import { useEffect, useState } from "react";

const WIN = 'section[aria-label="OmniKrux assistant"]';
export type Box = { left: number; top: number; right: number; bottom: number };

/** The box of the assistant's window while it is showing (not minimized, not held by a dialog), else null. Follows moves and resizes. */
export function useAssistantBox(): Box | null {
  const [box, setBox] = useState<Box | null>(null);
  useEffect(() => {
    let frame = 0;
    const look = () => {
      frame = 0;
      const el = document.querySelector<HTMLElement>(WIN);
      const r = el && !el.hidden ? el.getBoundingClientRect() : null;
      const next = r && r.width > 0 ? { left: r.left, top: r.top, right: r.right, bottom: r.bottom } : null;
      setBox((b) => (b === next || (b && next && b.left === next.left && b.top === next.top && b.right === next.right && b.bottom === next.bottom) ? b : next));
    };
    const soon = () => { frame ||= requestAnimationFrame(look); };
    const watch = new MutationObserver(soon);
    watch.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["style", "hidden"] });
    addEventListener("resize", soon);
    look();
    return () => { watch.disconnect(); removeEventListener("resize", soon); cancelAnimationFrame(frame); };
  }, []);
  return box;
}

/** The left edge floating things may use: the page area's, so the side menu is never covered (the screen's edge when there is none). */
export const roomLeft = () => (document.querySelector("[data-assistant-bounds]")?.getBoundingClientRect().left ?? 0) + 8;
