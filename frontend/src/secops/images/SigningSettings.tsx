import { useEffect, useRef, useState } from "react";
import { ChangedNotice, isChanged } from "../../api/Changed";
import { ReviewSheet } from "../../features/shell/ReviewSheet";
import { Head } from "../parts";
import s from "../Secops.module.css";
import i from "./Images.module.css";
import type { SigningView } from "./model";

type Save = Pick<SigningView, "identities" | "keys"> & { version?: string };
/** `changed` is the raw save error: a "changed by someone else" refusal shows its notice, and `onLoad` shows the saved list. */
type Props = { value: SigningView; canEdit: boolean; busy: boolean; error: string | null; changed?: unknown; onLoad?: () => void; onSave: (next: Save, done?: () => void) => void };

/** Who counts as "ours" when an image is signed. The defaults come from the connected orgs and cannot be removed. */
export function SigningSettings({ value, canEdit, busy, error, changed, onLoad, onSave }: Props) {
  const [issuer, setIssuer] = useState("");
  const [identity, setIdentity] = useState("");
  const [name, setName] = useState("");
  const [pem, setPem] = useState("");
  const [bad, setBad] = useState<string | null>(null);
  const save = (n: Partial<Pick<SigningView, "identities" | "keys">>, done?: () => void) => // The list as it was read goes back with its stamp: if someone changed it meanwhile the save is refused, not merged.
    onSave({ identities: value.identities, keys: value.keys, ...(value.version !== undefined ? { version: value.version } : {}), ...n }, done);
  const addIdentity = () => {
    try { new RegExp(identity); } catch { setBad("That identity is not a valid pattern."); return; }
    setBad(null); save({ identities: [...value.identities, { name: identity.trim().slice(0, 100), issuer: issuer.trim(), identity: identity.trim() }] }, () => { setIssuer(""); setIdentity(""); });
  };
  const addKey = () => {
    if (!/-----BEGIN PUBLIC KEY-----[\s\S]+-----END PUBLIC KEY-----/.test(pem)) { setBad("Paste a public key, from BEGIN PUBLIC KEY to END PUBLIC KEY."); return; }
    setBad(null); save({ keys: [...value.keys, { name: name.trim(), pem: pem.trim() }] }, () => { setName(""); setPem(""); });
  };
  const [gone, setGone] = useState<{ title: string; button: string; what: string; kind: "identities" | "keys"; id: string; tried?: boolean } | null>(null);
  // Read the list at confirm time: it may have changed while the sheet was open.
  const remove = () => {
    if (!gone) return;
    setGone({ ...gone, tried: true });
    save(gone.kind === "keys" ? { keys: value.keys.filter(k => k.name !== gone.id) } : { identities: value.identities.filter(d => d.identity + d.issuer !== gone.id) }, () => setGone(null));
  };
  const notice = useRef<HTMLDivElement>(null);
  // The sheet gives focus back to its Remove button when it closes: the notice is where the person must look.
  useEffect(() => { if (isChanged(changed)) { setGone(null); setTimeout(() => notice.current?.querySelector<HTMLElement>("[role=alert]")?.focus(), 0); } }, [changed]);
  // After loading the saved list the notice is gone: focus goes back into the forms.
  const load = () => { onLoad?.(); setTimeout(() => { const f = notice.current?.parentElement?.querySelector<HTMLElement>("form input"); if (!document.activeElement || document.activeElement === document.body) f?.focus(); }, 400); };
  const off = !canEdit || busy;
  return (
    <>
      <Head title="Settings">Which signatures make an image count as yours. Only admins change this.</Head>
      <h3 className={s.h3} style={{ marginTop: 0 }}>Signing identities</h3>
      <p className={s.tiny}>An image is "ours" when a pipeline in a connected org signed it keylessly (Sigstore public log). These are added for you:</p>
      <div className={i.stack}>
        {value.defaults.length === 0 && <p className={s.tiny}>Connect a GitHub or GitLab org to get default identities.</p>}
        {value.defaults.map(d => <div className={i.row} key={d.identity}><span><b className={i.mono}>{d.identity}</b><span className={i.sub}>{d.issuer}, default</span></span></div>)}
        {value.identities.map(d => (
          <div className={i.row} key={d.identity + d.issuer}><span><b className={i.mono}>{d.identity}</b><span className={i.sub}>{d.issuer}</span></span>
            {canEdit && <button className="okx-btn okx-btn--sm" disabled={off} aria-label={`Remove identity ${d.identity}`} onClick={() => setGone({ title: `Remove identity ${d.identity}?`, button: "Remove identity", what: "Images signed by this identity no longer count as yours through it.", kind: "identities", id: d.identity + d.issuer })}>Remove</button>}</div>
        ))}
      </div>
      {canEdit && (
        <form className={s.excl} style={{ flexWrap: "wrap" }} onSubmit={e => { e.preventDefault(); if (issuer.trim() && identity.trim()) addIdentity(); }}>
          <input className="okx-input" aria-label="Issuer" placeholder="https://token.actions.githubusercontent.com" value={issuer} onChange={e => setIssuer(e.target.value)} />
          <input className="okx-input" aria-label="Identity pattern" placeholder="^https://github.com/acme/" value={identity} onChange={e => setIdentity(e.target.value)} />
          <button type="submit" className="okx-btn okx-btn--sm" disabled={off || !issuer.trim() || !identity.trim()}>Add identity</button>
        </form>
      )}
      <h3 className={s.h3}>Public keys</h3>
      <p className={s.tiny}>An image signed with one of these cosign keys also counts as yours.</p>
      <div className={i.stack}>
        {value.keys.length === 0 && <p className={s.tiny}>No key added.</p>}
        {value.keys.map(k => (
          <div className={i.row} key={k.name}><span><b>{k.name}</b></span>
            {canEdit && <button className="okx-btn okx-btn--sm" disabled={off} aria-label={`Remove key ${k.name}`} onClick={() => setGone({ title: `Remove key ${k.name}?`, button: "Remove key", what: "Images signed with this key no longer count as yours through it.", kind: "keys", id: k.name })}>Remove</button>}</div>
        ))}
      </div>
      {canEdit && (
        <form className={`${s.card} ${s.connect}`} onSubmit={e => { e.preventDefault(); if (name.trim() && pem.trim()) addKey(); }}>
          <label className={s.lbl}>Key name<input className="okx-input" value={name} onChange={e => setName(e.target.value)} placeholder="release-key" /></label>
          <label className={s.lbl}>Public key<textarea className={`okx-field ${i.pem}`} rows={5} value={pem} onChange={e => setPem(e.target.value)} placeholder={"-----BEGIN PUBLIC KEY-----"} /></label>
          <div><button type="submit" className="okx-btn okx-btn--sm" disabled={off || !name.trim() || !pem.trim()}>Add key</button></div>
        </form>
      )}
      <div ref={notice}><ChangedNotice error={changed} busy={busy} onLoad={load} /></div>
      {(bad || error) && <p className={s.err} role="alert">{bad ?? error}</p>}
      {gone && <ReviewSheet title={gone.title} busy={busy} confirmLabel={gone.button} danger error={gone.tried && error} onConfirm={remove} onCancel={() => setGone(null)}
        facts={[["What changes", gone.what], ["Can it be undone", "Yes. Add it again."]]} />}
      {!canEdit && <p className={s.tiny}>Only admins can add or remove identities and keys.</p>}
    </>
  );
}
