import { lazy, Suspense, useEffect, useRef, useState } from "react";
import type { KindInfo } from "../../api/types";
import { useSignedIn } from "../../api/session";
import { useAnyGrant, useCan } from "../../api/useCan";
import { MENU, HUB_ONLY, JOINED, FIND_ALSO } from "./menu";
import { parseHash, settingsHash, SETTINGS_TABS, type HubSection, type SettingsTab } from "../../route";
import { useHubApps } from "../shell/hubApps";
import { useInstalled } from "../shell/installedApps";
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
import { AliveCard } from "./AliveCard";
import { OpenLinksCard } from "./OpenLinksCard";
import { BackupsCard } from "./BackupsCard";
import { ThemeSection } from "./ThemeSection";
import { AppSettingsEntry } from "../shell/AppEntry";
import { SettingsPage, SettingsSection } from "./page";
import { PageTabs } from "../../design/PageTabs";
import { SettingsFind } from "./SettingsFind";
import { useConfirm } from "../shell/ReviewSheet";
import s from "./SettingsView.module.css";

// Your account, people, tokens, sessions, sign-in and compliance: their own chunk, so the first load does not grow.
const AccessSettings = lazy(() => import("./access/AccessSettings"));

type Section = "pinned-kinds" | "this-browser" | HubSection;
type AppPage = (typeof SETTINGS_TABS)[number];

const isAppPage = (p: SettingsTab): p is AppPage => (SETTINGS_TABS as readonly string[]).includes(p);
/** A joined page's old address opens the page that holds it now. */
const canon = (p?: SettingsTab) => p && (JOINED[p] ?? p);
/** The page that holds a section: its own, unless listed. */
export const tabOf = (section?: Section): SettingsTab | undefined => canon(section === "pinned-kinds" ? "kubernetes" : section === "this-browser" ? "look" : section);
const LEAVE = { title: "Leave without saving?", text: "What you typed in the open form will be lost.", confirmLabel: "Leave", cancelLabel: "Stay", danger: true };

function Look({ saveProblem }: { saveProblem: string | null }) {
  const pinned = usePinnedKinds();
  const problem = saveProblem || pinned.saveProblem || pinned.loadProblem;
  return <>
    <ThemeSection />
    {/* Said only when something is wrong; when all is well there is nothing to read. */}
    {problem && <SettingsSection id="this-browser" title="This browser" hint="Tabs and pinned kinds are saved in this browser only, not shared with anyone.">
      {pinned.loadProblem && <div role="alert" className={s.problem}>{pinned.loadProblem} <button type="button" aria-label="Dismiss pinned kinds notice" onClick={pinned.dismissLoadProblem}>Dismiss</button></div>}
      <StorageSaveNotices workspaceProblem={saveProblem} className={s.problem}/>
    </SettingsSection>}
  </>;
}

/** An app's own settings from its image. A stopped app says so: no old values. */
function AppSettings({ id, onOpen }: { id: Exclude<AppPage, "kubernetes">; onOpen(section?: "mail-accounts" | "channels"): void }) {
  const hub = useHubApps();
  const anyRole = useAnyGrant(id);
  const app = hub.data?.apps.find(a => a.id === id);
  if (!app) return null;
  // The hub refuses the app's own files without a role on it: say that, not "did not load".
  if (!anyRole) return <p className={s.notice} role="status">No access to {app.title} yet. Ask an administrator to grant you a role on {app.title}.</p>;
  if (app.state !== "running") return <p className={s.notice} role="status">{app.state === "not_responding"
    ? `${app.title} is not responding. Start its container (for example docker compose start ${app.id}) and this page comes back.`
    : `${app.title} is not loaded. Update the hub image (see Apps and versions) and this page comes back.`}</p>;
  return <AppSettingsEntry app={app} render={Settings => {
    const Panel = Settings as React.ComponentType<{ onOpenGeneral(section?: "mail-accounts" | "channels"): void }>;
    return <Panel onOpenGeneral={onOpen} />;
  }} />;
}

/** Pages whose changes the server allows to an Admin only. */
const ADMIN_PAGES: SettingsTab[] = ["clusters", "cloud-accounts", "channels", "address", "apps"];

export function SettingsView({ kinds, saveProblem = null, section, tab, mailReturn }: {
  kinds: readonly KindInfo[] | undefined;
  saveProblem?: string | null;
  section?: Section;
  /** The page asked for; without one, the section's page, else the first you can see. */
  tab?: SettingsTab;
  /** What the provider's sign-in sent back in the address: `connected` (an account id) or `error` (a code). */
  mailReturn?: { connected?: string; error?: string };
}) {
  const root = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const hub = useHubApps();
  const inst = useInstalled();
  const user = useSignedIn();
  const access = useCan("omnikrux", "viewer");
  const auditor = useCan("omnikrux", "auditor");
  const admin = useCan("omnikrux", "admin");
  const emails = useCan("email", "viewer");
  const calendars = useCan("calendar", "viewer");
  // The address is the truth when it names a page: a link from another app renders this view before the shell has read it, so the props can be the page seen last.
  const [asked, setAsked] = useState<SettingsTab | undefined>(() => {
    const t = parseHash(location.hash);
    return (t && "app" in t && t.app === "settings" ? canon(t.settingsTab) ?? tabOf(t.section) : undefined) ?? canon(tab) ?? tabOf(section);
  });
  const dirty = useRef<Element | null>(null); // the open panel that has input in it
  const installed = hub.data?.apps.map(a => a.id);
  const shown = (p: SettingsTab) => {
    // Until the hub's list is known the asked-for app is trusted; after it, an app that is not installed has no page.
    if (isAppPage(p)) return installed ? installed.includes(p) : p === asked;
    if (p === "account") return !!user;
    if (p === "audit") return auditor;
    if (p === "mail-accounts") return access || emails || calendars; // the hub lists accounts to these only
    return access || !HUB_ONLY.includes(p);
  };
  // An app page is listed only to a person who has a role on that app; one asked for by address still shows its who-to-ask notice.
  const roleOn: Record<string, boolean> = { kubernetes: useAnyGrant("kubernetes"), monitoring: useAnyGrant("monitoring"), email: useAnyGrant("email"), calendar: useAnyGrant("calendar"), infra: useAnyGrant("infra"), assistant: useAnyGrant("assistant") };
  // A list no installed app reads is not listed either; its address still opens it.
  const listed = (p: SettingsTab) => shown(p) && (!isAppPage(p) || roleOn[p] !== false || p === asked) && (p === asked || inst.wants(p));
  const menu = MENU.map(([group, items]) => [group, items.filter(([id]) => listed(id))] as const).filter(([, items]) => items.length);
  const current = asked && shown(asked) ? asked : menu[0][1][0][0];
  const panel = useRef<HTMLDivElement>(null);
  const locked = ADMIN_PAGES.includes(current) && !admin;
  // The server refuses changes without Admin, so turn those controls off; buttons marked data-reads only read and stay on.
  useEffect(() => {
    const box = panel.current;
    if (!box || !locked) return;
    const lock = () => box.querySelectorAll<HTMLElement>("button:not([data-reads]), input, select, textarea").forEach(e => { if (!(e as HTMLButtonElement).disabled) (e as HTMLButtonElement).disabled = true; });
    lock();
    const watch = new MutationObserver(lock);
    watch.observe(box, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled"] });
    return () => watch.disconnect();
  }, [locked, current]);
  // A link to a page your roles hide says so, not just shows another page. The address stays as typed, so it still says so after a remount.
  const refused = asked && !shown(asked) && !isAppPage(asked) ? MENU.flatMap(([, items]) => items).find(([id]) => id === asked)?.[1] : undefined;
  // An address with a page name nobody knows says so and keeps the address, so a second mount (or a reload) still says it; the next page you pick replaces it.
  const unknown = () => { const t = parseHash(location.hash); return t && "app" in t ? t.missing : undefined; };
  const [missing, setMissing] = useState<string | undefined>(unknown);

  // A reload or a link lands with the shell's own address; this page's address replaces it.
  useEffect(() => {
    if ((!tab && !section) || refused) return;
    try { if (location.hash !== settingsHash(current)) history.replaceState(history.state, "", settingsHash(current)); } catch { /* throttled: the old address stays */ }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // Once the hub's list shows the asked-for app is not installed, the address names the page shown instead.
  useEffect(() => {
    if (!installed || !asked || current === asked || !isAppPage(asked)) return;
    try { if (location.hash !== settingsHash(current)) history.replaceState(history.state, "", settingsHash(current)); } catch { /* throttled: the old address stays */ }
  }, [installed, current, asked]);
  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 0;
  }, [current]);
  useEffect(() => { if (tab) setAsked(canon(tab)); }, [tab]);
  useEffect(() => { if (section) setAsked(tabOf(section)); }, [section]);
  // Back, Forward and links between pages: the address is the truth.
  useEffect(() => {
    const onPop = () => { setMissing(unknown()); const t = parseHash(location.hash); if (t && "app" in t && t.app === "settings") setAsked(canon(t.settingsTab) ?? tabOf(t.section)); };
    // hashchange too: a link to the section already asked for changes no prop, so only the address says so.
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", onPop);
    return () => { window.removeEventListener("popstate", onPop); window.removeEventListener("hashchange", onPop); };
  }, []);
  // shortcut: "typed in a form" is any edit made inside an open panel, and the Back button is not guarded; a form-by-form check is not worth it yet.
  useEffect(() => {
    const note = (e: Event) => { const d = (e.target as Element | null)?.closest?.('[role="dialog"]'); if (d) dirty.current = d; };
    document.addEventListener("input", note);
    return () => document.removeEventListener("input", note);
  }, []);

  const [ask, sheet] = useConfirm();

  async function go(to?: SettingsTab) {
    if (!to || to === current) return;
    if (((dirty.current && document.contains(dirty.current)) || root.current?.querySelector("[data-unsaved]")) && !await ask(LEAVE)) return;
    dirty.current = null;
    setMissing(undefined);
    try { history.pushState(history.state, "", settingsHash(to)); } catch { /* throttled: the page still switches */ }
    setAsked(to);
  }

  return <div className={s.app}>
    <h1 className={s.sr}>Settings</h1>
    <div className={s.body} ref={root}>
    <button type="button" className={s.skipForm} onClick={() => scroller.current?.querySelector<HTMLElement>("input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])")?.focus()}>Skip to the form</button>
    <PageTabs label="Settings sections" current={current} onGo={(id, e) => { e.preventDefault(); void go(id as SettingsTab); }}
      groups={menu.map(([name, items]) => ({ name, pages: items.map(([id, label]) => ({ id, label, href: settingsHash(id) })) }))}
      tools={<SettingsFind pages={menu.flatMap(([group, items]) => items.map(([id, label]) => ({ id, label, group, also: FIND_ALSO[id] })))} onOpen={id => void go(id as SettingsTab)} />} />
    <div className={`${s.island} ${s.panelIsland}`} ref={scroller}><div className={s.page}>
    <div className={s.panel}>
      {refused && <p className={s.notice} role="status">Your roles do not open {refused}. Ask an administrator.</p>}
      {missing && !refused && <p className={s.notice} role="status">{`There is no settings page called "${missing}".`}</p>}
      {(current === "account" || current === "people" || current === "tokens" || current === "sign-in" || current === "compliance")
        && <Suspense fallback={null}><AccessSettings page={current} /></Suspense>}
      {current === "look" && <Look saveProblem={saveProblem} />}
      {locked && <p className={s.notice} role="status">You can look at this page. Changing it needs Admin on OmniKrux: ask an administrator.</p>}
      <div key={locked ? "locked" : "open"} ref={panel} className={s.readOnly}>
      {current === "clusters" && <ClustersSection />}
      {current === "cloud-accounts" && <AccountsSection />}
      {current === "mail-accounts" && <MailAccountsSection ret={mailReturn} />}
      {current === "channels" && <ChannelsSection><AliveCard /></ChannelsSection>}
      {current === "address" && <SettingsPage title="Address and secret key" hint="Where this OmniKrux lives and what protects its stored credentials."><AddressSection /><OpenLinksCard /><EncryptionSection /><BackupsCard /></SettingsPage>}
      {current === "audit" && <AuditLogSection />}
      {current === "apps" && <AppsSection />}
      </div>
      {current === "kubernetes" && <PinnedKindsSection kinds={kinds}/>}
      {isAppPage(current) && current !== "kubernetes" && <AppSettings id={current} onOpen={go} />}
    </div>
    </div></div>
    </div>
    {sheet}
  </div>;
}
