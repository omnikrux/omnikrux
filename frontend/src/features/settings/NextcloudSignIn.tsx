import { useEffect, useRef, useState } from "react";
import { nextcloudCancel, nextcloudStart, nextcloudStatus, words, type Account, type NextcloudStart } from "./api/hubAccounts";
import s from "./HubSettings.module.css";

/** Opens Nextcloud's own sign-in page in a new tab (a seam for tests: jsdom cannot open tabs). */
export const tab = { open: (url: string) => { window.open(url, "_blank", "noopener"); } };
export const POLL_MS = 3000;

/**
 * Sign in with Nextcloud: the user types the server address, grants access on the server's own page, and the hub receives an
 * app password made for OmniKrux. This page only waits and asks the hub how it went; it never sees the password.
 * `again` is a sign-in already started by the hub for an existing account.
 */
export function NextcloudSignIn({ again, onDone, onCancel }: { again?: NextcloudStart; onDone: (a: Account) => void; onCancel?: () => void }) {
  const [server, setServer] = useState("");
  const [started, setStarted] = useState<NextcloudStart | null>(again ?? null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const live = useRef(true);
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => { live.current = true; if (again) tab.open(again.login_url); return () => { live.current = false; }; }, [again]);

  // While waiting: ask the hub every few seconds. The hub asks Nextcloud no faster than every 2 seconds.
  useEffect(() => {
    if (!started) return;
    let timer: ReturnType<typeof setTimeout>;
    let stale = false; // this sign-in was cancelled or replaced while a request was out
    let blips = 0;
    const ask = async () => {
      try {
        const r = await nextcloudStatus(started.sign_in_id);
        if (!live.current || stale) return;
        blips = 0;
        if (r.status === "connected") return done.current(r.account);
        if (r.status === "waiting") { timer = setTimeout(() => void ask(), POLL_MS); return; }
        setError(r.message ?? "The sign-in did not finish. Start again.");
        setStarted(null);
      } catch (err) {
        if (!live.current || stale) return;
        if (++blips < 3) { timer = setTimeout(() => void ask(), POLL_MS); return; } // a short hub restart must not lose a grant
        setError(words(err)); setStarted(null);
      }
    };
    timer = setTimeout(() => void ask(), POLL_MS);
    return () => { stale = true; clearTimeout(timer); };
  }, [started]);

  async function start(e: React.FormEvent) {
    e.preventDefault();
    setError(null); setBusy(true);
    try {
      const r = await nextcloudStart(server.trim());
      setStarted(r);
      tab.open(r.login_url);
    } catch (err) { setError(`${words(err)} Check the address, and that it is a Nextcloud server this computer can reach.`); } finally { setBusy(false); }
  }
  async function cancel() {
    if (started) { try { await nextcloudCancel(started.sign_in_id); } catch { /* it expires by itself */ } }
    setStarted(null);
    if (again) onCancel?.();
  }

  if (started) return <div className={s.form}>
    <p className={s.status} role="status">Waiting for you to grant access in Nextcloud…</p>
    <p className={s.sm}>Nextcloud opened in a new tab. Sign in there and choose Grant access. OmniKrux shows up in Nextcloud as a connected device, and you can remove it there at any time.</p>
    <div className={s.foot}>
      <a className={s.btn} href={started.login_url} target="_blank" rel="noreferrer">Open the sign-in page again</a>
      <button type="button" className={s.btn} onClick={() => void cancel()}>Cancel</button>
    </div>
  </div>;
  return <form className={s.form} onSubmit={e => void start(e)}>
    <aside className={s.status} aria-label="Nextcloud guide">
      <p><b>Nextcloud signs in on its own page</b></p>
      <p className={s.sm}>Type your server address. Nextcloud asks you to grant access, and OmniKrux gets a password made only for it. You never see or type it.</p>
    </aside>
    {error && <p className={s.err} role="alert">{error}</p>}
    <label className={s.field}>Nextcloud server address<input type="url" required value={server} placeholder="https://cloud.example.com" onChange={e => { setServer(e.target.value); setError(null); }} spellCheck={false} /><small>Use https. http works only for this machine (localhost or host.docker.internal).</small></label>
    <div className={s.foot}>
      {onCancel && <button type="button" className={s.btn} onClick={onCancel}>Back</button>}
      <button type="submit" className={s.primary} disabled={busy || !server.trim()}>{busy ? "Starting…" : "Sign in with Nextcloud"}</button>
    </div>
  </form>;
}
