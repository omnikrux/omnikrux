// The floating window both the assistant and the agent terminal use: moved, resized from every edge, fullscreen,
// minimized to a pill, kept inside the browser. What is inside, and what the pill is, belongs to the caller.
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { Icon } from "../../assistant/Icon";
import s from "./FloatWindow.module.css";

export interface Geo { x: number; y: number; w: number; h: number }
export interface Place { mode: string; x?: number; y?: number; w?: number; h?: number }
/** Smallest size, the size a new window starts with. */
export interface Limits { minW: number; minH: number; w: number; h: number }
export const KEEP = 96, HEADER = 72; // HEADER: a new window starts below the page's top buttons
const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), Math.max(lo, hi));

/** Inside the browser window, never fully off screen: at least the title bar stays visible. */
export function fitTo(g: Partial<Geo>, l: Limits, vw = innerWidth, vh = innerHeight): Geo {
  const w = clamp(g.w ?? l.w, l.minW, vw), h = clamp(g.h ?? l.h, l.minH, g.y === undefined ? vh - HEADER - 20 : vh);
  return { w, h, x: clamp(g.x ?? vw - w - 20, KEEP - w, vw - KEEP), y: clamp(g.y ?? vh - h - 20, g.y === undefined ? HEADER : 0, vh - 40) };
}
export type Dir = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
const DIRS: Dir[] = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];
/** One edge or corner dragged by (dx, dy): the opposite edge stays put, the minimum size holds. */
export function resizedTo(dir: Dir, g: Geo, dx: number, dy: number, l: Pick<Limits, "minW" | "minH">): Geo {
  let { x, y, w, h } = g;
  if (dir.includes("e")) w = Math.max(l.minW, g.w + dx);
  if (dir.includes("s")) h = Math.max(l.minH, g.h + dy);
  if (dir.includes("w")) { w = Math.max(l.minW, g.w - dx); x = g.x + g.w - w; }
  if (dir.includes("n")) { h = Math.max(l.minH, g.h - dy); y = g.y + g.h - h; }
  return { x, y, w, h };
}

// The window clicked last is in front: two layers only (31 behind, 32 in front), so a window never climbs over a dialog. The pills stay at 30.
let front = 0, seq = 0;
const watchers = new Set<() => void>();
const bringFront = (id: number) => { if (front !== id) { front = id; watchers.forEach((w) => w()); } };
const watchFront = (w: () => void) => { watchers.add(w); return () => { watchers.delete(w); }; };

export interface FloatProps {
  win: Place;
  setWin(patch: Partial<Place>): void;
  limits: Limits;
  phone: boolean;
  label: string; // the window's name, for screen readers
  title: ReactNode; // icon and name in the bar
  closeLabel: string;
  onMin: () => void;
  onClose: () => void;
  onKeyDown?: (e: KeyboardEvent) => void;
  hidden?: boolean;
  children: ReactNode;
}

export function FloatWindow({ win, setWin, limits, phone, label, title, closeLabel, onMin, onClose, onKeyDown, hidden, children }: FloatProps) {
  const [live, setLive] = useState<Geo | null>(null);
  const id = useRef(0);
  if (!id.current) id.current = ++seq;
  useEffect(() => { if (!hidden) bringFront(id.current); }, [hidden]); // opened, or shown again from its pill
  const z = useSyncExternalStore(watchFront, () => (front === id.current ? 32 : 31));
  const [, tick] = useState(0);
  const full = win.mode === "full";
  // Focus goes back to what had it when the window showed, once it closes or is minimised. A layout effect: it reads
  // the focus before the window's own content takes it, and before a hidden window loses it.
  const box = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (hidden) return;
    const from = document.activeElement as HTMLElement | null, el = box.current;
    return () => {
      const at = document.activeElement;
      if (from?.isConnected && from !== document.body && (!at || at === document.body || el?.contains(at))) from.focus({ preventScroll: true });
    };
  }, [hidden]);
  // The browser got smaller: pull the window back in.
  const place = useRef(win); place.current = win;
  useEffect(() => {
    const on = () => { tick(n => n + 1); const w = place.current; if (w.x !== undefined) setWin(fitTo(w, limits)); };
    addEventListener("resize", on);
    return () => removeEventListener("resize", on);
  }, [setWin, limits]);
  const geo = live ?? fitTo(win, limits);
  // Fullscreen fills the content area below the top bar; the rail stays.
  const bounds = full || phone ? document.querySelector("[data-assistant-bounds]")?.getBoundingClientRect() : undefined;
  const style = { zIndex: z, minWidth: phone ? 0 : limits.minW, minHeight: phone ? 0 : limits.minH, ...(bounds ? { left: bounds.left, top: bounds.top, width: bounds.width, height: bounds.height } : { left: geo.x, top: geo.y, width: geo.w, height: geo.h }) };

  const gesture = (e: PointerEvent, dir: Dir | "move") => {
    if (full || phone || e.button !== 0 || (e.target as HTMLElement).closest("button")) return;
    const from = geo, sx = e.clientX, sy = e.clientY;
    const el = e.currentTarget as HTMLElement;
    el.setPointerCapture(e.pointerId);
    let last = from, moved = false;
    const move = (m: globalThis.PointerEvent) => {
      const dx = m.clientX - sx, dy = m.clientY - sy;
      moved = true;
      last = fitTo(dir === "move" ? { ...from, x: from.x + dx, y: from.y + dy } : resizedTo(dir, from, dx, dy, limits), limits);
      setLive(last);
    };
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); if (moved) setWin(last); setLive(null); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  };
  const step = (e: KeyboardEvent) => {
    const d = { ArrowLeft: [-16, 0], ArrowRight: [16, 0], ArrowUp: [0, -16], ArrowDown: [0, 16] }[e.key];
    if (!d || e.target !== e.currentTarget || full || phone) return;
    e.preventDefault();
    setWin(fitTo({ ...geo, x: geo.x + d[0], y: geo.y + d[1] }, limits));
  };
  const toggleFull = () => setWin({ mode: full ? "normal" : "full" });
  return (
    <section ref={box} className={s.win} style={style} data-mode={win.mode} data-phone={phone || undefined} hidden={hidden} role="dialog" aria-modal="false" aria-label={label}
      onPointerDownCapture={() => bringFront(id.current)} onKeyDown={onKeyDown}>
      <header className={s.bar} tabIndex={0} aria-label={`${label} window. Arrow keys move it.`} onPointerDown={e => gesture(e, "move")} onDoubleClick={e => { if (!phone && !(e.target as HTMLElement).closest("button")) toggleFull(); }} onKeyDown={step}>
        <strong className={s.name}>{title}</strong>
        <span className={s.grow} />
        <button type="button" onClick={onMin} aria-label="Minimize to the pill"><Icon name="min" size={15} /></button>
        {!phone && <button type="button" onClick={toggleFull} aria-label={full ? "Restore the window" : "Fullscreen"}><Icon name={full ? "restore" : "full"} size={15} /></button>}
        <button type="button" onClick={onClose} aria-label={closeLabel}><Icon name="close" size={15} /></button>
      </header>
      {children}
      {!full && !phone && DIRS.map(d => <span key={d} className={s.edge} data-dir={d} onPointerDown={e => gesture(e, d)} />)}
    </section>
  );
}
