import { useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { failure } from "../../api/http";
import { HelpTip } from "../chrome/HelpTip";
import { useNow } from "../../hooks/useNow";
import { DialogShell } from "../dock/ConfirmDialog";
import c from "../dock/ConfirmDialog.module.css";
import { APPS } from "../shell/apps";
import { answerWords, composeCommand, helmCommand, useHubApps, useRemoveHubApp, type HubApp } from "../shell/hubApps";
import s from "./CloudSettings.module.css";
import a from "./AppsSection.module.css";
import settings from "./SettingsView.module.css";

const SparkIcon = () => <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM18 16l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round"/></svg>;
const HubIcon = () => <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="1.6"/><path d="M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18M3 12h18" fill="none" stroke="currentColor" strokeWidth="1.6"/></svg>;

const CHIP = {
  running: { text: "Running", tone: "okx-badge--success" },
  not_responding: { text: "Not responding", tone: "okx-badge--warning" },
  needs_newer_hub: { text: "Not loaded", tone: "okx-badge--danger" },
} as const;

function RemoveAppDialog({ app, onClose, focusAfterRemoval }: { app: HubApp; onClose: () => void; focusAfterRemoval: React.RefObject<HTMLElement | null> }) {
  const id = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  const restoreFocusTo = useRef<HTMLElement | null>(null);
  const remove = useRemoveHubApp();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    setError(null);
    setBusy(true);
    try {
      await remove(app.id);
      restoreFocusTo.current = focusAfterRemoval.current;
      onClose();
    } catch (err) {
      setError(failure(err));
    } finally {
      setBusy(false);
    }
  }

  return createPortal(<DialogShell provider="hub" busy={busy} onCancel={onClose} first={cancel} restoreFocusTo={restoreFocusTo}
    labelledBy={`${id}-title`} describedBy={`${id}-body`} className={s.dialog}>
    <h2 className={c.title} id={`${id}-title`}>Remove {app.title} from the list?</h2>
    <div className={s.confirmCopy} id={`${id}-body`}>
      <p>{app.title} stops showing in the rail. Its data stays in its own volume, and it comes back when the app starts again.</p>
    </div>
    {error && <p className={c.error} role="alert">{error}</p>}
    <div className={c.actions}>
      <button type="button" className={c.btn} ref={cancel} disabled={busy} onClick={onClose}>Cancel</button>
      <button type="button" className={`${c.btn} ${c.go}`} disabled={busy} onClick={() => void confirm()}>{busy ? "Removing…" : "Remove from list"}</button>
    </div>
  </DialogShell>, document.body);
}

/** Settings, Apps: the hub and each app with its state, and how to add one that is not running. */
export function AppsSection() {
  const hub = useHubApps(true);
  const now = useNow(30000);
  const heading = useRef<HTMLHeadingElement>(null);
  const [removing, setRemoving] = useState<HubApp | null>(null);
  const data = hub.data;

  return <section className={settings.section} id="apps" aria-labelledby="settings-apps-heading">
    <div className={settings.sh}><h2 id="settings-apps-heading" ref={heading} tabIndex={-1}>Apps</h2><HelpTip label="About apps">Each app runs in its own container next to the hub. The rail shows the apps the hub can reach.</HelpTip></div>
    {hub.isPending && <p className={s.muted}>Loading apps…</p>}
    {hub.isError && <p className={s.warning} role="alert">{failure(hub.error)} <button type="button" data-reads onClick={() => void hub.refetch()}>Retry apps</button></p>}
    {data && <>
      <ul className={a.rows} aria-label="Hub and apps">
        <li className={a.row}>
          <span className={a.top}><span className={a.icon}><HubIcon /></span><span className="okx-badge okx-badge--success">Running</span></span>
          <span className={a.name}>OmniKrux</span>
          <span className={a.meta}><span className={a.mono}>OmniKrux {data.hub.version}</span><br />Sign-in, clusters, cloud accounts, audit</span>
        </li>
        {data.apps.map(app => {
          const Icon = APPS.find(def => def.id === app.id)?.Icon;
          const chip = CHIP[app.state];
          return <li key={app.id} className={a.row}>
            <span className={a.top}><span className={a.icon}>{Icon ? <Icon /> : <SparkIcon />}</span><span className={`okx-badge ${chip.tone}`}>{chip.text}</span></span>
            <span className={a.name}>{app.title}</span>
            <span className={a.meta}><span className={a.mono}>{app.title} {app.version}</span><br />
              {app.state === "needs_newer_hub" ? `Needs OmniKrux ${app.needs_hub} or newer` : answerWords(app, now.getTime())}</span>
            {app.state === "not_responding" && <button type="button" aria-label={`Remove ${app.title} from the list`} onClick={() => setRemoving(app)}>Remove from list</button>}
            {app.state === "needs_newer_hub" && <span className={a.why}>OmniKrux is {data.hub.version}. Update OmniKrux to load {app.title}; its data is safe in its own volume.</span>}
          </li>;
        })}
      </ul>
      <details className={a.add} open={data.available.length > 0 || data.apps.length === 0}>
        <summary>Add an app</summary>
        <div className={a.addBody}>
          {data.apps.length === 0 && <p><strong>No apps are running yet.</strong> Start one next to the hub, then reload this page.</p>}
          {data.available.length === 0 && data.apps.length > 0 && <p>Every released app is running.</p>}
          {data.available.map(app => <div key={app.id}>
            {data.apps.length > 0 && <p>{app.title} is not running. Start it next to the hub, then reload this page.</p>}
            {data.apps.length === 0 && <p>{app.title}</p>}
            <p>With Docker Compose:</p><pre className={a.mono}>{composeCommand(app.id)}</pre>
            <p>With Helm:</p><pre className={a.mono}>{helmCommand(app.id)}</pre>
          </div>)}
        </div>
      </details>
    </>}
    {removing && <RemoveAppDialog app={removing} onClose={() => setRemoving(null)} focusAfterRemoval={heading} />}
  </section>;
}
