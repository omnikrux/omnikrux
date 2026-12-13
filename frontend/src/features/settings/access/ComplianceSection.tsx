import { useState } from "react";
import { failure, postJson } from "../../../api/http";
import s from "../SettingsView.module.css";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { useCompliance, useReload, type Compliance } from "./data";

type Value = string | number | boolean;
const said = (v: Value) => v === true ? "yes" : v === false ? "no" : String(v);
const KIND = { mail: "Mail account", cluster: "Cluster" } as const;

/** Compliance mode: what each setting is now and what turning it on requires. The Compliance app turns it on. */
export function ComplianceSection({ admin }: { admin: boolean }) {
  const read = useCompliance();
  return <section id="compliance" aria-labelledby="compliance-heading" className={s.section}>
    <div className={s.sh}><h2 id="compliance-heading">Compliance mode</h2></div>
    {read.isError ? <p role="alert" className={h.err}>Compliance mode could not be read. {failure(read.error)}</p>
      : !read.data ? <p className={s.notice} role="status">Reading compliance mode…</p>
      : <Body c={read.data} admin={admin} />}
  </section>;
}

function Body({ c, admin }: { c: Compliance; admin: boolean }) {
  const when = c.changed_at ? new Date(c.changed_at).toLocaleString() : null;
  return <>
    <div className={`${a.card} ${a.state}`} data-on={c.on || undefined}>
      <b>{c.on ? "On" : "Off"}</b>
      <p>{c.on ? `Turned on by ${c.changed_by} on ${when} after scan ${c.scan_id}.`
        : c.changed_by ? `Turned off by ${c.changed_by} on ${when}: ${c.reason}`
        : "Stricter settings that help you meet audit rules. The Compliance app turns them on after a scan with no open blocker."}</p>
    </div>
    <div className={a.tableCard}>
      <table className={a.table}>
        <thead><tr><th>Setting</th><th>Now</th><th>When on</th></tr></thead>
        <tbody>{c.settings.map(x => <tr key={x.id}><td>{x.title}</td><td>{x.id === "audit_retention" && x.value === 0 ? "for ever" : said(x.value)}</td><td className={a.muted}>{x.on_requires}</td></tr>)}</tbody>
      </table>
    </div>
    <dl className={`${a.card} ${a.checks}`} aria-label="Facts about this install">
      {c.checks.map(x => <div key={x.id}><dt>{x.title}</dt><dd>{said(x.value)}</dd></div>)}
    </dl>
    {c.plain_connections.length > 0 && <div className={a.tableCard}>
      <table className={a.table} aria-label="Plain connections">
        <thead><tr><th>Plain connection</th><th>Kind</th></tr></thead>
        <tbody>{c.plain_connections.map(x => <tr key={`${x.kind}-${x.id}`}><td>{x.name}</td><td>{KIND[x.kind]}</td></tr>)}</tbody>
      </table>
    </div>}
    {c.on && admin && <TurnOff />}
  </>;
}

function TurnOff() {
  const [confirm, setConfirm] = useState("");
  const [reason, setReason] = useState("");
  const [state, setState] = useState<{ busy?: boolean; problem?: string }>({});
  const reload = useReload();
  async function turnOff() {
    setState({ busy: true });
    try {
      await postJson("/api/hub/compliance/off", { confirm, reason });
      await reload();
    } catch (e) { setState({ problem: failure(e) }); }
  }
  return <form className={`${a.card} ${a.timeouts}`} onSubmit={e => { e.preventDefault(); void turnOff(); }}>
    <p className={a.wide}>Turning it off loosens these settings at once. It is audited, and every administrator and the default channel are warned.</p>
    <label className={h.field}>Reason<input required maxLength={500} value={reason} onChange={e => setReason(e.target.value)} /></label>
    <label className={h.field}>Type turn off to confirm<input required maxLength={40} autoComplete="off" value={confirm} onChange={e => setConfirm(e.target.value)} /></label>
    <button type="submit" className={`${h.btn} ${a.danger}`} disabled={state.busy || confirm.trim().toLowerCase() !== "turn off" || !reason.trim()}>Turn off compliance mode</button>
    {state.problem && <p role="alert" className={h.err}>{state.problem}</p>}
  </form>;
}
