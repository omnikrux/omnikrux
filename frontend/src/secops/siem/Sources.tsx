import { useState } from "react";
import s from "../Secops.module.css";
import { Empty } from "../parts";
import { clock, ago, type Source, type Sources as SourcesData, type Status } from "./api";
import i from "./Siem.module.css";

const STATE = { reporting: "Reporting", silent: "Silent", not_set_up: "Not set up", waiting: "Waiting for first event" } as const;

function Detail({ x, installed, admin, onAdd }: { x: Source; installed: boolean; admin: boolean; onAdd: () => void }) {
  return (
    <div className={i.blocks}>
      <section><h4>1. In your cloud</h4>{x.cloud_steps.length ? <ol>{x.cloud_steps.map(t => <li key={t}>{t}</li>)}</ol> : <p className={s.tiny}>Nothing to turn on.</p>}{x.cost_note && <p className={i.note}>{x.cost_note}</p>}</section>
      <section><h4>2. A read only login for Wazuh</h4>{x.login.length > 0 && <ul>{x.login.map(t => <li key={t}>{t}</li>)}</ul>}<p className={s.tiny}>Create it for Wazuh. OmniKrux never shares its own cloud logins.</p></section>
      <section><h4>3. Wazuh configuration</h4>
        <pre className={i.pre}>{x.block}</pre>
        <div className={i.acts}>
          <button className="okx-btn okx-btn--sm" onClick={() => void navigator.clipboard?.writeText(x.block).catch(() => undefined)}>Copy</button>
          {installed && x.can_add && <button className="okx-btn okx-btn--sm okx-btn--primary" disabled={!admin} title={admin ? undefined : "Only an Admin changes Wazuh"} onClick={onAdd}>Add to Wazuh</button>}
        </div>
        {!installed && <p className={s.tiny}>Linked Wazuh: add this block to its ossec.conf yourself, then restart the manager.</p>}
      </section>
    </div>
  );
}

export function SourcesView({ data, status, admin, onAdd }: { data: SourcesData; status: Status; admin: boolean; onAdd: (x: Source) => void }) {
  const [open, setOpen] = useState<string | null>(null), [f, setF] = useState<Source["state"] | "all">("all");
  const c = status.sources, shown = data.items.filter(x => f === "all" || x.state === f);
  if (!data.items.length) return <Empty title="No log sources found">Add a cloud account first. Its log sources show here.</Empty>;
  const tiles: [Source["state"] | "all", string, number][] = [["all", "Sources", c?.total ?? data.items.length], ["reporting", "Reporting", c?.reporting ?? 0], ["silent", "Silent", c?.silent ?? 0], ["not_set_up", "Not set up", c?.not_set_up ?? 0]];
  const groups = [...new Set(shown.map(x => x.group))];
  return (
    <>
      <div className={i.tiles}>{tiles.map(([k, l, n]) => <button key={k} className={i.tile} aria-pressed={f === k} onClick={() => setF(k)}><b>{n}</b>{l}</button>)}</div>
      {c && c.waiting > 0 && <p className={s.tiny}>{c.waiting} waiting for a first event.</p>}
      {groups.map(g => (
        <div key={g}><h3 className={s.h3}>{g}</h3>
          <ul className={i.list}>{shown.filter(x => x.group === g).map(x => (
            <li key={x.id} className={i.hrow}>
              <div className={i.sline}>
                <button className={i.hname} aria-expanded={open === x.id} onClick={() => setOpen(open === x.id ? null : x.id)}><b>{x.name}</b><small>{x.place}</small></button>
                <span className={i.cov} data-state={x.state}>{STATE[x.state]}{x.state === "reporting" && x.last_event ? <small> last event {clock(x.last_event)}, {ago(x.last_event)}</small> : null}</span>
                <span className={i.fnd}>{x.events_24h === null ? "Not read" : `${x.events_24h} events`}</span>
              </div>
              {open === x.id && <Detail x={x} installed={status.mode === "installed"} admin={admin} onAdd={() => onAdd(x)} />}
            </li>))}</ul></div>
      ))}
    </>
  );
}
