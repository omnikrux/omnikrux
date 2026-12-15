import { useState } from "react";
import type { ConnectionView } from "./model";
import { Empty, Head } from "./parts";
import s from "./Secops.module.css";

type Props = {
  connections: ConnectionView[]; canEdit: boolean; busy?: boolean; // busy: a change is on its way, so a second click cannot build on old lists
  onConnect: () => void;
  onMode: (id: string, mode: "all" | "chosen") => void;
  onExclude: (id: string, excludes: string[]) => void;
  onChoose: (id: string, repo: string, chosen: boolean) => void;
};

function Card({ c, canEdit: editor, busy = false, onMode, onExclude, onChoose }: { c: ConnectionView; canEdit: boolean; busy?: boolean } & Pick<Props, "onMode" | "onExclude" | "onChoose">) {
  const canEdit = editor && !busy;
  const [draft, setDraft] = useState("");
  const add = () => { const v = draft.trim(); if (v && !c.excludes.includes(v)) onExclude(c.id, [...c.excludes, v]); setDraft(""); };
  return (
    <div className={s.card}>
      <div className={s.head}>
        <span className={s.plat}>{c.platform[0]}</span>
        <div><b>{c.platform}</b><small>{c.label}</small></div>
        <span className={`okx-badge okx-badge--${c.error ? "danger" : "success"}`} style={{ marginLeft: "auto" }}>{c.error ? "Needs attention" : "Connected"}</span>
      </div>
      {c.error && <p className={s.err} role="alert">{c.error}</p>}
      <div className={s.seg} role="group" aria-label={`Repos read from ${c.label}`}>
        <button aria-pressed={c.mode === "all"} disabled={!canEdit} onClick={() => onMode(c.id, "all")}>All repos</button>
        <button aria-pressed={c.mode === "chosen"} disabled={!canEdit} onClick={() => onMode(c.id, "chosen")}>Chosen repos</button>
      </div>
      {c.mode === "all" ? (
        <div>
          <p className={s.lbl}>Excluded</p>
          <div className={s.chips}>
            {c.excludes.length === 0 && <span className={s.tiny} style={{ margin: 0 }}>Nothing excluded. New repos are read on the next scan.</span>}
            {c.excludes.map(x => <span key={x} className={s.ex}>{x}{canEdit && <button aria-label={`Remove exclude ${x}`} onClick={() => onExclude(c.id, c.excludes.filter(e => e !== x))}>&times;</button>}</span>)}
          </div>
          {canEdit && (
            <form className={s.excl} style={{ marginTop: 8 }} onSubmit={e => { e.preventDefault(); add(); }}>
              <input className="okx-input" placeholder="owner/name, like acme/api" aria-label="Exclude a repo, as owner/name" value={draft} onChange={e => setDraft(e.target.value)} />
              <button type="submit" className="okx-btn okx-btn--sm" disabled={!draft.trim()}>+ Add exclude</button>
            </form>
          )}
        </div>
      ) : (
        <div>
          <p className={s.lbl}>Read these repos</p>
          {c.repos.length === 0 && <span className={s.tiny}>No repos listed yet. They appear here once a scan has listed them.</span>}
          {c.repos.map(r => <label className={s.chk} key={r.name}><input type="checkbox" disabled={!canEdit} checked={r.chosen} onChange={e => onChoose(c.id, r.name, e.target.checked)} />{r.name}</label>)}
        </div>
      )}
      <small className={s.tiny} style={{ margin: 0 }}>Reads: {c.reads}</small>
    </div>
  );
}

export function Connections({ connections, canEdit, busy, onConnect, onMode, onExclude, onChoose }: Props) {
  return (
    <>
      <Head title="Connections" action={canEdit && <button className="okx-btn okx-btn--primary" onClick={onConnect}>Connect a platform</button>}>
        Choose what OmniKrux reads. It only reads pipeline files and Dockerfiles, never other code.
      </Head>
      {connections.length === 0 && <Empty title="No platform connected">{canEdit ? "Connect GitHub, GitLab or Azure DevOps to start." : "An admin connects the platforms."}</Empty>}
      <div className={s.cards3}>{connections.map(c => <Card key={c.id} c={c} canEdit={canEdit} busy={busy} onMode={onMode} onExclude={onExclude} onChoose={onChoose} />)}</div>
      <h3 className={s.h3}>When to scan</h3>
      <p className={s.tiny}>A platform is scanned as soon as it is connected, then every day. Press Scan now for one at any time.</p>
    </>
  );
}
