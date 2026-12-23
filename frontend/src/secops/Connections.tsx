import { useState } from "react";
import { GoneNotice, useKept } from "../api/Changed";
import { Dialog } from "./siem/Dialog";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import type { ConnectionView } from "./model";
import { Empty, Head } from "./parts";
import s from "./Secops.module.css";

type Props = {
  connections: ConnectionView[]; canEdit: boolean; busy?: boolean; // busy: a change is on its way, so a second click cannot build on old lists
  onConnect: () => void;
  onMode: (id: string, mode: "all" | "chosen") => void;
  onExclude: (id: string, excludes: string[], done?: () => void) => void;
  onChoose: (id: string, repo: string, chosen: boolean) => void;
  onEdit: (id: string, change: { name: string; token?: string }, done: () => void) => void;
  onRemove: (id: string, done: () => void) => void;
  writeGone?: boolean; // the last change found its connection deleted by someone else
  writeError?: string | null; // why the last change did not go through, shown in the open dialog
  onDialogClose?: () => void;
};

// `gone`: deleted by someone else while its Edit window was open; `typed` and `release` keep and drop that open card.
type CardProps = { c: ConnectionView; canEdit: boolean; busy?: boolean; gone?: boolean; typed?: () => void; release?: () => void } & Pick<Props, "onMode" | "onExclude" | "onChoose" | "onEdit" | "onRemove" | "writeError" | "writeGone" | "onDialogClose">;

function Card({ c, canEdit: editor, busy = false, gone = false, typed, release, onMode, onExclude, onChoose, onEdit, onRemove, writeError, writeGone, onDialogClose }: CardProps) {
  const [dialog, setDialog] = useState<"edit" | "remove" | null>(null);
  const [name, setName] = useState(c.label);
  const [token, setToken] = useState("");
  const close = () => { setDialog(null); setToken(""); onDialogClose?.(); release?.(); };
  const canEdit = editor && !busy && !gone;
  const deleted = gone || (dialog === "edit" && !!writeGone);
  const [draft, setDraft] = useState("");
  const bad = !!draft.trim() && !/^[^\s/]+\/\S+$/.test(draft.trim()); // owner/name, or group/sub/name
  const add = () => { const v = draft.trim(); if (!v || bad) return; if (c.excludes.includes(v)) setDraft(""); else onExclude(c.id, [...c.excludes, v], () => setDraft("")); }; // cleared only once saved: a refused one stays to fix or copy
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
              <input className="okx-input" title="owner/name, like acme/api" placeholder="owner/name, like acme/api" aria-label="Exclude a repo, as owner/name" value={draft} onChange={e => setDraft(e.target.value)} />
              <button type="submit" className="okx-btn okx-btn--sm" disabled={!draft.trim() || bad}>+ Add exclude</button>
              {bad && <span className={s.tiny} role="status" style={{ margin: 0 }}>Write it as owner/name.</span>}
            </form>
          )}
        </div>
      ) : (
        <div>
          <p className={s.lbl}>Read these repos</p>
          {c.repos.length === 0 && <span className={s.tiny}>No repo listed yet. They appear here once a scan has listed them.</span>}
          {c.repos.length > 0 && !c.repos.some(r => r.chosen) && <p className={s.tiny} role="status">No repo is chosen, so nothing is read.</p>}
          {c.repos.map(r => <label className={s.chk} key={r.name}><input type="checkbox" disabled={!canEdit} checked={r.chosen} onChange={e => onChoose(c.id, r.name, e.target.checked)} />{r.name}</label>)}
        </div>
      )}
      <small className={s.tiny} style={{ margin: 0 }}>Reads: {c.reads}</small>
      {editor && <div className={s.chips}>
        <button className="okx-btn okx-btn--sm" disabled={busy} aria-label={`Edit connection ${c.label}`} onClick={() => { setName(c.label); onDialogClose?.(); typed?.(); setDialog("edit"); }}>Edit</button>
        <button className="okx-btn okx-btn--sm" disabled={busy} aria-label={`Remove connection ${c.label}`} onClick={() => { onDialogClose?.(); setDialog("remove"); }}>Remove</button>
      </div>}
      {dialog === "edit" && <Dialog title={`Edit ${c.label}`} onClose={close}>
        <form onSubmit={e => { e.preventDefault(); if (name.trim() && !deleted) onEdit(c.id, { name: name.trim(), ...(token.trim() && { token: token.trim() }) }, close); }}>
          <label className={s.lbl}>Name<input className="okx-input" value={name} onChange={e => setName(e.target.value)} /></label>
          <label className={s.lbl}>New access token<input className="okx-input" type="password" autoComplete="new-password" value={token} onChange={e => setToken(e.target.value)} placeholder="Leave empty to keep the current one" /></label>
          <GoneNotice on={deleted} onClose={close} />
          {writeError && !deleted && <p className={s.err} role="alert">{writeError}</p>}
          <div className={s.chips}><button type="submit" className="okx-btn okx-btn--primary" disabled={!name.trim() || busy || deleted}>Save</button>
            <button type="button" className="okx-btn" onClick={close}>Cancel</button></div>
        </form>
      </Dialog>}
      {dialog === "remove" && <ReviewSheet title={`Remove ${c.label}?`} confirmLabel="Remove connection" danger busy={busy} error={writeError} onConfirm={() => onRemove(c.id, close)} onCancel={close}
        facts={[
          ["What changes", "Its repos, findings, fix records and scan history leave OmniKrux, and the stored token is deleted."],
          [`On ${c.platform}`, "Nothing changes."],
          ["Can it be undone", "No. Connecting it again starts over."],
        ]} />}
    </div>
  );
}

export function Connections({ connections, canEdit, busy, onConnect, ...card }: Props) {
  const { rows, typed, release } = useKept(connections);
  return (
    <>
      <Head title="Connections" action={canEdit && <button className="okx-btn okx-btn--primary" onClick={onConnect}>Connect a platform</button>}>
        Choose what OmniKrux reads. It reads pipeline files, Dockerfiles, Kubernetes files, dependency lists and settings files such as .env and Terraform, never other source code.
      </Head>
      {connections.length === 0 && <Empty title="No platform connected">{canEdit ? "Connect GitHub, GitLab or Azure DevOps to start." : "An admin connects the platforms."}</Empty>}
      <div className={s.cards3}>{rows.map(c => <Card key={c.id} c={c} canEdit={canEdit} busy={busy} gone={c.gone} typed={() => typed(c.id)} release={() => release(c.id)} {...card} />)}</div>
      <h3 className={s.h3}>When to scan</h3>
      <p className={s.tiny}>A platform is scanned as soon as it is connected, then every day. Press Scan now for one at any time.</p>
    </>
  );
}
