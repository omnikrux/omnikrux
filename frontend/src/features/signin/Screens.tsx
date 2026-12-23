import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { postJson } from "../../api/http";
import { ME_KEY, type Me } from "../../api/session";
import { signOut } from "../../api/signOut";
import { KeyBlock, type Key } from "./KeyBlock";
import s from "./signin.module.css";

function Frame({ title, intro, children }: { title: string; intro?: string; children: ReactNode }) {
  return (
    <div className={s.page}>
      <main className={s.box}>
        <div className={s.brand}>OmniKrux</div>
        <div><h1>{title}</h1>{intro && <p>{intro}</p>}</div>
        {children}
      </main>
    </div>
  );
}

function Alert({ text }: { text: string | null }) {
  return text ? <div role="alert" className={s.alert}>{text}</div> : null;
}

function Field({ label, hint, first, ...rest }: { label: string; hint?: string; first?: boolean } & React.InputHTMLAttributes<HTMLInputElement>) {
  const ref = useRef<HTMLInputElement>(null);
  const id = useId();
  useEffect(() => { if (first) ref.current?.focus(); }, [first]);
  return (
    <div className="okx-field">
      <label className="okx-label" htmlFor={id}>{label}</label>
      <input ref={ref} id={id} className="okx-input" required aria-describedby={hint ? `${id}-h` : undefined} {...rest} />
      {hint && <span id={`${id}-h`} className="okx-hint">{hint}</span>}
    </div>
  );
}

/** Runs a request, shows its error words, and asks for me again when it worked (unless run answers false). */
function useSubmit(run: () => Promise<unknown>, done?: () => void, to = "#/today") {
  const client = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if ((await run()) === false) return;
      if (done) done();
      else { window.location.hash = to; await client.invalidateQueries({ queryKey: ME_KEY }); }
    } catch (err) {
      setError(err instanceof TypeError ? "Can't reach the console's server. Check that it's running, then try again." : (err as Error).message);
    } finally { setBusy(false); }
  };
  return { error, busy, submit };
}

/** Single sign-on; `to` is the page asked for, to go back to after signing in. */
export function SignIn({ sso, to }: { sso: Me["sso"]; to: string }) {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    // The provider sends failures back as #/signin?error=...; show it once and tidy the address.
    const q = window.location.hash.split("?")[1];
    const e = q ? new URLSearchParams(q).get("error") : null;
    if (e) { setError(e); window.history.replaceState(null, "", "#/signin"); }
  }, []);
  const name = sso.label ?? sso.provider ?? "single sign-on";
  return (
    <Frame title="Sign in" intro="Use your company account.">
      <Alert text={error} />
      <button type="button" className="okx-btn okx-btn--primary okx-btn--lg" autoFocus
        onClick={() => window.location.assign(`/api/hub/signin/sso?next=${encodeURIComponent(to)}`)}>Sign in with {name}</button>
      <div className={s.quiet}>No company account? <a href="#/signin/break-glass">Sign in with a password</a></div>
    </Frame>
  );
}

const CODE = { inputMode: "numeric", autoComplete: "one-time-code", pattern: "[0-9]{6}", maxLength: 6 } as const;

/** The password form, for people invited with a link and the local administrator; without single sign-on it is the only way in. */
export function BreakGlass({ sso, to }: { sso: Me["sso"]; to: string }) {
  const [f, setF] = useState({ username: "", password: "", code: "" });
  const [enrol, setEnrol] = useState<Key | null>(null);
  const { error, busy, submit } = useSubmit(async () => {
    const r = await postJson<{ enrol?: Key }>("/api/hub/signin/break-glass", enrol ? { ...f, totp_key: enrol.totp_key } : f);
    if (!r?.enrol) return;
    setEnrol(r.enrol);
    setF({ ...f, code: "" });
    return false;
  }, undefined, to);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  if (enrol) {
    return (
      <Frame title="Add an authenticator" intro="Compliance mode is on: add this key to an authenticator app, then enter its code to sign in.">
        <KeyBlock k={enrol} />
        <form className={s.form} onSubmit={submit}>
          <Alert text={error} />
          <Field label="6-digit code from the app" first {...CODE} value={f.code} onChange={set("code")} />
          <button type="submit" className="okx-btn okx-btn--primary" disabled={busy}>Add and sign in</button>
        </form>
      </Frame>
    );
  }
  return (
    <Frame title={sso.configured ? "Sign in with a password" : "Sign in"} intro={sso.configured
      ? "For people invited with a link, and for the local administrator when single sign-on is down. The administrator's sign-in notifies every administrator."
      : "With the email your invite went to, or the administrator account made at setup."}>
      <form className={s.form} onSubmit={submit}>
        <Alert text={error} />
        <Field label="Email or username" first autoComplete="username" value={f.username} onChange={set("username")} />
        <Field label="Password" type="password" autoComplete="current-password" value={f.password} onChange={set("password")} />
        <Field label="6-digit code" required={false} hint="Empty if the account has no authenticator app." {...CODE} value={f.code} onChange={set("code")} />
        <button type="submit" className="okx-btn okx-btn--primary" disabled={busy}>Sign in</button>
      </form>
      {sso.configured && <div className={s.quiet}><a href="#/signin">Back to single sign-on</a></div>}
    </Frame>
  );
}

export function NoAccess({ me }: { me: Me }) {
  const client = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const who = me.user?.email ?? me.user?.name;
  return (
    <Frame title="No access yet" intro={`You are signed in as ${who}, but no role is granted to you. Ask an administrator to grant you access.`}>
      <Alert text={error} />
      <button type="button" className="okx-btn" autoFocus onClick={() => signOut(client).catch((e) => setError(e.message))}>Sign out</button>
    </Frame>
  );
}

export function Setup() {
  const [code, setCode] = useState("");
  const [key, setKey] = useState<Key | null>(null);
  const [f, setF] = useState({ username: "", password: "", again: "", totp_code: "" });
  const check = useSubmit(async () => setKey(await postJson("/api/hub/setup/check", { code })), () => {});
  // The authenticator is optional: its key goes along only when a code from the app was typed.
  const make = useSubmit(() => {
    if (f.password !== f.again) throw new Error("The two passwords are not the same.");
    const { again: _again, ...body } = f;
    return postJson("/api/hub/setup", f.totp_code ? { code, ...body, totp_key: key!.totp_key } : { code, username: f.username, password: f.password });
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  if (!key) {
    return (
      <Frame title="Set up OmniKrux" intro="Find the setup code in the container log, on the line that says OmniKrux is not set up. Run docker logs <container>, or kubectl logs <pod>. It looks like XXXX-XXXX-XXXX. This proves you own this server.">
        <form className={s.form} onSubmit={check.submit}>
          <Alert text={check.error} />
          <Field label="Setup code" first autoComplete="off" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} hint="Dashes and capital letters do not matter." />
          <button type="submit" className="okx-btn okx-btn--primary" disabled={check.busy}>Continue</button>
        </form>
      </Frame>
    );
  }
  return (
    <Frame title="Create the administrator account" intro="You sign in with this until single sign-on is set up in Settings, and whenever it is down. An authenticator app is optional: add this key to one and enter its code, or add one later in Settings. The key is new each time you reach this step, so delete any earlier OmniKrux entry from the app.">
      <KeyBlock k={key} />
      <form className={s.form} onSubmit={make.submit}>
        <Alert text={make.error} />
        <Field label="Username" first autoComplete="username" value={f.username} onChange={set("username")} maxLength={64}
          pattern="\s*[A-Za-z0-9][A-Za-z0-9._\-]*\s*" title="Letters, digits, dots, dashes or underscores. No @ or spaces."
          hint="A short name, not an email address: letters, digits, dots, dashes, underscores." />
        <Field label="Password" type="password" autoComplete="new-password" minLength={14} hint="At least 14 characters, and not your username." value={f.password} onChange={set("password")} />
        <Field label="Password again" type="password" autoComplete="new-password" minLength={14} value={f.again} onChange={set("again")} />
        <Field label="6-digit code from the app" required={false} hint="Optional. Compliance mode makes it required." {...CODE} value={f.totp_code} onChange={set("totp_code")} />
        <button type="submit" className="okx-btn okx-btn--primary" disabled={make.busy}>Create account</button>
      </form>
    </Frame>
  );
}

/** An invite link: the person sets a password and an authenticator, which also signs them in. */
export function InviteAccept({ me, token }: { me: Me; token: string }) {
  const client = useQueryClient();
  const [invite, setInvite] = useState<(Key & { email: string; name: string; reset: boolean }) | null>(null);
  const [gone, setGone] = useState<string | null>(null);
  const [f, setF] = useState({ password: "", again: "", code: "" });
  const signedIn = !!me.user;
  useEffect(() => {
    if (signedIn) return;
    let live = true;
    postJson<Key & { email: string; name: string; reset: boolean }>("/api/hub/signin/invite/check", { token })
      .then(r => { if (live) setInvite(r); }, (e: Error) => { if (live) setGone(e instanceof TypeError ? "Can't reach the console's server. Check that it's running, then reload this page." : e.message); });
    return () => { live = false; };
  }, [token, signedIn]);
  const join = useSubmit(async () => {
    if (f.password !== f.again) throw new Error("The two passwords are not the same.");
    await postJson("/api/hub/signin/invite", { token, password: f.password, totp_key: invite!.totp_key, code: f.code });
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  if (signedIn) {
    return (
      <Frame title="Sign out to accept this invite" intro={`You are signed in as ${me.user!.email ?? me.user!.name}. Sign out to accept this invite. The sign-in belongs to the whole browser: signing out here signs out every OmniKrux tab in it.`}>
        <Alert text={gone} />
        <button type="button" className="okx-btn okx-btn--primary" autoFocus onClick={() => signOut(client).catch((e: Error) => setGone(e.message))}>Sign out</button>
        <div className={s.quiet}><a href="#/">Stay signed in</a></div>
      </Frame>
    );
  }
  if (gone) {
    return (
      <Frame title="This invite link doesn't work" intro={gone}>
        <div className={s.quiet}><a href="#/signin/break-glass">Go to sign in</a></div>
      </Frame>
    );
  }
  if (!invite) return <Frame title="Opening your invite"><p role="status">Checking the link…</p></Frame>;
  return (
    <Frame title={invite.reset ? "Set your sign-in again" : `Welcome, ${invite.name}`}
      intro={`Set a password and an authenticator for ${invite.email}. Signing in takes both. This link works once. The sign-in belongs to the whole browser: every OmniKrux tab in it switches to this account.`}>
      <form className={s.form} onSubmit={join.submit}>
        <Alert text={join.error} />
        <Field label="Password" type="password" first autoComplete="new-password" minLength={14} hint="At least 14 characters, and not the part of your email before the @." value={f.password} onChange={set("password")} />
        <Field label="Password again" type="password" autoComplete="new-password" minLength={14} value={f.again} onChange={set("again")} />
        <p>Add this key to an authenticator app on your phone, then enter the code it shows.</p>
        <KeyBlock k={invite} />
        <Field label="6-digit code from the app" {...CODE} value={f.code} onChange={set("code")} />
        <button type="submit" className="okx-btn okx-btn--primary" disabled={join.busy}>{invite.reset ? "Save and sign in" : "Join and sign in"}</button>
      </form>
    </Frame>
  );
}

/** The one screen the gate shows when you are not in yet: it picks by setup, who you are and the address. */
export default function Entry({ me }: { me: Me }) {
  const [hash, setHash] = useState(window.location.hash);
  // Signing in lands on Today unless a page was asked for first.
  const asked = useRef("#/today");
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  // The last page asked for while signed out: the password form's own address must not replace it.
  if (hash && !hash.startsWith("#/signin") && !hash.startsWith("#/invite/")) asked.current = hash;
  if (me.setup === "needed") return <Setup />;
  if (hash.startsWith("#/invite/")) return <InviteAccept me={me} token={hash.slice("#/invite/".length)} />;
  if (me.user) return <NoAccess me={me} />;
  return me.sso.configured && !hash.startsWith("#/signin/break-glass")
    ? <SignIn sso={me.sso} to={asked.current} />
    : <BreakGlass sso={me.sso} to={asked.current} />;
}
