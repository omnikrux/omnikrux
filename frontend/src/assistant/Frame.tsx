// The assistant's window (D26): moved, resized, fullscreen, back to its pill. The shell loads this lazily.
// What is inside the window is Body (phase 4); the window itself is the shared FloatWindow.
import { lazy, Suspense, type KeyboardEvent } from "react";
import { appName } from "../features/shell/apps";
import { setWin, useAssistant } from "../features/shell/assistant";
import { fitTo, FloatWindow, resizedTo, type Dir, type Geo, type Limits } from "../features/shell/FloatWindow";
import { chip } from "./chip";
import { Icon } from "./Icon";
import { useContext_ } from "./ctx";
import { useChat } from "./chat";
import s from "./Frame.module.css";

const Body = lazy(() => import("./Body"));
export const MIN_W = 340, MIN_H = 360;
const LIMITS: Limits = { minW: MIN_W, minH: MIN_H, w: 420, h: 620 };
export const fit = (g: Partial<Geo>, vw = innerWidth, vh = innerHeight) => fitTo(g, LIMITS, vw, vh);
export const resized = (dir: Dir, g: Geo, dx: number, dy: number) => resizedTo(dir, g, dx, dy, LIMITS);
const leave = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); document.querySelector<HTMLElement>("main[data-page-keys]")?.focus({ preventScroll: true }); } };

export default function Frame({ phone }: { phone: boolean }) {
  const win = useAssistant("win"), hold = useAssistant("hold"), ctx = useContext_();
  const conv = useChat("conv"), priv = useChat("priv");
  const title = ctx ? chip(ctx, appName(ctx.app)) : "";
  return (
    <FloatWindow win={win} setWin={setWin} limits={LIMITS} phone={phone} label="OmniKrux assistant" hidden={hold || win.mode === "min"} title={<><Icon name="assistant" />OmniKrux assistant</>}
      closeLabel="Close the window and put the pill back in the corner" onMin={() => setWin({ mode: "min" })}
      onClose={() => setWin({ mode: "min", x: undefined, y: undefined, w: undefined, h: undefined })} onKeyDown={leave}>
      {title && <p className={s.chip} title={title}><b>{title}</b></p>}
      <a className={s.page} href={priv || !conv ? "#/assistant" : `#/assistant/${encodeURIComponent(conv)}`}>Open as a page</a>
      <div className={s.body}><Suspense fallback={<p className={s.quiet} role="status">Loading the assistant…</p>}><Body /></Suspense></div>
    </FloatWindow>
  );
}
