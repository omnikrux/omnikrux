import { useState } from "react";
import { failure, postJson } from "../../../api/http";
import s from "../SettingsView.module.css";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { SettingsCard, SettingsPage, SettingsRow, SettingsSection } from "../page";
import { useCompliance, useReload, type Compliance } from "./data";
import { Stale } from "./Stale";

type Value = string | number | boolean;
const said = (v: Value) => v === true ? "yes" : v === false ? "no" : String(v);
const cap = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);
type Setting = Compliance["settings"][number];
/** The page says a setting in plain words: the unit goes with the value, not in the label ("60 minutes", "For ever"). The words from the hub are not changed. */
function plain(x: Setting): { title: string; value: string; needs: string } {
  const unit = /^(.*) in (minutes|hours|days)$/.exec(x.title.replace(/ \(0: for ever\)$/, ""));
  const title = unit ? unit[1] : x.title.replace(/ \(0: for ever\)$/, "");
  const v = x.value;
  const value = x.id === "audit_retention" && v === 0 ? "For ever" : unit ? `${v} ${unit[2]}` : cap(v === true ? "yes" : v === false ? "no" : String(v));
  const first = x.on_requires.replace(/^Required: /, "required; ");
  const needs = cap(first);
  return { title, value, needs };
}
const KIND = { mail: "Mail account", cluster: "Cluster" } as const;

/** Compliance mode: what each setting is now and what turning it on requires. The Compliance app turns it on. */
export function ComplianceSection({ admin }: { admin: boolean }) {
  const read = useCompliance();
  return <SettingsPage title="Compliance mode" hint="Stricter settings that help you meet audit rules. The Compliance app turns them on after a scan with no open blocker.">
    {read.isLoadingError ? <p role="alert" className={h.err}>Compliance mode could not be read. {failure(read.error)}</p>
      : !read.data ? <p className={s.notice} role="status">Reading compliance mode…</p>
      : <><Stale q={read} /><Body c={read.data} admin={admin} /></>}
  </SettingsPage>;
}

function Body({ c, admin }: { c: Compliance; admin: boolean }) {
  const when = c.changed_at ? new Date(c.changed_at).toLocaleString() : null;
  return <>
    <SettingsSection title="State">
      <SettingsCard padded={false}>
        <SettingsRow title={<><span style={{ display: "inline-block", marginBottom: 6 }} className={`okx-badge ${c.on ? "okx-badge--success" : "okx-badge--plain"}`}>{c.on ? "On" : "Off"}</span></>}
          hint={c.on ? `Turned on by ${c.changed_by} on ${when} after scan ${c.scan_id}.` : c.changed_by ? `Turned off by ${c.changed_by} on ${when}: ${c.reason}` : "Not turned on yet."} />
      </SettingsCard>
    </SettingsSection>
    <SettingsSection title="Settings" hint="What each setting is now, and what turning compliance mode on requires.">
      <div className={a.tableCard}>
        <table className={a.comp} aria-label="Compliance mode settings">
          <thead><tr><th scope="col">Setting</th><th scope="col">Now</th><th scope="col">With compliance mode</th></tr></thead>
          <tbody>{c.settings.map(x => { const w = plain(x); return <tr key={x.id}><th scope="row">{w.title}</th><td><b className={a.value}>{w.value}</b></td><td>{w.needs}</td></tr>; })}</tbody>
        </table>
      </div>
    </SettingsSection>
    <SettingsSection title="Facts about this install">
      <SettingsCard padded={false}>
        <div role="group" aria-label="Facts about this install">
          {c.checks.map(x => <SettingsRow key={x.id} title={x.title}><b className={a.value}>{said(x.value)}</b></SettingsRow>)}
        </div>
      </SettingsCard>
    </SettingsSection>
    {c.plain_connections.length > 0 && <SettingsSection title="Plain connections" hint="Connections that do not use an encrypted channel.">
      <SettingsCard padded={false}>
        <div role="group" aria-label="Plain connections">
          {c.plain_connections.map(x => <SettingsRow key={`${x.kind}-${x.id}`} title={x.name}><span className={a.muted}>{KIND[x.kind]}</span></SettingsRow>)}
        </div>
      </SettingsCard>
    </SettingsSection>}
    {c.on && admin && <SettingsSection title="Turn it off"><TurnOff /></SettingsSection>}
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
