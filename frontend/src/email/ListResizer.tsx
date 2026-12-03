import { useEffect, useState, type KeyboardEvent, type PointerEvent, type RefObject } from "react";
import s from "./EmailApp.module.css";

const KEY = "omnikrux.email.listWidth";
export const LIST_MIN = 260;
const LIST_DEFAULT = 404;
const READING_MIN = 320;
const STEP = 16;

/** The mail list's width in pixels, remembered in this browser. The CSS keeps it inside the window as it shrinks. */
export function useListWidth(): [number, (n: number) => void] {
  const [width, setWidth] = useState(() => {
    try { const n = Number(localStorage.getItem(KEY)); return Number.isFinite(n) && n >= LIST_MIN ? n : LIST_DEFAULT; } catch { return LIST_DEFAULT; }
  });
  useEffect(() => { try { localStorage.setItem(KEY, String(width)); } catch { /* shortcut: a blocked store only loses the width on reload */ } }, [width]);
  return [width, setWidth];
}

/** The line between the list and the reading pane: drag it, or focus it and use the arrow keys, Home and End. */
export function ListResizer({ list, width, onWidth }: { list: RefObject<HTMLElement | null>; width: number; onWidth(n: number): void }) {
  const widest = () => {
    const el = list.current, app = el?.parentElement;
    return el && app ? Math.max(LIST_MIN, app.getBoundingClientRect().right - el.getBoundingClientRect().left - READING_MIN) : Infinity; // not laid out yet: the CSS clamps
  };
  const fit = (n: number) => Math.round(Math.min(widest(), Math.max(LIST_MIN, n)));
  const shown = Math.min(width, widest()); // what the CSS shows after the window got smaller
  const [dragging, setDragging] = useState(false);
  function drag(e: PointerEvent<HTMLDivElement>) {
    if (e.button !== 0 || !list.current) return;
    e.preventDefault();
    const handle = e.currentTarget;
    const left = list.current.getBoundingClientRect().left;
    handle.setPointerCapture?.(e.pointerId);
    const move = (m: globalThis.PointerEvent) => onWidth(fit(m.clientX - left));
    setDragging(true);
    const stop = () => { setDragging(false); handle.removeEventListener("pointermove", move); handle.removeEventListener("pointerup", stop); handle.removeEventListener("pointercancel", stop); };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", stop);
    handle.addEventListener("pointercancel", stop);
  }
  function key(e: KeyboardEvent<HTMLDivElement>) {
    const to = e.key === "ArrowLeft" ? shown - STEP : e.key === "ArrowRight" ? shown + STEP : e.key === "Home" ? LIST_MIN : e.key === "End" ? widest() : null;
    if (to === null) return;
    e.preventDefault();
    onWidth(fit(to));
  }
  return <div role="separator" aria-orientation="vertical" aria-label="Mail list width" tabIndex={0} className={s.resize} data-dragging={dragging || undefined} data-px={`${Math.round(shown)} px`}
    aria-valuemin={LIST_MIN} aria-valuemax={list.current ? widest() : undefined} aria-valuenow={Math.round(shown)}
    onPointerDown={drag} onKeyDown={key} />;
}
