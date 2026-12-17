import { lazy, Suspense, useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { KindInfo } from "../../api/types";
import { useAnyGrant, useCan } from "../../api/useCan";
import { parseHash, settingsHash, SETTINGS_TABS, type SettingsTab } from "../../route";
import { useHubApps } from "../shell/hubApps";
import { PinnedKindsSection } from "./PinnedKindsSection";
import { usePinnedKinds } from "./pinnedKinds";
import { StorageSaveNotices } from "./StorageSaveNotices";
import { AppsSection } from "./AppsSection";
import { AccountsSection } from "./AccountsSection";
import { ClustersSection } from "./ClustersSection";
import { EncryptionSection } from "./EncryptionSection";
import { AuditLogSection } from "./AuditLogSection";
import { AddressSection } from "./AddressSection";
import { MailAccountsSection } from "./MailAccountsSection";
import { ChannelsSection } from "./ChannelsSection";
import { HelpTip } from "../chrome/HelpTip";
import { ThemeSection } from "./ThemeSection";
import { AppSettingsEntry } from "../shell/AppEntry";
import { useConfirm } from "../shell/ReviewSheet";
import s from "./SettingsView.module.css";

// People, tokens and sessions: its own chunk, so the first load does not grow.
const AccessSettings = lazy(() => import("./access/AccessSettings"));

type Section = "pinned-kinds" | "this-browser" | "address" | "mail-accounts" | "channels" | "cloud-accounts";
const TITLES: Record<SettingsTab, string> = { general: "General", accounts: "Accounts", kubernetes: "Kubernetes", monitoring: "Monitoring", email: "Email", calendar: "Calendar", infra: "Cloud" };
/** The tab that holds a section (General unless listed). Mail and calendar accounts have their own tab. */
export const tabOf = (section?: Section): SettingsTab => section === "pinned-kinds" || section === "cloud-accounts" ? "kubernetes" : section === "mail-accounts" ? "accounts" : "general";
const LEAVE = { title: "Leave without saving?", text: "What you typed in the open form will be lost.", confirmLabel: "Leave", cancelLabel: "Stay", danger: true };

function General({ saveProblem }: { saveProblem: string | null }) {
  const pinned = usePinnedKinds();
  // The hub answers these cards only to a Viewer on OmniKrux: nobody else sees them.
  const access = useCan("omnikrux", "viewer");
  return <>
    {access && <Suspense fallback={null}><AccessSettings /></Suspense>}
    <AppsSection />
    <ThemeSection />
    {access && <><ChannelsSection /><AddressSection /><EncryptionSection /></>}
    <AuditLogSection />
    <section id="this-browser" aria-labelledby="browser-heading" className={s.section}>
      <div className={s.sh}><h2 id="browser-heading">This browser</h2><HelpTip label="About this browser">Tabs and pinned kinds are saved in this browser only, not shared with anyone.</HelpTip></div>
      {pinned.loadProblem && <div role="alert" className={s.problem}>{pinned.loadProblem} <button type="button" aria-label="Dismiss pinned kinds notice" onClick={pinned.dismissLoadProblem}>Dismiss</button></div>}
      <StorageSaveNotices workspaceProblem={saveProblem} className={s.problem}/>
      {!saveProblem && !pinned.saveProblem && !pinned.loadProblem && <p className={s.notice}>Tabs and pinned kinds are saved in this browser.</p>}
    </section>
  </>;
}

/** An app's own settings from its image, under the hub's own sections for it. A stopped app says so: no old values. */
function AppSettings({ id, onOpenGeneral }: { id: Exclude<SettingsTab, "general" | "accounts">; onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  const hub = useHubApps();
  const anyRole = useAnyGrant(id);
  const app = hub.data?.apps.find(a => a.id === id);
  if (!app) return null;
  // The hub refuses the app's own files without a role on it: say that, not "did not load".
  if (!anyRole) return <p className={s.notice} role="status">No access to {app.title} yet. Ask an administrator to grant you a role on {app.title}.</p>;
  if (app.state !== "running") return <p className={s.notice} role="status">{app.state === "not_responding"
    ? `${app.title} is not responding. Start its container (for example docker compose start ${app.id}) and this tab comes back.`
    : `${app.title} is not loaded. Update the hub image (see General, Apps) and this tab comes back.`}</p>;
  return <AppSettingsEntry app={app} render={Settings => {
    const Panel = Settings as React.ComponentType<{ onOpenGeneral(section?: "mail-accounts" | "channels"): void }>;
    return <Panel onOpenGeneral={onOpenGeneral} />;
  }} />;
}

export function SettingsView({ kinds, saveProblem = null, section, tab, mailReturn }: {
  kinds: readonly KindInfo[] | undefined;
  saveProblem?: string | null;
  section?: Section;
  /** The tab asked for; without one, the section's tab, else General. */
  tab?: SettingsTab;
  /** What the provider's sign-in sent back in the address: `connected` (an account id) or `error` (a code). */
  mailReturn?: { connected?: string; error?: string };
}) {
  const root = useRef<HTMLDivElement>(null);
  const hub = useHubApps();
  const access = useCan("omnikrux", "viewer");
  const [asked, setAsked] = useState<SettingsTab>(tab ?? tabOf(section));
  const dirty = useRef<Element | null>(null); // the open panel that has input in it
  const installed = hub.data?.apps.map(a => a.id);
  // Until the hub's list is known the asked-for tab is trusted; after it, an app that is not installed has no tab.
  const tabs: SettingsTab[] = ["general", "accounts", ...SETTINGS_TABS.filter(t => installed ? installed.includes(t) : t === asked)];
  const current = tabs.includes(asked) ? asked : "general";

  // A reload or a link lands with the shell's own address; this tab's address replaces it.
  useEffect(() => {
    if (!tab && !section) return;
    try { if (location.hash !== settingsHash(current)) history.replaceState(history.state, "", settingsHash(current)); } catch { /* throttled: the old address stays */ }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // Once the hub's list shows the asked-for app is not installed, the address names the tab shown instead.
  useEffect(() => {
    if (!installed || current === asked) return;
    try { if (location.hash !== settingsHash(current)) history.replaceState(history.state, "", settingsHash(current)); } catch { /* throttled: the old address stays */ }
  }, [installed, current, asked]);
  // Centre the active tab inside the strip only: scrollIntoView would also slide the whole shell sideways on a phone.
  useEffect(() => {
    const tab = root.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
    const strip = tab?.closest<HTMLElement>(`.${s.tabsScroll}`);
    if (tab && strip) { const t = tab.getBoundingClientRect(), r = strip.getBoundingClientRect(); strip.scrollLeft += t.left - r.left - (r.width - t.width) / 2; }
  }, [current]);
  useEffect(() => { if (tab) setAsked(tab); }, [tab]);
  useEffect(() => { if (section) setAsked(tabOf(section)); }, [section]);
  useEffect(() => { if (section && asked === tabOf(section)) root.current?.querySelector(`#${section}`)?.scrollIntoView?.({ block: "start" }); }, [section, asked]);
  // Back and Forward between tabs: the address is the truth.
  useEffect(() => {
    const onPop = () => { const t = parseHash(location.hash); if (t && "app" in t && t.app === "settings") setAsked(t.settingsTab ?? "general"); };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  // shortcut: "typed in a form" is any edit made inside an open panel, and the Back button is not guarded; a form-by-form check is not worth it yet.
  useEffect(() => {
    const note = (e: Event) => { const d = (e.target as Element | null)?.closest?.('[role="dialog"]'); if (d) dirty.current = d; };
    document.addEventListener("input", note);
    return () => document.removeEventListener("input", note);
  }, []);

  const [ask, sheet] = useConfirm();

  /** False when the person kept the open form. */
  async function go(to: SettingsTab, section?: "mail-accounts" | "channels") {
    const next = section === "mail-accounts" ? "accounts" : to;
    if (next !== current) {
      if (((dirty.current && document.contains(dirty.current)) || root.current?.querySelector("[data-unsaved]")) && !await ask(LEAVE)) return false;
      dirty.current = null;
      try { history.pushState(history.state, "", settingsHash(next)); } catch { /* throttled: the tab still switches */ }
      setAsked(next);
    }
    if (section) requestAnimationFrame(() => root.current?.querySelector(`#${section}`)?.scrollIntoView?.({ block: "start" }));
    return true;
  }
  function onKey(e: KeyboardEvent) {
    const i = tabs.indexOf(current);
    const to = e.key === "ArrowRight" ? tabs[(i + 1) % tabs.length] : e.key === "ArrowLeft" ? tabs[(i - 1 + tabs.length) % tabs.length] : e.key === "Home" ? tabs[0] : e.key === "End" ? tabs[tabs.length - 1] : null;
    if (!to) return;
    e.preventDefault();
    void go(to).then(went => { if (went) requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`#settings-tab-${to}`)?.focus()); });
  }

  return <div className={s.viewport} ref={root}><div className={s.page}>
    <h1 className={s.sr}>Settings</h1>
    <div className={s.tabsScroll}><div className={`okx-tabs ${s.tabs}`} role="tablist" aria-label="Settings" onKeyDown={onKey}>
      {tabs.map(t => <button key={t} id={`settings-tab-${t}`} type="button" role="tab" className={`okx-tab ${s.tab}`} aria-selected={t === current} aria-controls="settings-panel"
        tabIndex={t === current ? 0 : -1} onClick={() => void go(t)}>{TITLES[t]}</button>)}
    </div></div>
    <div id="settings-panel" role="tabpanel" aria-labelledby={`settings-tab-${current}`} className={s.panel}>
      {current === "general" && <General saveProblem={saveProblem} />}
      {current === "accounts" && <MailAccountsSection ret={mailReturn} />}
      {current === "kubernetes" && <>
        <ClustersSection />
        {access && <AccountsSection />}
        <PinnedKindsSection kinds={kinds}/>
      </>}
      {current !== "general" && current !== "accounts" && current !== "kubernetes" && <AppSettings id={current} onOpenGeneral={sec => void go("general", sec)} />}
      {current === "monitoring" && access && <ChannelsSection />}
    </div>
    {sheet}
  </div></div>;
}
