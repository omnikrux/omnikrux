import type { ReactNode } from "react";
import s from "./AppStop.module.css";

/** The full-page message that stands in for an app that cannot be shown. Never old data. */
export function AppStop({ title, text, onRetry, onSettings, children }: {
  title: string; text: ReactNode; onRetry?: () => void; onSettings?: () => void; children?: ReactNode;
}) {
  return <div className={s.stop} role="alert"><div>
    <h2>{title}</h2>
    <p>{text}</p>
    {onRetry && <button type="button" className={`${s.btn} ${s.primary}`} onClick={onRetry}>Try again</button>}
    {onSettings && <button type="button" className={s.btn} onClick={onSettings}>Open Settings, Apps</button>}
    {children}
  </div></div>;
}
