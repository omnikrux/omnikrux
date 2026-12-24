import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { GoneNotice, isGone } from "../../api/Changed";
import { failure } from "../../api/http";
import type { Plan } from "../../api/types";
import { useClusters } from "../../api/useClusters";
import s from "../Secops.module.css";
import { useInstallCheck, useInstallPlan, useSaveLink, useTestLink, type InstallBody, type Link, type LinkBody } from "./api";
import i from "./Siem.module.css";
import { HowToGet } from "../../features/settings/page/HowToGet";
import { WAZUH_BY_HAND, GUIDE as SEC_GUIDE } from "../howto";

const Field = ({ label, children }: { label: string; children: React.ReactNode }) => <label>{label}{children}</label>;

/** Link an existing Wazuh. Passwords are write-only: when a link exists, empty means keep the stored one. */
/** `gone`: someone else unlinked it while this was open, so the typed text stays but saving is off. */
export function LinkForm({ initial, gone: goneProp = false, onDone, onCancel }: { initial?: Link | null; gone?: boolean; onDone: () => void; onCancel?: () => void }) {
  const [v, setV] = useState({ manager_url: initial?.manager_url ?? "", manager_user: initial?.manager_user ?? "", manager_password: "", indexer_url: initial?.indexer_url ?? "", indexer_user: initial?.indexer_user ?? "", indexer_password: "", ca_pem: "", agent_address: initial?.agent_address ?? "" });
  const qc = useQueryClient();
  const [base] = useState(initial); // as opened: a refresh behind the form never changes what counts as changed
  const test = useTestLink(), save = useSaveLink(), set = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => { test.reset(); setV({ ...v, [k]: e.target.value }); };
  const body = (): LinkBody => ({ ...v, ca_pem: v.ca_pem || undefined, agent_address: v.agent_address || undefined, manager_password: v.manager_password || undefined, indexer_password: v.indexer_password || undefined });
  // A link that exists is saved with only the fields that were changed, so a save never puts back what another Admin set meanwhile.
  const changed = (): LinkBody => {
    if (!base) return body();
    const all = body(), out: LinkBody = {};
    for (const k of ["manager_url", "manager_user", "indexer_url", "indexer_user"] as const) if (all[k] !== undefined && all[k] !== (base[k] ?? "")) out[k] = all[k];
    if (v.agent_address !== (base.agent_address ?? "")) out.agent_address = v.agent_address; // empty clears it
    return { ...out, ca_pem: all.ca_pem, manager_password: all.manager_password, indexer_password: all.indexer_password };
  };
  const gone = goneProp || isGone(save.error);
  const filled = v.manager_url.trim() && v.manager_user.trim() && v.indexer_url.trim() && v.indexer_user.trim() && (initial || (v.manager_password && v.indexer_password));
  const r = test.data, passed = !!r?.ok || (!!initial && !!initial.manager_password_set && !v.manager_password && !v.indexer_password);
  const pw = (stored: boolean | undefined) => (stored ? "Set. Leave empty to keep it." : "");
  return (
    <form className={`${s.card} ${s.connect}`} onSubmit={e => { e.preventDefault(); if (!gone) save.mutate(changed(), { onSuccess: onDone }); }}>
      <HowToGet id="wazuh-by-hand" steps={WAZUH_BY_HAND} docs={SEC_GUIDE} />
      <Field label="Server API address (port 55000)"><input className="okx-input" value={v.manager_url} placeholder="https://wazuh.example.com:55000" onChange={set("manager_url")} /></Field>
      <Field label="API user"><input className="okx-input" value={v.manager_user} autoComplete="off" onChange={set("manager_user")} /></Field>
      <Field label="API password"><input className="okx-input" type="password" autoComplete="off" value={v.manager_password} placeholder={pw(initial?.manager_password_set)} onChange={set("manager_password")} /></Field>
      <Field label="Indexer address (port 9200)"><input className="okx-input" value={v.indexer_url} placeholder="https://wazuh.example.com:9200" onChange={set("indexer_url")} /></Field>
      <Field label="Indexer user"><input className="okx-input" value={v.indexer_user} autoComplete="off" onChange={set("indexer_user")} /></Field>
      <Field label="Indexer password"><input className="okx-input" type="password" autoComplete="off" value={v.indexer_password} placeholder={pw(initial?.indexer_password_set)} onChange={set("indexer_password")} /></Field>
      <Field label="Address agents use to reach the manager (optional)"><input className="okx-input" value={v.agent_address} onChange={set("agent_address")} /></Field>
      <Field label="Certificate authority, PEM (optional)"><textarea className="okx-field" rows={3} value={v.ca_pem} placeholder={initial?.ca_pem_set ? "Set. Leave empty to keep it." : ""} onChange={set("ca_pem")} /></Field>
      <p className={s.tiny}>Passwords are stored encrypted and never shown again. Certificates are always checked.</p>
      <div className={i.acts}>
        <button type="button" className="okx-btn" disabled={!filled || test.isPending} onClick={() => test.mutate(body())}>{test.isPending ? "Testing" : "Test"}</button>
        <button type="submit" className="okx-btn okx-btn--primary" disabled={!filled || !passed || save.isPending || gone}>{initial ? "Save link" : "Link Wazuh"}</button>
        {onCancel && <button type="button" className="okx-btn" onClick={onCancel}>Cancel</button>}
      </div>
      {r && <ul className={i.lines} aria-live="polite">
        <li>{r.manager.ok ? `API login and agents read: passed${r.manager.version ? ` (Wazuh ${r.manager.version})` : ""}` : `API login and agents read: failed. ${r.manager.error ?? ""}`}</li>
        <li>{r.indexer.ok ? "Alerts read: passed" : `Alerts read: failed. ${r.indexer.error ?? ""}`}</li></ul>}
      {!passed && filled && !r && <p className={s.tiny}>Link turns on after the checks pass.</p>}
      <GoneNotice on={gone} onClose={() => { void qc.invalidateQueries({ queryKey: ["secops"] }); (onCancel ?? onDone)(); }} />
      {(test.error || save.error) && !gone && <p className={s.err} role="alert">{failure(test.error ?? save.error)}</p>}
    </form>
  );
}

/** Install Wazuh in a cluster: check what it needs, then show the plan the server worked out. */
export function InstallFlow({ onCancel, onPlan }: { onCancel: () => void; onPlan: (plan: Plan) => void }) {
  const clusters = useClusters(false).data ?? [], [cid, setCid] = useState(""), [ns, setNs] = useState("wazuh"), [svc, setSvc] = useState<InstallBody["service_type"]>("ClusterIP"), [nodes, setNodes] = useState(true), [group, setGroup] = useState("default");
  const check = useInstallCheck(), mk = useInstallPlan(), r = check.data;
  const pick = (id: string) => { setCid(id); check.mutate(id); };
  return (
    <div className={`${s.card} ${s.connect}`}>
      <Field label="Cluster"><select className="okx-select" value={cid} onChange={e => pick(e.target.value)}><option value="">Choose a cluster</option>{clusters.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
      {check.isPending && <p className={s.tiny}>Checking the cluster</p>}
      {check.error && <p className={s.err} role="alert">{failure(check.error)}</p>}
      {r && <>
        <p className={s.lbl}>What it needs</p>
        <ul className={i.lines}>{r.needs.map(n => <li key={n.name}>{n.name}: needs {n.need}, has {n.have}. <b>{n.ok ? "Met" : "Not met"}</b></li>)}</ul>
        {r.existing && <p className={i.note}>Wazuh is already in namespace {r.existing.namespace}{r.existing.version ? ` (${r.existing.version})` : ""}.</p>}
        {!r.ok && <p className={i.note}>This cluster does not meet every need yet.</p>}
        <Field label="Namespace"><input className="okx-input" value={ns} onChange={e => setNs(e.target.value)} /></Field>
        <Field label="How agents and you reach it"><select className="okx-select" value={svc} onChange={e => setSvc(e.target.value as InstallBody["service_type"])}><option value="ClusterIP">ClusterIP, inside the cluster only</option><option value="NodePort">NodePort</option><option value="LoadBalancer">LoadBalancer, may bill in your cloud</option></select></Field>
        <Field label="Agent group"><input className="okx-input" value={group} onChange={e => setGroup(e.target.value)} /></Field>
        <label className={s.chk}><input type="checkbox" checked={nodes} onChange={e => setNodes(e.target.checked)} />Also add an agent to every node</label>
      </>}
      {mk.error && <p className={s.err} role="alert">{failure(mk.error)}</p>}
      <div className={i.acts}>
        <button className="okx-btn okx-btn--primary" disabled={!r?.ok || !ns.trim() || mk.isPending} onClick={() => mk.mutateAsync({ cluster_id: cid, namespace: ns.trim(), service_type: svc, agents_on_nodes: nodes, agent_group: group.trim() || "default" }).then(onPlan, () => undefined) /* the status flips to installing and unmounts this form, so a mutate callback would never run */}>Show the plan</button>
        <button className="okx-btn" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
