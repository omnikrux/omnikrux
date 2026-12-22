import { appName } from "./apps";
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { canNotify, folded, useNotices } from "./useNotices";
import s from "./NoticeBell.module.css";

const hhmm = (d: Date) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
export function ago(iso: string, now = Date.now()): string {
  const sec = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (!Number.isFinite(sec)) return "";
  return sec < 60 ? "just now" : sec < 3600 ? `${Math.round(sec / 60)} min ago` : sec < 86400 ? `${Math.round(sec / 3600)} h ago` : `${Math.round(sec / 86400)} d ago`;
}
const when = (iso: string) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? iso : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" }); };

const GAP = 8;
/** Where the panel goes: under the bell, its right edge on the bell's, then kept at least 8 px inside the window on both sides. */
export function panelPosition(bell: { right: number; bottom: number }, viewportWidth: number): { left: number; top: number; width: number } {
  const width = Math.max(0, Math.min(360, viewportWidth - 2 * GAP));
  return { left: Math.max(GAP, Math.min(bell.right - width, viewportWidth - width - GAP)), top: bell.bottom + 6, width };
}

/** The bell in the top bar: unread count, the notices, and the browser notifications switch. */
export function NoticeBell() {
  const { notices, unread, failed, loadedAt, problem, markRead, markAllRead, dismiss, clearRead, forgetProblem } = useNotices();
  const [open, setOpen] = useState(false);
  const [permission, setPermission] = useState(() => typeof Notification === "undefined" ? "default" : Notification.permission);
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<CSSProperties>();
  useLayoutEffect(() => {
    if (!open) return;
    const put = () => { const b = root.current?.getBoundingClientRect(); if (b) setPlace(panelPosition(b, window.innerWidth)); };
    put();
    window.addEventListener("resize", put);
    return () => window.removeEventListener("resize", put);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    panel.current?.focus();
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => { document.removeEventListener("mousedown", away); forgetProblem(); };
  }, [open, forgetProblem]);

  return <div className={s.bell} ref={root} onBlur={e => { if (open && e.relatedTarget && !root.current?.contains(e.relatedTarget as Node)) setOpen(false); }} onKeyDown={e => { if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); (root.current?.firstElementChild as HTMLElement | null)?.focus(); } }}>
    <button type="button" className={s.bellBtn} aria-expanded={open} aria-haspopup="dialog" aria-label={failed ? "Notices, could not load" : unread ? `Notices, ${unread} unread` : "Notices"} onClick={() => setOpen(o => !o)}>
      <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M6 17h12l-1.5-2v-4.5a4.5 4.5 0 0 0-9 0V15zM10 20h4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" /></svg>
      {failed ? <span className={s.badge} aria-hidden="true">!</span> : unread > 0 && <span className={s.badge} aria-hidden="true">{unread > 99 ? "99+" : unread}</span>}
    </button>
    {open && <div className={s.panel} ref={panel} style={place} tabIndex={-1} role="dialog" aria-label="Notices">
      <div className={s.head}>
        <h2>Notices</h2>
        {!failed && notices.length > 0 && <span className={s.bulk}>
        <button type="button" className={s.btn} disabled={unread === notices.length} onClick={() => { panel.current?.focus(); void clearRead(); }}>Clear read</button>
        {unread > 0 && <button type="button" className={s.btn} onClick={() => { panel.current?.focus(); void markAllRead(); }}>Mark all read</button>}
      </span>}
      </div>
      {problem && <p className={s.err} role="alert">{problem}</p>}
      {failed && <p className={s.err} role="alert">Could not load notices. {loadedAt ? `Last loaded at ${hhmm(loadedAt)}.` : "Nothing has loaded yet."}</p>}
      {!failed && notices.length === 0 && <div className={s.empty}><b>No notices.</b><span className={s.sm}>New alerts, invites and reminders show up here.</span></div>}
      {!failed && notices.length > 0 && <ul className={s.notices}>{folded(notices).map(({ n, count }) => <li key={n.id} className={s.notice} data-unread={n.read ? undefined : ""}>
        <strong>{n.title}{count > 1 && <span className={s.sm}> ×{count}</span>}</strong>
        <span className={s.sm}><span className={`okx-badge okx-badge--plain ${s.level}`} data-level={n.level}>{n.level === "critical" ? "Critical" : n.level === "warning" ? "Warning" : "Info"}</span> {appName(n.app)}{n.when ? `, ${when(n.when)}` : ""}, {ago(n.created_at)}</span>
        {n.link && <a href={n.link.replace(/^\/#/, "#")} onClick={() => { void markRead(n.id); setOpen(false); }}>Open</a>}
        {!n.link && !n.read && <button type="button" className={s.btn} onClick={() => { panel.current?.focus(); void markRead(n.id); }}>Mark read</button>}
        <button type="button" className={s.dismiss} aria-label={`Dismiss ${n.title}`} onClick={e => {
          const row = e.currentTarget.parentElement!;
          const next = (row.nextElementSibling ?? row.previousElementSibling)?.querySelector<HTMLElement>("[aria-label^='Dismiss ']");
          (next ?? panel.current)?.focus();
          void dismiss(n);
        }}>&times;</button>
      </li>)}</ul>}
      <div className={s.foot}>
      <p className={s.sm}>Read notices older than 30 days go away on their own.</p>
      <p className={s.sm}>
        {!canNotify() ? "Browser notifications need HTTPS or localhost."
          : permission === "denied" ? "Browser notifications are blocked for this site."
          : permission === "granted" ? "Browser notifications are on."
          : <button type="button" className={s.btn} onClick={() => void Notification.requestPermission().then(p => setPermission(p))}>Turn on browser notifications</button>}
      </p>
      </div>
    </div>}
  </div>;
}
