import { lazy, Suspense, useContext, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import { SignedInGrants, useMe, useSignedIn, type Grant } from "../../api/session";
import { signOut } from "../../api/signOut";
import { panelPosition } from "../shell/NoticeBell";
import type { Section } from "./AccountDrawer";
import s from "./AccountMenu.module.css";

const AccountDrawer = lazy(() => import("./AccountDrawer"));

const initials = (name: string) => name.split(/[\s\-_.@]+/).filter(Boolean).slice(0, 2).map(w => w[0]).join("").toUpperCase() || "?";

/** The person's access in the invite's plain words. */
export function roleWords(grants: Grant[]): string {
  if (grants.some(g => g.app === "omnikrux" && g.role === "admin")) return "Runs OmniKrux";
  if (grants.some(g => g.role === "operator" || g.role === "admin")) return "Makes changes";
  return "Looks only";
}

/** Who is signed in: their password, authenticator and sessions, the settings and the way out. Draws nothing until the hub says who you are. */
export function AccountMenu() {
  const client = useQueryClient();
  const user = useSignedIn();
  const grants = useContext(SignedInGrants);
  const provider = useMe().data?.sso?.label;
  const [open, setOpen] = useState(false);
  const [drawer, setDrawer] = useState<Section | null>(null);
  const [problem, setProblem] = useState("");
  const [place, setPlace] = useState<CSSProperties>();
  const root = useRef<HTMLSpanElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  // Same key as the sessions drawer, so the count and the list agree.
  const sessions = useQuery({ queryKey: ["hub", "me", "sessions"], queryFn: () => getJson<unknown[]>("/api/hub/me/sessions"), retry: false, enabled: open && !!user });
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
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  if (!user) return null;
  const show = (section: Section) => { setOpen(false); setDrawer(section); };
  const count = sessions.data?.length;
  return (
    <span className={s.account} ref={root}
      onBlur={(e) => { if (open && e.relatedTarget && !root.current?.contains(e.relatedTarget as Node)) setOpen(false); }}
      onKeyDown={(e) => { if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); (root.current?.firstElementChild as HTMLElement | null)?.focus(); } }}>
      <button type="button" className={`okx-btn okx-btn--ghost okx-btn--sm ${s.name}`} aria-expanded={open} aria-haspopup="dialog" aria-label={`Account: ${user.name}`}
        onClick={() => setOpen((o) => !o)}><span className={s.avatar} aria-hidden="true">{initials(user.name)}</span><span>{user.name}</span></button>
      {open && <div className={s.panel} ref={panel} style={place} tabIndex={-1} role="dialog" aria-label="Your account">
        <div className={s.head}>
          <span className={s.avatar} data-big aria-hidden="true">{initials(user.name)}</span>
          <div><strong>{user.name}</strong>{user.email && <span className={s.sm}>{user.email}</span>}<span className={s.sm}>{roleWords(grants)}</span></div>
        </div>
        <div className={s.items}>
          {user.password
            ? <button type="button" onClick={() => show("password")}>Password and authenticator</button>
            : <p className={s.sm}>You sign in with {provider ?? "single sign-on"}. Change your password there.</p>}
          <button type="button" onClick={() => show("sessions")}>Sessions{count ? <span className={s.sm}>{count} open</span> : null}</button>
          <a href="#/settings" onClick={() => setOpen(false)}>Settings</a>
          <a href="https://omnikrux.com/docs/" target="_blank" rel="noopener noreferrer">Help and docs</a>
        </div>
        {problem && <p role="alert">{problem}</p>}
        <button type="button" className="okx-btn okx-btn--sm" onClick={() => signOut(client).catch((e: Error) => setProblem(e.message))}>Sign out</button>
      </div>}
      {drawer && <Suspense><AccountDrawer section={drawer} onClose={() => { setDrawer(null); (root.current?.firstElementChild as HTMLElement | null)?.focus(); }} /></Suspense>}
    </span>
  );
}
