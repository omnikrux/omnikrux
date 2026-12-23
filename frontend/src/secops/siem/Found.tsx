import { useState } from "react";
import { failure } from "../../api/http";
import s from "../Secops.module.css";
import { useFound, useLinkFound, type Found, type FoundResult } from "./api";
import i from "./Siem.module.css";

const where = (f: Found) => `Wazuh is running in ${f.cluster}, namespace ${f.namespace}`;

/** The top of the SIEM page when no Wazuh is linked: what the cluster already runs, and one press to link it. */
export function FoundWazuh({ admin }: { admin: boolean }) {
  const found = useFound(true), link = useLinkFound();
  const [open, setOpen] = useState<Found | null>(null), [out, setOut] = useState<FoundResult | null>(null);
  const [v, setV] = useState({ manager_password: "", indexer_password: "", ca_pem: "", reason: "" });
  const items = found.data?.items ?? [], blocked = found.data?.not_checked ?? [];
  const missing = out?.missing ?? [], ask = (word: string) => (missing.length ? missing.some(m => m.includes(word)) : word !== "certificate");
  const need = (word: string, typed: string) => !ask(word) || !!typed.trim();
  // A sign-in that failed with nothing missing: any new password to try is enough.
  const ready = missing.length ? need("manager", v.manager_password) && need("indexer", v.indexer_password) && need("certificate", v.ca_pem) : !!(v.manager_password.trim() || v.indexer_password.trim());
  const send = (f: Found, extra: Partial<typeof v> = {}) => {
    const body = Object.fromEntries(Object.entries({ ...v, ...extra }).filter(([, x]) => x.trim()));
    link.mutateAsync({ cluster_id: f.cluster_id, namespace: f.namespace, ...body }).then(r => { setOut(r); setOpen(r.linked ? null : f); }, () => setOpen(f));
  };
  const set = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setV({ ...v, [k]: e.target.value });
  const needsReason = !!link.error && /reason/i.test(failure(link.error));
  return (
    <section className={`${s.card} ${s.connect}`} aria-label="Wazuh found in your clusters">
      <p className={s.tiny} style={{ margin: 0 }}>A SIEM collects security events from your machines. OmniKrux works with Wazuh, which is free.</p>
      {found.isPending && <p className={s.tiny} aria-busy="true">Looking for Wazuh in your clusters</p>}
      {found.error && <p className={s.err} role="alert">{failure(found.error)}</p>}
      {!found.isPending && !found.error && !items.length && <p className={s.tiny}>No Wazuh was found in the clusters you can read.</p>}
      {items.map(f => <div key={`${f.cluster_id}/${f.namespace}`} className={i.acts} style={{ alignItems: "center" }}>
        <b>{where(f)}</b>
        {!(open && open.cluster_id === f.cluster_id && open.namespace === f.namespace) && <button className="okx-btn okx-btn--primary" disabled={!admin || link.isPending} title={admin ? undefined : "Only an Admin links a SIEM"} onClick={() => { setOut(null); send(f); }}>{link.isPending ? "Linking" : "Link it"}</button>}
      </div>)}
      {open && <form onSubmit={e => { e.preventDefault(); if (ready) send(open); }} className={s.connect}>
        {out?.problem && <p className={i.note} role="alert">{out.problem}</p>}
        {out?.known && <p className={s.tiny}>Found: {out.known.cluster ?? open.cluster}, namespace {out.known.namespace}{out.known.manager_user ? `, API user ${out.known.manager_user}` : ""}{out.known.indexer_user ? `, indexer user ${out.known.indexer_user}` : ""}. Only what is missing is asked for.</p>}
        {ask("manager") && <label>API password<input className="okx-input" type="password" autoComplete="off" value={v.manager_password} onChange={set("manager_password")} /></label>}
        {ask("indexer") && <label>Indexer password<input className="okx-input" type="password" autoComplete="off" value={v.indexer_password} onChange={set("indexer_password")} /></label>}
        {ask("certificate") && <label>Certificate authority, PEM<textarea className="okx-field" rows={3} value={v.ca_pem} onChange={set("ca_pem")} /></label>}
        {needsReason && <label>Reason (Compliance mode asks for one)<input className="okx-input" value={v.reason} onChange={set("reason")} /></label>}
        <div className={i.acts}>
          <button type="submit" className="okx-btn okx-btn--primary" disabled={!ready || link.isPending}>{link.isPending ? "Linking" : "Link it"}</button>
          <button type="button" className="okx-btn" onClick={() => { setOpen(null); setOut(null); }}>Cancel</button>
        </div>
      </form>}
      {needsReason && !open && <label>Reason (Compliance mode asks for one)<input className="okx-input" value={v.reason} onChange={set("reason")} /></label>}
      {link.error && <p className={s.err} role="alert">{failure(link.error)}</p>}
      {blocked.map(b => <p key={b.cluster_id} className={s.tiny}>Could not look at {b.cluster}. {b.reason}</p>)}
      <div className={i.acts}><button className="okx-btn okx-btn--sm" disabled={found.isFetching} onClick={() => void found.refetch()}>{found.isFetching ? "Looking" : "Look again"}</button></div>
    </section>
  );
}
