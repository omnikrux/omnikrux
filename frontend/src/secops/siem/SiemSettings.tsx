import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Swap } from "../../design/Swap";
import { GoneNotice, isGone } from "../../api/Changed";
import { failure } from "../../api/http";
import { ReviewSheet } from "../../features/shell/ReviewSheet";
import { Empty } from "../parts";
import s from "../Secops.module.css";
import { Dialog } from "./Dialog";
import { LinkForm } from "./SetUp";
import { ago, KINDS, useAddDest, useChangeDest, useDestinations, useLink, useRemoveDest, useStatus, useTestDest, useUnlink, useTestLink, type Destination, type DestinationBody, type DestinationChange, type Kind } from "./api";
import i from "./Siem.module.css";
import { HowToGet } from "../../features/settings/page/HowToGet";
import { DESTINATION, GUIDE as SEC_GUIDE } from "../howto";

// Fields per kind: [key, label, secret?, optional?]. Secrets are write-only: the server only says whether one is set.
const FIELDS: Record<Kind, [string, string, boolean?, boolean?][]> = {
  wazuh: [],
  splunk: [["url", "HEC address"], ["index", "Index", false, true], ["sourcetype", "Source type"], ["token", "Token", true], ["ca_pem", "Certificate authority, PEM", false, true]],
  elastic: [["url", "Address"], ["data_stream", "Data stream"], ["api_key", "API key", true], ["ca_pem", "Certificate authority, PEM", false, true]],
  sentinel: [["tenant_id", "Tenant ID"], ["client_id", "Client ID"], ["dce_url", "Data collection endpoint"], ["dcr_immutable_id", "Rule immutable ID"], ["stream", "Stream name"], ["client_secret", "Client secret", true]],
  syslog: [["host", "Host"], ["port", "Port"], ["ca_pem", "Certificate authority, PEM", false, true], ["client_cert", "Client certificate, PEM", true, true], ["client_key", "Client key, PEM", true, true]],
};

/** `gone`: the destination was deleted by someone else while this was open; the typed text stays, saving is off. */
function DestForm({ d, wazuh, gone: goneProp, onClose }: { d: Destination | null; wazuh: boolean; gone: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const add = useAddDest(), change = useChangeDest(), remove = useRemoveDest();
  const [kind, setKind] = useState<Kind>(d?.kind ?? (wazuh ? "wazuh" : "splunk")), [name, setName] = useState(d?.name ?? "");
  const [send, setSend] = useState(d?.send ?? { findings: true, audit: false }), [vals, setVals] = useState<Record<string, string>>({}), [replace, setReplace] = useState(false), [sure, setSure] = useState(false);
  const fields = FIELDS[kind], err = add.error ?? change.error ?? remove.error;
  const gone = goneProp || isGone(change.error) || isGone(remove.error);
  const secretOpen = !d?.secret_set || replace;
  // shortcut: an optional field cannot be emptied once set (an empty box keeps the stored value), add a clear button when asked.
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (gone) return;
    const config: Record<string, unknown> = {}, secrets: Record<string, string> = {};
    for (const [k, , sec] of fields) {
      const x = (vals[k] ?? "").trim() || (!sec && d ? String(d.config[k] ?? "") : "");
      if (sec) { if (vals[k]) secrets[k] = vals[k]; } else if (x) config[k] = k === "port" ? Number(x) : x;
    }
    const body: DestinationBody = { kind, name: name.trim(), ...(d ? {} : { enabled: true }), send, config, ...(Object.keys(secrets).length ? { secret: secrets } : {}) };
    // An existing destination is saved with only what was changed, so a save never puts back what another Admin set meanwhile.
    const changed: DestinationChange = !d ? body : {
      ...(body.name !== d.name ? { name: body.name } : {}),
      config: Object.fromEntries(fields.filter(([k, , sec]) => !sec && String(config[k] ?? "") !== String(d.config[k] ?? "")).map(([k]) => [k, config[k] ?? ""])),
      send: { ...(send.findings !== d.send.findings ? { findings: send.findings } : {}), ...(send.audit !== d.send.audit ? { audit: send.audit } : {}) },
      ...(body.secret ? { secret: body.secret } : {}),
    };
    (d ? change.mutateAsync({ id: d.id, body: changed }) : add.mutateAsync(body)).then(onClose, () => undefined);
  };
  return (
    <Dialog title={d ? `Edit ${d.name}` : "Add destination"} onClose={onClose}>
      <form onSubmit={submit} style={{ display: "grid", gap: 10 }}>
        {!d && <div className={s.chips} role="group" aria-label="Kind">{(Object.keys(KINDS) as Kind[]).map(k => <button key={k} type="button" className="okx-btn okx-btn--sm" aria-pressed={kind === k} disabled={k === "wazuh" && !wazuh} title={k === "wazuh" && !wazuh ? "Link a Wazuh first" : undefined} onClick={() => setKind(k)}>{KINDS[k]}</button>)}</div>}
        {!d && DESTINATION[kind] && <HowToGet key={kind} id={`destination-${kind}`} steps={DESTINATION[kind]} docs={SEC_GUIDE} />}
        <label>Name<input className="okx-input" value={name} onChange={e => setName(e.target.value)} /></label>
        {d?.secret_set && !replace && fields.some(f => f[2]) && <div>Secrets: <span className={i.set}>set</span> <button type="button" className="okx-btn okx-btn--sm" onClick={() => setReplace(true)}>Replace</button></div>}
        {fields.map(([k, label, sec, opt]) => sec && !secretOpen ? null : <label key={k}>{label}{opt ? " (optional)" : ""}{k.endsWith("pem") || k.endsWith("cert") || (k.endsWith("key") && kind === "syslog")
            ? <textarea className="okx-field" rows={3} autoComplete="off" style={sec ? ({ WebkitTextSecurity: "disc" } as React.CSSProperties) : undefined} value={vals[k] ?? ""} onChange={e => setVals({ ...vals, [k]: e.target.value })} />
            : <input className="okx-input" type={sec ? "password" : k === "port" ? "number" : "text"} autoComplete="off" value={vals[k] ?? (sec ? "" : String(d?.config[k] ?? ""))} onChange={e => setVals({ ...vals, [k]: e.target.value })} />}</label>)}
        {kind === "sentinel" && <p className={i.note}>Sentinel bills ingestion per GB in your Azure account.</p>}
        <p className={s.tiny} style={{ margin: 0 }}>Tokens, keys and passwords are write-only. They are stored encrypted and never shown again.</p>
        <fieldset className={i.fs}><legend className={s.lbl}>What to send</legend>
          <label className={s.chk}><input type="checkbox" checked={send.findings} onChange={e => setSend({ ...send, findings: e.target.checked })} />Security findings</label>
          <label className={s.chk}><input type="checkbox" checked={send.audit} onChange={e => setSend({ ...send, audit: e.target.checked })} />OmniKrux audit log</label></fieldset>
        <GoneNotice on={gone} onClose={() => { void qc.invalidateQueries({ queryKey: ["secops"] }); onClose(); }} />
        {err && !gone && <p className={s.err} role="alert">{failure(err)}</p>}
        <div className={i.foot}>
          {d && <button type="button" className="okx-btn" disabled={gone} onClick={() => { remove.reset(); setSure(true); }}>Remove destination</button>}
          <span className={s.grow} /><button type="button" className="okx-btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="okx-btn okx-btn--primary" disabled={!name.trim() || add.isPending || change.isPending || gone}>{d ? "Save changes" : "Add destination"}</button></div>
      </form>
      {d && sure && <ReviewSheet title={`Remove ${d.name}?`} busy={remove.isPending} confirmLabel="Remove for good" danger error={remove.error && failure(remove.error)}
        onConfirm={() => remove.mutate(d.id, { onSuccess: onClose })} onCancel={() => setSure(false)}
        facts={[["What changes", "OmniKrux stops sending to it, deletes its settings and stored secrets, and drops what is still queued for it."], ["Can it be undone", "No. Add it again with its secrets."]]} />}
    </Dialog>
  );
}

function DestCard({ d, onEdit }: { d: Destination; onEdit: () => void }) {
  const change = useChangeDest(), test = useTestDest(), st = d.state;
  const badge = !d.enabled ? "Paused" : st.last_error ? "Failing" : "Sending";
  return (
    <li className={s.card}>
      <div className={s.head}><div><b>{d.name}</b><small>{KINDS[d.kind]}</small></div><span className={s.grow} /><span className={i.cov} data-state={badge}>{badge}</span></div>
      {!d.send.findings && !d.send.audit ? <p className={s.tiny}>Nothing selected, so nothing is sent.</p> : <p className={s.tiny}>Sends {[d.send.findings && "Security findings", d.send.audit && "OmniKrux audit log"].filter(Boolean).join(" and ")}.</p>}
      <p className={s.tiny}>Last sent {ago(st.last_sent_at)}. Queued {st.queued}.{st.dropped > 0 ? ` ${st.dropped} dropped.` : ""}</p>
      {st.last_error && <p className={i.note} role="alert">{st.last_error}</p>}
      <div className={i.acts}>
        <button className="okx-btn okx-btn--sm" disabled={change.isPending} onClick={() => change.mutate({ id: d.id, body: { enabled: !d.enabled } })}><Swap face={d.enabled ? "p" : "r"} faces={{ p: "Pause", r: "Resume" }} /></button>
        <button className="okx-btn okx-btn--sm" onClick={onEdit}>Edit</button>
        <button className="okx-btn okx-btn--sm" disabled={test.isPending} onClick={() => test.mutate(d.id)}>Send test event</button>
        {test.data && <span className={s.tiny} aria-live="polite">{test.data.ok ? "Test event sent." : `Test failed. ${test.data.error ?? ""}`}</span>}
        {test.error && <span className={s.err} role="alert">{failure(test.error)}</span>}
      </div>
    </li>
  );
}

function Wazuh({ onGo }: { onGo: () => void }) {
  const status = useStatus(), st = status.data, link = useLink(st?.mode === "linked").data?.link ?? null, unlink = useUnlink(), test = useTestLink();
  const [edit, setEdit] = useState(false), [sure, setSure] = useState(false);
  // Unlinked by someone else while Edit link is open: the form stays, with what was typed, and says so.
  const editor = edit && <Dialog title="Edit Wazuh link" onClose={() => setEdit(false)}><LinkForm initial={link} gone={st?.mode !== "linked"} onDone={() => setEdit(false)} onCancel={() => setEdit(false)} /></Dialog>;
  if (!st) return status.error ? <Empty title="Security did not answer">{failure(status.error)}</Empty> : <p role="status" className={s.tiny}>Loading...</p>;
  if (st.mode === "none") return <><div className={s.empty}><b>No SIEM linked</b>Link a Wazuh or install one in a cluster.<button className="okx-btn okx-btn--sm" onClick={onGo}>Go to SIEM</button></div>{editor}</>;
  const w = st.wazuh;
  return (
    <>
    <div className={`${s.card} ${s.connect}`}>
      <div className={s.head}><div><b>Wazuh{w?.version ? ` ${w.version}` : ""}</b><small>{st.mode === "linked" ? "Linked" : st.mode === "found" ? `Found${w?.place ? ` in ${w.place}` : ""}` : st.mode === "installing" ? "Installing" : `Installed${w?.place ? ` in ${w.place}` : ""}`}</small></div><span className={s.grow} /><span className={i.cov} data-state={w?.status === "error" ? "Failing" : "Sending"}>{w?.status === "error" ? "Indexer unreachable" : w?.status === "installing" ? "Installing" : "Reading"}</span></div>
      {link && <p className={s.tiny}>API user {link.manager_user}, indexer user {link.indexer_user}. Passwords: <span className={i.set}>{link.manager_password_set && link.indexer_password_set ? "set" : "missing"}</span></p>}
      {w?.error && <p className={i.note} role="alert">{w.error}</p>}
      {test.data && <p className={s.tiny} aria-live="polite">{test.data.ok ? "Both checks passed." : `Check failed. ${test.data.manager.error ?? test.data.indexer.error ?? ""}`}</p>}
      {(unlink.error || test.error) && <p className={s.err} role="alert">{failure(unlink.error ?? test.error)}</p>}
      {(st.mode === "linked" || st.mode === "found") && <div className={i.acts}>
        {st.mode === "linked" && <><button className="okx-btn okx-btn--sm" onClick={() => test.mutate(null)}>Test again</button>
        <button className="okx-btn okx-btn--sm" onClick={() => setEdit(true)}>Edit link</button></>}
        <button className="okx-btn okx-btn--sm" onClick={() => { unlink.reset(); setSure(true); }}>Unlink</button>
      </div>}
      {sure && <ReviewSheet title="Unlink Wazuh?" busy={unlink.isPending} confirmLabel="Unlink for good" danger error={unlink.error && failure(unlink.error)}
        onConfirm={() => unlink.mutate(undefined, { onSuccess: () => setSure(false) })} onCancel={() => setSure(false)}
        facts={[["What changes", "Unlinking forgets the stored passwords."], ["In Wazuh", "Your Wazuh is not changed."], ["Can it be undone", "Yes. Link it again with its passwords."]]} />}
    </div>
    {editor}
    </>
  );
}

export function SiemSettings({ onGo }: { onGo: () => void }) {
  const dest = useDestinations(), st = useStatus().data, [form, setForm] = useState<Destination | "new" | null>(null);
  return (
    <>
      <h3 className={s.h3}>SIEM</h3>
      <Wazuh onGo={onGo} />
      <div className={s.head} style={{ marginTop: 18 }}><h3 className={s.h3} style={{ margin: 0 }}>Sending</h3><span className={s.grow} /><button className="okx-btn okx-btn--sm" onClick={() => setForm("new")}>Add destination</button></div>
      <p className={s.tiny}>Choose where findings and the audit log go. Tokens, keys and passwords are write-only.</p>
      {dest.error && <p className={s.err} role="alert">{failure(dest.error)}</p>}
      {dest.data && !dest.data.items.length && <p className={s.tiny}>No destinations yet.</p>}
      <ul className={s.cards3} style={{ listStyle: "none", padding: 0 }}>{dest.data?.items.map(d => <DestCard key={d.id} d={d} onEdit={() => setForm(d)} />)}</ul>
      {form && <DestForm d={form === "new" ? null : form} gone={form !== "new" && !!dest.data && !dest.data.items.some(x => x.id === form.id)} wazuh={!!st && st.mode !== "none"} onClose={() => setForm(null)} />}
    </>
  );
}
