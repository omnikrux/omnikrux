import { useState } from "react";
import { FixDetail } from "../clusters/ClustersPage";
import type { ClusterDetail } from "../clusters/model";
import c from "../clusters/Clusters.module.css";
import e from "../exposure/Exposure.module.css";
import i from "../images/Images.module.css";
import { SEVERITIES } from "../model";
import { Empty, Head, Sev } from "../parts";
import s from "../Secops.module.css";
import { TOPICS, type IdentityApi, type Topic } from "./api";

type Props = {
  data: IdentityApi; canFix: boolean; busy: boolean; error: string | null;
  detail: (id: string) => ClusterDetail | null; onExpand: (id: string | null) => void; onOpenFix: (id: string) => void; onConnect: (what: "cloud" | "repo") => void;
};
const NOTE: Partial<Record<Topic, string>> = {
  no_mfa: "Azure MFA is Not checked, it needs an Entra ID P1 license. SSO users: MFA is set at your identity provider, Not checked here.",
};

/** Who and what holds access, by topic: OmniKrux users, cloud accounts and code platforms in one list. */
export function IdentityPage({ data, canFix, busy, error, detail, onExpand, onOpenFix, onConnect }: Props) {
  const [tab, setTab] = useState<Topic>("no_mfa");
  const [place, setPlace] = useState("all");
  const [open, setOpen] = useState<string | null>(null);
  const others = data.places.filter(p => p.kind !== "omnikrux");
  if (others.length === 0 && data.findings.length === 0)
    return (
      <>
        <Head title="Identity">Accounts, keys and admin rights that help an attacker, with steps to fix each one.</Head>
        <Empty title="No cloud account or code platform connected">OmniKrux users are read now. Connect AWS, GCP, Azure, GitHub or GitLab to check their MFA, keys and admins too.
          <span className={s.chips} style={{ marginTop: 12 }}>
            <button className="okx-btn okx-btn--sm okx-btn--primary" onClick={() => onConnect("cloud")}>Connect cloud account</button>
            <button className="okx-btn okx-btn--sm" onClick={() => onConnect("repo")}>Connect code platform</button></span></Empty>
      </>
    );
  const mine = data.findings.filter(f => place === "all" || f.place_id === place);
  const rows = mine.filter(f => f.topic === tab).sort((a, b) => SEVERITIES.indexOf(a.severity) - SEVERITIES.indexOf(b.severity));
  const name = (id: string) => data.places.find(p => p.id === id)?.name ?? id;
  const gaps = data.places.flatMap(p => (p.read ? p.not_checked.map(n => `${p.name}: ${n.check.replaceAll("_", " ")} (${n.reason})`) : [`${p.name}: ${p.reason ?? p.not_checked[0]?.reason ?? "could not be read"}`]));
  const unread = data.places.filter(p => !p.read);
  // A zero nobody could check is not a zero: say so instead.
  const unknown = (t: Topic) => { const u = data.unchecked?.[t] ?? []; return place === "all" ? u.length > 0 : u.includes(place); };
  const count = (t: Topic) => (place === "all" ? data.topics[t] : mine.filter(f => f.topic === t).length) || (unknown(t) ? "Not checked" : 0);
  const toggle = (id: string) => { const n = open === id ? null : id; setOpen(n); onExpand(n); };
  return (
    <>
      <Head title="Identity">Accounts, keys and admin rights that help an attacker, with steps to fix each one.</Head>
      <div className={c.src}><span><b>Read:</b> {data.places.filter(p => p.read).map(p => p.name).join(", ") || "nothing yet"}</span></div>
      {gaps.length > 0 && <p className={s.tiny} role="status"><b>Not checked:</b> {gaps.join("; ")}</p>}
      {data.names_hidden && <p className={c.note}>Names are shown to Security operators. You see counts and the steps.</p>}
      <div className={c.tabs} role="group" aria-label="Topics" style={{ marginTop: 12 }}>
        {TOPICS.map(([t, l]) => <button key={t} aria-pressed={tab === t} onClick={() => { setTab(t); setOpen(null); onExpand(null); }}>{l}<b>{count(t)}</b></button>)}
      </div>
      <div className={i.tools}>
        {["all", ...data.places.map(p => p.id)].map(p => <button key={p} className={i.chip} aria-pressed={place === p} onClick={() => setPlace(p)}>{p === "all" ? "All places" : name(p)}</button>)}
      </div>
      {NOTE[tab] && data.places.some(p => p.kind === "azure") && <p className={c.note}>{NOTE[tab]}</p>}
      {error && <p className={s.err} role="alert">{error}</p>}
      {rows.length > 0 ? (
        <div role="list">
          <div className={c.cols} aria-hidden="true"><span>Severity</span><span>Finding</span><span>Who and where</span><span>Place</span><span style={{ textAlign: "right" }}>Fix</span></div>
          {rows.map(f => (
            <div className={c.item} role="listitem" key={f.id}>
              <button className={c.row} aria-expanded={open === f.id} aria-controls={open === f.id ? `d-${f.id}` : undefined} onClick={() => toggle(f.id)}>
                <Sev v={f.severity} /><span className={c.t}>{f.title}</span><span className={c.loc}>{f.place || f.path}</span>
                <span className={e.sub}>{name(f.place_id)}</span>
                <span className={c.fx}>{f.fixable ? <b>Open PR</b> : "Steps"}</span>
              </button>
              {open === f.id && <FixDetail id={f.id} d={detail(f.id)} fixable={f.fixable} canFix={canFix} busy={busy} onOpenFix={onOpenFix} />}
            </div>
          ))}
        </div>
      ) : <Empty title={unknown(tab) ? "Not checked" : "Nothing here"}>{unread.length || unknown(tab) ? "Nothing found in what was read. What could not be read is listed above, so this is not a clean result for it." : "No findings for this topic and place."}</Empty>}
    </>
  );
}
