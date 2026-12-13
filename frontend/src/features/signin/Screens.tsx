import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { renderSVG } from "uqr";
import { postJson } from "../../api/http";
import { ME_KEY, type Me } from "../../api/session";
import { signOut } from "../../api/signOut";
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
function useSubmit(run: () => Promise<unknown>, done?: () => void) {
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
      else { window.location.hash = "#/"; await client.invalidateQueries({ queryKey: ME_KEY }); }
    } catch (err) {
      setError(err instanceof TypeError ? "Can't reach the console's server. Check that it's running, then try again." : (err as Error).message);
    } finally { setBusy(false); }
  };
  return { error, busy, submit };
}

export function SignIn({ sso }: { sso: Me["sso"] }) {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    // The provider sends failures back as #/signin?error=...; show it once and tidy the address.
    const q = window.location.hash.split("?")[1];
    const e = q ? new URLSearchParams(q).get("error") : null;
    if (e) { setError(e); window.history.replaceState(null, "", "#/signin"); }
  }, []);
  const name = sso.label ?? sso.provider ?? "single sign-on";
  const h = window.location.hash;
  const next = encodeURIComponent(!h || h.startsWith("#/signin") ? "#/" : h);
  return (
    <Frame title="Sign in" intro={sso.configured ? "Use your company account." : undefined}>
      <Alert text={error} />
      {sso.configured ? (
        <button type="button" className="okx-btn okx-btn--primary okx-btn--lg" autoFocus
          onClick={() => window.location.assign(`/api/hub/signin/sso?next=${next}`)}>Sign in with {name}</button>
      ) : (
        <p>Single sign-on is not set up yet. Sign in with the break-glass administrator instead.</p>
      )}
      <div className={s.quiet}>{sso.configured ? "Local administrator? " : ""}<a href="#/signin/break-glass">Break-glass sign-in</a></div>
    </Frame>
  );
}

type Key = { totp_key: string; otpauth: string };
const CODE = { inputMode: "numeric", autoComplete: "one-time-code", pattern: "[0-9]{6}", maxLength: 6 } as const;

export function BreakGlass({ sso }: { sso: Me["sso"] }) {
  const [f, setF] = useState({ username: "", password: "", code: "" });
  const [enrol, setEnrol] = useState<Key | null>(null);
  const { error, busy, submit } = useSubmit(async () => {
    const r = await postJson<{ enrol?: Key }>("/api/hub/signin/break-glass", enrol ? { ...f, totp_key: enrol.totp_key } : f);
    if (!r?.enrol) return;
    setEnrol(r.enrol);
    setF({ ...f, code: "" });
    return false;
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  if (enrol) {
    return (
      <Frame title="Add an authenticator" intro="Compliance mode is on, so this account needs an authenticator app before it signs in. Add the key below to the app, then enter the code it shows.">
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
    <Frame title="Break-glass sign-in" intro="For first setup and when single sign-on is down. A break-glass sign-in notifies every administrator and is audited.">
      <form className={s.form} onSubmit={submit}>
        <Alert text={error} />
        <Field label="Username" first autoComplete="username" value={f.username} onChange={set("username")} />
        <Field label="Password" type="password" autoComplete="current-password" value={f.password} onChange={set("password")} />
        <Field label="6-digit code" required={false} hint="Leave it empty if this account has no authenticator app." {...CODE} value={f.code} onChange={set("code")} />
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

const group4 = (k: string) => k.replace(/\s+/g, "").replace(/(.{4})(?=.)/g, "$1 ");

/** An authenticator key as text, as a QR code and as a link, for the app to add. */
export function KeyBlock({ k }: { k: Key }) {
  const [copied, setCopied] = useState(false);
  return (
    <>
      <div className={s.key} aria-label="Authenticator key">{group4(k.totp_key)}</div>
      {/* The input is our own otpauth address, so the SVG string is safe to place as is. */}
      <div className={s.qr} role="img" aria-label="QR code for the authenticator app" dangerouslySetInnerHTML={{ __html: renderSVG(k.otpauth) }} />
      <div className={s.row}>
        <button type="button" className="okx-btn okx-btn--sm" onClick={() => navigator.clipboard?.writeText(k.totp_key).then(() => setCopied(true))}>{copied ? "Copied" : "Copy key"}</button>
        <a href={k.otpauth}>Open in an authenticator app</a>
      </div>
    </>
  );
}

export function Setup() {
  const [code, setCode] = useState("");
  const [key, setKey] = useState<Key | null>(null);
  const [f, setF] = useState({ username: "", password: "", totp_code: "" });
  const check = useSubmit(async () => setKey(await postJson("/api/hub/setup/check", { code })), () => {});
  // The authenticator is optional: its key goes along only when a code from the app was typed.
  const make = useSubmit(() => postJson("/api/hub/setup", f.totp_code ? { code, ...f, totp_key: key!.totp_key } : { code, username: f.username, password: f.password }));
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  if (!key) {
    return (
      <Frame title="Set up OmniKrux" intro="Find the setup code in the container log, on the line that says OmniKrux is not set up. Run docker logs <container>, or kubectl logs <pod>. It looks like XXXX-XXXX-XXXX.">
        <form className={s.form} onSubmit={check.submit}>
          <Alert text={check.error} />
          <Field label="Setup code" first autoComplete="off" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} hint="Dashes and capital letters do not matter." />
          <button type="submit" className="okx-btn okx-btn--primary" disabled={check.busy}>Continue</button>
        </form>
      </Frame>
    );
  }
  return (
    <Frame title="Create the break-glass administrator" intro="This local account is for first setup and for outages of single sign-on. An authenticator app is optional: add the key below to one and enter its code, or leave the code empty and add one later in Settings.">
      <KeyBlock k={key} />
      <form className={s.form} onSubmit={make.submit}>
        <Alert text={make.error} />
        <Field label="Username" first autoComplete="username" value={f.username} onChange={set("username")} />
        <Field label="Password" type="password" autoComplete="new-password" minLength={14} hint="At least 14 characters, and not your username." value={f.password} onChange={set("password")} />
        <Field label="6-digit code from the app" required={false} hint="Optional. Compliance mode makes it required." {...CODE} value={f.totp_code} onChange={set("totp_code")} />
        <button type="submit" className="okx-btn okx-btn--primary" disabled={make.busy}>Create account</button>
      </form>
    </Frame>
  );
}

/** The one screen the gate shows when you are not in yet: it picks by setup, who you are and the address. */
export default function Entry({ me }: { me: Me }) {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  if (me.setup === "needed") return <Setup />;
  if (me.user) return <NoAccess me={me} />;
  return hash.startsWith("#/signin/break-glass") ? <BreakGlass sso={me.sso} /> : <SignIn sso={me.sso} />;
}
