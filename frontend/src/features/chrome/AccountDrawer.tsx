import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure, getJson, postJson, putJson } from "../../api/http";
import { ME_KEY, useMe, useSignedIn } from "../../api/session";
import { Drawer } from "../settings/Drawer";
import h from "../settings/HubSettings.module.css";
import { KeyBlock, type Key } from "../signin/KeyBlock";
import { ago } from "../shell/NoticeBell";
import c from "./AccountDrawer.module.css";

export type Section = "password" | "sessions";
type Session = { method: string; created_at: string; last_seen_at: string; current: boolean };

export const SESSIONS_KEY = ["hub", "me", "sessions"] as const;
export const useMySessions = (enabled = true) => useQuery({ queryKey: SESSIONS_KEY, queryFn: () => getJson<Session[]>("/api/hub/me/sessions"), retry: false, enabled });

const RESET = "docker compose exec hub python -m omnikrux.hub reset-break-glass";
const HOW: Record<string, string> = { password: "Password and authenticator", break_glass: "Administrator password", sso: "Single sign-on" };

/** Runs a change and keeps its busy, error and done words. */
function useStep() {
  const [state, setState] = useState<{ busy?: boolean; problem?: string; done?: string }>({});
  const run = async (work: () => Promise<string>) => {
    setState({ busy: true });
    try { setState({ done: await work() }); return true; } catch (e) { setState({ problem: failure(e) }); return false; }
  };
  return { ...state, run };
}

function Note({ problem, done }: { problem?: string; done?: string }) {
  return <>{problem && <p role="alert" className={h.err}>{problem}</p>}{done && <p role="status" className={h.sm}>{done}</p>}</>;
}

function PasswordForm() {
  const [f, setF] = useState({ current: "", password: "", again: "" });
  const step = useStep();
  const client = useQueryClient();
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  async function submit(e: FormEvent) {
    e.preventDefault();
    const ok = await step.run(async () => {
      if (f.password !== f.again) throw new Error("The two new passwords are not the same.");
      await putJson("/api/hub/me/password", { current: f.current, password: f.password });
      await client.invalidateQueries({ queryKey: SESSIONS_KEY });
      return "Password changed. Your other sessions are signed out.";
    });
    if (ok) setF({ current: "", password: "", again: "" });
  }
  return <form className={c.part} onSubmit={e => void submit(e)} aria-label="Change password">
    <h3>Password</h3>
    <label className={h.field}>Current password<input type="password" required autoComplete="current-password" value={f.current} onChange={set("current")} /></label>
    <label className={h.field}>New password<input type="password" required minLength={14} autoComplete="new-password" value={f.password} onChange={set("password")} /><small>At least 14 characters, and not your username or the first part of your email.</small></label>
    <label className={h.field}>New password again<input type="password" required minLength={14} autoComplete="new-password" value={f.again} onChange={set("again")} /></label>
    <Note problem={step.problem} done={step.done} />
    <div className={h.foot}><span /><button type="submit" className={h.primary} disabled={step.busy}>{step.busy ? "Changing…" : "Change password"}</button></div>
  </form>;
}

function AuthenticatorForm({ on, glass }: { on: boolean; glass: boolean }) {
  const [key, setKey] = useState<Key | null>(null);
  const [f, setF] = useState({ code: "", password: "" });
  const step = useStep();
  const client = useQueryClient();
  async function submit(e: FormEvent) {
    e.preventDefault();
    const ok = await step.run(async () => {
      await putJson("/api/hub/me/totp", { totp_key: key!.totp_key, code: f.code, password: f.password });
      await client.invalidateQueries({ queryKey: ME_KEY });
      return on ? "Authenticator replaced. Delete the old OmniKrux entry from your old app." : "Authenticator added.";
    });
    if (ok) { setKey(null); setF({ code: "", password: "" }); }
  }
  return <div className={c.part}>
    <h3>Authenticator</h3>
    <p className={h.sm}>{on ? "On: signing in takes a code from your authenticator app." : "Not set up: signing in takes only your password."}</p>
    {!key ? <div className={h.foot}><span />
      <button type="button" className={h.btn} disabled={step.busy} onClick={() => void step.run(async () => { setKey(await postJson<Key>("/api/hub/me/totp/new")); return ""; })}>{on ? "Replace authenticator" : "Add an authenticator"}</button>
    </div> : <form className={c.part} onSubmit={e => void submit(e)} aria-label={on ? "Replace authenticator" : "Add an authenticator"}>
      <p className={h.sm}>Add this key to the authenticator app, then enter the code it shows.{on && " The old one stops working once you save."}</p>
      <KeyBlock k={key} />
      <label className={h.field}>6-digit code from the app<input required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={f.code} onChange={e => setF({ ...f, code: e.target.value })} /></label>
      {on && <label className={h.field}>Your password<input type="password" required autoComplete="current-password" value={f.password} onChange={e => setF({ ...f, password: e.target.value })} /></label>}
      <div className={h.foot}><button type="button" className={h.btn} onClick={() => setKey(null)}>Cancel</button><button type="submit" className={h.primary} disabled={step.busy}>{on ? "Save new authenticator" : "Add authenticator"}</button></div>
    </form>}
    <Note problem={step.problem} done={step.done} />
    <p className={h.sm}>{glass ? <>Lost the app or the password? Run <code>{RESET}</code> where OmniKrux runs.</> : "Lost your phone or the password? Ask an administrator to reset your sign-in."}</p>
  </div>;
}

function SessionList() {
  const sessions = useMySessions();
  const client = useQueryClient();
  const step = useStep();
  if (sessions.isError) return <p role="alert" className={h.err}>Your sessions could not be read. {failure(sessions.error)}</p>;
  if (!sessions.data) return <p role="status" className={h.sm}>Reading your sessions…</p>;
  const others = sessions.data.filter(x => !x.current).length;
  return <div className={c.part}>
    <ul className={c.list}>
      {sessions.data.map((x, i) => <li key={i} data-current={x.current || undefined}>
        <b>{x.current ? "This browser" : "Another browser"}</b>
        <small>{HOW[x.method] ?? x.method}, signed in {ago(x.created_at)}, last used {ago(x.last_seen_at)}</small>
      </li>)}
    </ul>
    <Note problem={step.problem} done={step.done} />
    <div className={h.foot}><span />
      <button type="button" className={h.btn} disabled={step.busy || others === 0} onClick={() => void step.run(async () => {
        await deleteEmpty("/api/hub/me/sessions");
        await client.invalidateQueries({ queryKey: SESSIONS_KEY });
        return others === 1 ? "The other session is signed out." : `${others} other sessions are signed out.`;
      })}>Sign out everywhere else</button>
    </div>
    <p className={h.sm}>Signing out elsewhere leaves your service tokens working. Stop those in Settings, Service tokens.</p>
  </div>;
}

/** The signed-in person's own sign-in: password and authenticator, or their sessions. */
export default function AccountDrawer({ section, onClose }: { section: Section; onClose(): void }) {
  const user = useSignedIn();
  const provider = useMe().data?.sso?.label ?? "your single sign-on provider";
  if (!user) return null;
  if (section === "sessions") {
    return <Drawer title="Your sessions" hint="Every browser where you are signed in to OmniKrux." onClose={onClose}><SessionList /></Drawer>;
  }
  return <Drawer title="Password and authenticator" onClose={onClose}>
    {user.password ? <>
      <PasswordForm />
      <AuthenticatorForm on={!!user.totp} glass={user.method === "break_glass"} />
    </> : <p>You sign in with {provider}. Change your password and authenticator there.</p>}
  </Drawer>;
}
