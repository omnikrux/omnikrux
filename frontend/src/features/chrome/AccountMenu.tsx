import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useMe, useSignedIn } from "../../api/session";
import { signOut } from "../../api/signOut";
import { panelPosition } from "../shell/NoticeBell";
import s from "./AccountMenu.module.css";

const RESET = "docker compose exec hub python -m omnikrux.hub reset-break-glass";

/** Who is signed in: how to change the password, the settings and the way out. Draws nothing until the hub says who you are. */
export function AccountMenu() {
  const client = useQueryClient();
  const user = useSignedIn();
  const provider = useMe().data?.sso?.label;
  const [open, setOpen] = useState(false);
  const [problem, setProblem] = useState("");
  const [place, setPlace] = useState<CSSProperties>();
  const root = useRef<HTMLSpanElement>(null);
  const panel = useRef<HTMLDivElement>(null);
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
  return (
    <span className={s.account} ref={root}
      onBlur={(e) => { if (open && e.relatedTarget && !root.current?.contains(e.relatedTarget as Node)) setOpen(false); }}
      onKeyDown={(e) => { if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); (root.current?.firstElementChild as HTMLElement | null)?.focus(); } }}>
      <button type="button" className={`okx-btn okx-btn--ghost okx-btn--sm ${s.name}`} aria-expanded={open} aria-haspopup="dialog" aria-label={`Account: ${user.name}`}
        onClick={() => setOpen((o) => !o)}><span>{user.name}</span></button>
      {open && <div className={s.panel} ref={panel} style={place} tabIndex={-1} role="dialog" aria-label="Your account">
        <strong>{user.name}</strong>
        {user.email && <span className={s.sm}>{user.email}</span>}
        {user.method === "break_glass" ? <>
          <p>To change your password or replace the authenticator, run this where OmniKrux runs:</p>
          <code className={s.code}>{RESET}</code>
          <p className={s.sm}>It also ends your sessions and service tokens. <a href="https://omnikrux.com/docs/user/sign-in" target="_blank" rel="noreferrer">Kubernetes and other installs</a></p>
        </> : <p>You signed in with {provider ?? "single sign-on"}. Change your password there.</p>}
        <a href="#/settings" onClick={() => setOpen(false)}>Settings and sessions</a>
        {problem && <p role="alert">{problem}</p>}
        <button type="button" className="okx-btn okx-btn--sm" onClick={() => signOut(client).catch((e: Error) => setProblem(e.message))}>Sign out</button>
      </div>}
    </span>
  );
}
