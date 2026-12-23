import { useState } from "react";
import { GoneNotice } from "../../api/Changed";
import s from "../Secops.module.css";
import { HowToGet } from "../../features/settings/page/HowToGet";
import { REGISTRY as REGISTRY_STEPS, GUIDE as SEC_GUIDE } from "../howto";

export type RegistryKind = "ghcr" | "dockerhub" | "harbor" | "acr";
export type RegistryBody = { kind: RegistryKind; name: string; base_url?: string; username?: string; token: string; mode: "all" | "chosen" };
export type RegistryEdit = Partial<Omit<RegistryBody, "kind" | "mode">>;
export const REGISTRY: Record<RegistryKind, string> = { ghcr: "GHCR", dockerhub: "Docker Hub", harbor: "Harbor", acr: "Azure Container Registry" };
const HINT: Record<RegistryKind, string> = {
  ghcr: "A GitHub token with read:packages.",
  dockerhub: "A Docker Hub access token with read-only rights. The name is the Docker Hub user or organization.",
  harbor: "A Harbor robot account with pull and list rights.",
  acr: "A token with the AcrPull right on the registry.",
};
const NEED_URL: RegistryKind[] = ["harbor", "acr"];
const NEED_USER: RegistryKind[] = ["dockerhub", "harbor", "acr"];

/** The token is sent once and never shown again. ECR is not here: it comes later through the Cloud app. */
type Props = { busy: boolean; error: string | null; gone?: boolean; reread?: () => void; onCancel: () => void }
  & ({ initial?: undefined; onSave: (b: RegistryBody) => void } | { initial: { kind: RegistryKind; name: string; base_url: string | null; username: string | null }; onSave: (b: RegistryEdit) => void });

export function RegistryForm({ busy, error, gone = false, reread, onCancel, ...p }: Props) {
  const [was] = useState(p.initial); // as opened: a refresh behind the form never changes what counts as changed
  const [kind, setKind] = useState<RegistryKind>(was?.kind ?? "ghcr");
  const [name, setName] = useState(was?.name ?? "");
  const [url, setUrl] = useState(was?.base_url ?? "");
  const [user, setUser] = useState(was?.username ?? "");
  const [token, setToken] = useState("");
  const needUrl = NEED_URL.includes(kind), needUser = NEED_USER.includes(kind);
  const ok = name.trim() && (was || token.trim()) && (!needUrl || url.trim()) && (!needUser || user.trim());
  return (
    <form className={`${s.card} ${s.connect}`} onSubmit={e => {
      e.preventDefault();
      if (!ok || gone) return;
      const body = { name: name.trim(), base_url: needUrl ? url.trim() : undefined, username: needUser ? user.trim() : undefined };
      // An empty token on an edit keeps the stored one: it is not sent.
      // An edit sends only what was changed, so a save never puts back what another Admin set meanwhile.
      if (p.initial) p.onSave({
        ...(body.name !== was?.name ? { name: body.name } : {}),
        ...(body.base_url !== undefined && body.base_url !== (was?.base_url ?? "") ? { base_url: body.base_url } : {}),
        ...(body.username !== undefined && body.username !== (was?.username ?? "") ? { username: body.username } : {}),
        token: token.trim() || undefined,
      });
      else p.onSave({ ...body, kind, token: token.trim(), mode: "all" });
    }}>
      <b>{was ? `Edit ${was.name}` : "Connect a registry"}</b>
      {!was && <HowToGet key={kind} id={`registry-${kind}`} steps={REGISTRY_STEPS[kind]} docs={SEC_GUIDE} />}
      <label className={s.lbl}>Registry
        <select className="okx-select" disabled={!!was} value={kind} onChange={e => setKind(e.target.value as RegistryKind)}>
          {(Object.keys(REGISTRY) as RegistryKind[]).map(k => <option key={k} value={k}>{REGISTRY[k]}</option>)}
        </select>
      </label>
      <label className={s.lbl}>Name<input className="okx-input" value={name} onChange={e => setName(e.target.value)} placeholder="acme" /></label>
      {needUrl && <label className={s.lbl}>Registry address<input className="okx-input" value={url} onChange={e => setUrl(e.target.value)} placeholder={kind === "acr" ? "https://acme.azurecr.io" : "https://harbor.example.com"} /></label>}
      {needUser && <label className={s.lbl}>User name<input className="okx-input" autoComplete="off" value={user} onChange={e => setUser(e.target.value)} /></label>}
      <label className={s.lbl}>{was ? "New access token" : "Access token"}<input className="okx-input" type="password" autoComplete="new-password" placeholder={was ? "Leave empty to keep the current one" : ""} value={token} onChange={e => setToken(e.target.value)} /></label>
      <p className={s.tiny}>{HINT[kind]} The token is stored encrypted and never shown again. It is only used to read images.</p>
      <GoneNotice on={gone} onClose={() => { reread?.(); onCancel(); }} />
      {error && !gone && <p className={s.err} role="alert">{error}</p>}
      <div className={s.chips}>
        <button type="submit" className="okx-btn okx-btn--primary" disabled={!ok || busy || gone}>{was ? (busy ? "Saving..." : "Save") : busy ? "Connecting..." : "Connect"}</button>
        <button type="button" className="okx-btn" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
