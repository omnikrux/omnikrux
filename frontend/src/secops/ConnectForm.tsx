import { useState } from "react";
import { PLATFORM, type Kind } from "./api";
import s from "./Secops.module.css";
import { HowToGet } from "../features/settings/page/HowToGet";
import { PLATFORM as PLATFORM_STEPS, GUIDE as SEC_GUIDE } from "./howto";

type Body = { kind: Kind; name: string; base_url?: string; token: string; mode: "all" | "chosen" };
const HINT: Record<Kind, string> = {
  github: "A token that can read repo contents. Add write access to contents and pull requests to open fix PRs.",
  gitlab: "A token with read_repository. Add api to open fix merge requests.",
  azure: "A personal access token. Use https://dev.azure.com/your-organization as the address.",
};

/** The token is sent once and never shown again. */
export function ConnectForm({ busy, error, onSave, onCancel }: { busy: boolean; error: string | null; onSave: (b: Body) => void; onCancel: () => void }) {
  const [kind, setKind] = useState<Kind>("github");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const needUrl = kind === "azure";
  const ok = name.trim() && token.trim() && (!needUrl || url.trim());
  return (
    <form className={`${s.card} ${s.connect}`} onSubmit={e => { e.preventDefault(); if (ok) onSave({ kind, name: name.trim(), base_url: url.trim() || undefined, token: token.trim(), mode: "all" }); }}>
      <b>Connect a platform</b>
      <HowToGet key={kind} id={`platform-${kind}`} steps={PLATFORM_STEPS[kind]} docs={SEC_GUIDE} />
      <label className={s.lbl}>Platform
        <select className="okx-select" autoFocus value={kind} onChange={e => setKind(e.target.value as Kind)}>
          {(Object.keys(PLATFORM) as Kind[]).map(k => <option key={k} value={k}>{PLATFORM[k]}</option>)}
        </select>
      </label>
      <label className={s.lbl}>Name<input className="okx-input" value={name} onChange={e => setName(e.target.value)} placeholder="acme" /></label>
      <label className={s.lbl}>{needUrl ? "Organization address" : "Address, only for a self-hosted server"}
        <input className="okx-input" value={url} onChange={e => setUrl(e.target.value)} placeholder={needUrl ? "https://dev.azure.com/acme" : "https://git.example.com"} /></label>
      <label className={s.lbl}>Access token
        <input className="okx-input" type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} /></label>
      <p className={s.tiny}>{HINT[kind]} The token is stored encrypted and never shown again.</p>
      {error && <p className={s.err} role="alert">{error}</p>}
      <div className={s.chips}>
        <button type="submit" className="okx-btn okx-btn--primary" disabled={!ok || busy}>{busy ? "Connecting..." : "Connect"}</button>
        <button type="button" className="okx-btn" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
