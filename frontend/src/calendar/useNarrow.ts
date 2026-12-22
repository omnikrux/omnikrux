import { useEffect, useState } from "react";

/** True while the window is at most `px` wide (a phone is 760 and below, as the layout). */
export function useNarrow(px = 760): boolean {
  const query = `(max-width: ${px}px)`;
  const [on, setOn] = useState(() => typeof window.matchMedia === "function" && window.matchMedia(query).matches);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const m = window.matchMedia(query);
    const change = () => setOn(m.matches);
    change();
    m.addEventListener?.("change", change);
    return () => m.removeEventListener?.("change", change);
  }, [query]);
  return on;
}
