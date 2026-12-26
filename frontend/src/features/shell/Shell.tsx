import { markRow } from "./markRow";
import { lazy, Suspense, useCallback, useEffect, useEffectEvent, useMemo, useRef, useState, type ComponentProps, type ComponentType } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { clusterLifecycle } from "../../api/clusterLifecycle";
import { useClusters } from "../../api/useClusters";
import { failure } from "../../api/http";
import { useKinds } from "../../api/useKinds";
import { ActionsProvider } from "../actions/ActionsProvider";
import { ViewBoundary } from "./lazyView";
import { focusTableRow } from "../chrome/pageKeys";
import { useKeyboardUsed, useKeyboardZone } from "../chrome/useKeyboardZone";
import { ShortcutBar } from "../chrome/ShortcutBar";
import { isEditable, pageKey, pressed } from "../chrome/shortcuts";
import { TopBar, type ScopeCluster } from "../chrome/TopBar";
import { Dock, type DockHandle } from "../dock/Dock";
import { useDock } from "../dock/useDock";
import type { KubernetesTabProps } from "../kubernetes/KubernetesTab";
import { usePaletteKeys, type PaletteMode } from "../palette/usePaletteKeys";
import { parseHash, settingsHash, type SettingsTab } from "../../route";
import { ForwardsMenu } from "../portforward/ForwardsMenu";
import { forgetClusterForwards, usePortForwards } from "../portforward/usePortForwards";
import { StorageSaveNotices } from "../settings/StorageSaveNotices";
import { APPS, appForKey } from "./apps";
import { useMonitoringNav, usePaneNav, useWorkspaceNav, type WorkspaceNav } from "./browserHistory";
import { AppHost } from "./AppHost";
import { AppStop } from "./AppStop";
import { useMe } from "../../api/session";
import { anyGrant, canDo, useAnyGrant, useCan } from "../../api/useCan";
import { HUB_ONLY, wantsPage } from "../settings/pages";
import { usePeople } from "../settings/access/data";
import { useHubApps, type HubApp } from "./hubApps";
import { getTermWin, setTermWin, toggleTerminal, usePhone, useTermWin } from "./terminalWin";
import { Rail } from "./Rail";
import { askNewYaml, ShellBridge, type PaletteTarget } from "./ShellBridge";
import { useWorkspace } from "./storage";
import { tabLabel } from "./tabLabel";
import { kindView, type AppId, type KubeView, type Tab } from "./workspace";
import { WorkspaceTabs } from "./WorkspaceTabs";
import type { MonitoringAppProps } from "../../monitoring/MonitoringApp";
import { APP_UNRESPONSIVE } from "../../api/http";
import { monitoringLeaveHeld, type MonitoringTabAction } from "../../monitoring/shell/tabState";
import s from "./Shell.module.css";
import dockStyles from "../dock/Dock.module.css";

type SettingsTarget = { section?: ComponentProps<typeof SettingsView>["section"]; tab?: SettingsTab; mailReturn?: { connected?: string; error?: string } };

interface PaneProps extends Omit<KubernetesTabProps, "nav" | "paneActive"> {
  Entry: ComponentType<KubernetesTabProps>;
  tab: Tab<KubeView>;
  title: string;
  history: WorkspaceNav;
  active: boolean;
  split: boolean;
  onFocusPane(id: string): void;
  zoneActive: boolean;
  reportScope(id: string, scope: ScopeCluster[] | null): void;
  reportTarget(id: string, target: PaletteTarget | null): void;
}

function KubePane({ Entry, tab, title, history, active, split, zoneActive, onFocusPane, reportScope, reportTarget, ...props }: PaneProps) {
  const nav = usePaneNav(history, tab);
  const id = tab.id;
  const bridge = useMemo(() => ({
    setScope: (value: ScopeCluster[] | null) => reportScope(id, value),
    setPaletteTarget: (value: PaletteTarget | null) => reportTarget(id, value),
  }), [id, reportScope, reportTarget]);
  const activate = () => { if (!active) onFocusPane(id); };
  return (
    <section
      className={s.pane}
      aria-label={split ? title : undefined}
      data-active-pane={active}
      data-keyboard-zone={zoneActive ? "table" : undefined}
      tabIndex={-1}
      onFocusCapture={activate}
      onPointerDownCapture={activate}
      onContextMenuCapture={activate}
    >
      {split && <div className={s.paneTitle}>{title}</div>}
      <ShellBridge.Provider value={bridge}>
        <Entry {...props} nav={nav} paneActive={active} />
      </ShellBridge.Provider>
    </section>
  );
}

// The bell loads after the first paint, so the startup bundle does not carry it.
/** Apps that draw their own islands on the floor. The shell gives every other app one island (Settings, Email, Calendar, Cloud, Compliance and Security all do now). */
const OWN_ISLANDS: ReadonlySet<AppId> = new Set<AppId>(["email", "calendar", "infra", "compliance", "secops", "agents", "assistant", "settings"]);
const loadPalette = () => import("../palette/CommandPalette");
// Fetched once the shell is up, so the first Ctrl K finds it ready and keeps the letters typed at once.
const CommandPalette = lazy(() => loadPalette().then(m => ({ default: m.CommandPalette })));
const AllShortcuts = lazy(() => import("../chrome/AllShortcuts").then(m => ({ default: m.AllShortcuts })));
const AccountMenu = lazy(() => import("../chrome/AccountMenu").then(m => ({ default: m.AccountMenu })));
const NoticeBell = lazy(() => import("./NoticeBell").then(m => ({ default: m.NoticeBell })));
// The pill and the window load after the first paint: the startup bundle holds only the stores, the hook and the key.
// Alt+A and the palette tell the pill by event, so the stores load with it and not at startup.
const askAssistant = (what: "toggle" | "open") => window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: what }));
const Assistant = lazy(() => import("../../assistant/Launcher"));
const TerminalWindow = lazy(() => import("./TerminalLauncher"));
const AuditView = lazy(() => import("../audit/AuditView").then(m => ({ default: m.AuditView })));
const IncidentsPage = lazy(() => import("../today/IncidentsPage").then(m => ({ default: m.IncidentsPage })));
const ChangesView = lazy(() => import("../changes/ChangesView").then(m => ({ default: m.ChangesView })));
const TodayView = lazy(() => import("../today/TodayView").then(m => ({ default: m.TodayView })));
const SettingsView = lazy(() => import("../settings/SettingsView").then(m => ({ default: m.SettingsView })));
/** In Monitoring, Ctrl K and the top bar's box go to its Find (MonitoringApp listens; the same literal there). */
const findInMonitoring = () => window.dispatchEvent(new Event("omnikrux:monitoring-find"));
const MONITORING_FIND_BOX = { hint: "projects, dashboards, sources…", label: "Find in Monitoring", prompt: "/", keys: "/ Control+K" };

// Three "not responding" answers inside 30 s blank an app; fewer show a strip for 8 s.
const HITS_WINDOW = 30_000;
export function Shell() {
  const client = useQueryClient();
  const { ws, dispatch, loadProblem, saveProblem, dismissLoadProblem } = useWorkspace();
  const { tabs, active: activeId, closed } = ws.kubernetes;
  const active = tabs.find((t) => t.id === activeId)!;
  const hub = useHubApps();
  // The rail follows the hub's list. The saved app stays saved: when it is not installed the shell shows
  // another one, and the saved tabs come back if it is installed again.
  // A Member of Compliance with no other role has only that app.
  const grants = useMe().data?.grants;
  const memberOnly = !!grants?.length && grants.every(g => g.role === "member");
  const hubApps = memberOnly ? hub.data?.apps.filter(a => a.id === "compliance") : hub.data?.apps;
  const appById = (id: string): HubApp | undefined => hubApps?.find(a => a.id === id);
  // The rail, the phone bar and Ctrl K list only the apps the person has a role on (the server checks anyway).
  const railApps = hubApps?.filter(a => !grants || anyGrant(grants, a.id));
  const listedApp = (id: string) => railApps?.some(a => a.id === id) ?? false;
  // The first running app, in rail order, that the person has a role on.
  const fallback = APPS.find((a) => railApps?.some((h) => h.id === a.id && h.state === "running"))?.id;
  const known = ["today", "audit", "settings", "incidents", "changes"].includes(ws.app) || !hubApps || !!appById(ws.app);
  // An address typed for an app that is not installed says so; a saved app that is gone still falls back quietly,
  // and so does an address the shell wrote itself (its history entry carries no `linked`).
  const typed = window.history.state?.omnikrux === undefined || window.history.state.linked;
  const missingApp = !memberOnly && !known && typed && location.hash.startsWith(`#/${ws.app}`) ? ws.app : undefined;
  const current: AppId = missingApp ?? (memberOnly ? (ws.app === "settings" ? ws.app : "compliance") : known ? ws.app : fallback ?? "today");
  const history = useWorkspaceNav(ws, dispatch, current);
  const nav = usePaneNav(history, active, false);
  const monitoringTab = ws.monitoring.tabs.find((t) => t.id === ws.monitoring.active)!;
  const monitoringNav = useMonitoringNav(history, monitoringTab);
  const [palette, setPalette] = useState<PaletteMode | null>(null);
  const clusters = useClusters(ws.app === "kubernetes" || palette !== null).data ?? [];
  const isAdmin = useCan("omnikrux", "admin");
  const termWin = useTermWin(), phoneTerm = usePhone();
  const ids = hub.data?.apps.map(a => a.id);
  const kindsQuery = useKinds(ws.app === "kubernetes", !!ids?.includes("kubernetes"));
  const kinds = kindsQuery.data?.kinds;
  const kindsError = kinds === undefined && kindsQuery.isError ? failure(kindsQuery.error, "retry") : null;
  const slowClusters = clusters.filter(c => kindsQuery.data?.clusters[c.id]?.state === "loading").map(c => c.name);
  const dock = useDock(clusters);
  const zone = useKeyboardZone();
  const keysUsed = useKeyboardUsed();
  // A provider's sign-in lands on #/settings/<section>?connected= or ?error=; read once, before the hash is rewritten.
  const [settingsTarget, setSettingsTarget] = useState<SettingsTarget | undefined>(() => {
    const t = parseHash(location.hash);
    if (t && "app" in t && t.settingsTab) return { tab: t.settingsTab };
    return t && "app" in t && t.section ? { section: t.section, mailReturn: { connected: t.query?.connected, error: t.query?.error } } : undefined;
  });
  const settingsSection = settingsTarget?.section;
  const [, redraw] = useState(0);
  // A Settings address typed or followed from elsewhere (Back too) names its tab; the target read once above would be stale.
  useEffect(() => {
    const onLink = () => {
      // The "not installed" page is read from the address, so a followed link redraws even when the saved app stays.
      redraw((n) => n + 1);
      const t = parseHash(location.hash);
      if (!t || !("app" in t) || t.app !== "settings") return;
      setSettingsTarget(t.settingsTab ? { tab: t.settingsTab } : t.section ? { section: t.section, mailReturn: { connected: t.query?.connected, error: t.query?.error } } : undefined);
    };
    window.addEventListener("popstate", onLink);
    window.addEventListener("hashchange", onLink);
    return () => { window.removeEventListener("popstate", onLink); window.removeEventListener("hashchange", onLink); };
  }, []);
  const [scope, setScope] = useState<{ id: string; value: ScopeCluster[] } | null>(null);
  const [target, setTarget] = useState<{ id: string; value: PaletteTarget } | null>(null);
  const [help, setHelp] = useState(false);
  const [forwardsAsk, setForwardsAsk] = useState(0);
  const forwards = usePortForwards(ws.app === "kubernetes").query.data?.length ?? 0;
  const main = useRef<HTMLElement>(null);
  const dockRef = useRef<DockHandle>(null);
  // The tab says where you are, so several OmniKrux tabs can be told apart.
  const titleOf = (id: string) => APPS.find((a) => a.id === id)?.title;
  const pageTitle = titleOf(current);
  useEffect(() => { document.title = (pageTitle ? pageTitle + " · " : "") + "OmniKrux"; }, [pageTitle]);
  // Choosing Agent terminal while it is a window: the page shows the terminal itself and the window goes away.
  useEffect(() => { if (current === "agents" && getTermWin().where === "window") setTermWin({ where: "page" }); }, [current]);
  // The window was closed or made a pill while the page is open: the page shows the terminal itself, with no "open as a window" box left.
  useEffect(() => { if (current === "agents" && termWin.where === "window" && (termWin.mode === "closed" || termWin.mode === "min")) setTermWin({ where: "page" }); }, [current, termWin.where, termWin.mode]);
  const kube = current === "kubernetes" && !missingApp;
  const monitoring = current === "monitoring" && !missingApp;
  const email = current === "email" && !missingApp;
  const calendar = current === "calendar" && !missingApp;
  const anyRole = useAnyGrant(current);
  // The hub refuses an app's files to anyone without a grant on it. Audit and Settings are the shell's own.
  const noAccess = current !== "today" && current !== "audit" && current !== "settings" && current !== "incidents" && current !== "changes" && !anyRole;
  // Cloud, Compliance and Security take no props from the shell.
  const infra = current === "infra" || current === "compliance" || current === "secops" || current === "agents" || current === "assistant";
  // The times each app answered "app not responding" lately. One answer keeps the page and shows a strip while the
  // hub list is read again (it blanks the page itself when the app really is down); three in 30 s blank it here.
  const [forcedDown, setForcedDown] = useState<ReadonlyMap<string, readonly number[]>>(new Map());
  useEffect(() => {
    const onDown = (e: Event) => {
      const title = (e as CustomEvent<string>).detail;
      const id = hubApps?.find(a => a.title === title)?.id;
      if (!id) return;
      const now = Date.now();
      // A page's burst of failed calls is one hit: answers within a second of the last do not count.
      setForcedDown(old => { const h = (old.get(id) ?? []).filter(t => now - t < HITS_WINDOW); return now - h.at(-1)! < 1000 /* NaN when there is none */ ? old : new Map(old).set(id, [...h, now]); });
      void hub.refetch(); // the query client keeps refetch stable
    };
    window.addEventListener(APP_UNRESPONSIVE, onDown);
    return () => window.removeEventListener(APP_UNRESPONSIVE, onDown);
  }, [hubApps]);
  const hits = forcedDown.get(current)?.filter(t => Date.now() - t < HITS_WINDOW) ?? [];
  // The strip hides itself after 8 s (a CSS animation, started again by each new answer through its key).
  const reconnecting = hits.length > 0 && hits.length < 3;
  const retryApp = useCallback((id: string) => {
    setForcedDown(old => { const next = new Map(old); next.delete(id); return next; });
    void hub.refetch();
  }, [hub]);
  // Outside Kubernetes no view holds a watch. Dock sessions and forwards still learn of a removed
  // cluster from clusterLifecycle: the registry poll (useClusters, every 15 s, Kubernetes only: elsewhere the list is read again
  // when a view mounts) and removals made here; the server closes the removed cluster's sockets itself.
  useEffect(() => { loadPalette().catch(() => undefined); }, []);
  useEffect(() => clusterLifecycle(client).subscribe(id => void forgetClusterForwards(client, id)), [client]);
  const activeScope = kube && scope?.id === activeId ? scope.value : [];
  const activeTarget = kube && target?.id === activeId ? target.value : null;
  const kind = kube && nav.view.page === "kind" ? nav.view.kind : undefined;
  const dockShown = kube && !noAccess && active.view.page !== "home";
  const keyBar = (kind && !noAccess) || zone === "logs" || zone === "shell";
  // The assistant's chip shows the app and page; Kubernetes' page is read here, the other apps say theirs with useAssistantContext.
  const page = kube ? tabLabel(active.view, { clusters, kinds }) : undefined;
  const visible = ws.split ? ws.split.map((id) => tabs.find((tab) => tab.id === id)!) : [active];

  const reportScope = useCallback((id: string, value: ScopeCluster[] | null) => {
    setScope((old) => value ? { id, value } : old?.id === id ? null : old);
  }, []);
  const reportTarget = useCallback((id: string, value: PaletteTarget | null) => {
    setTarget((old) => value ? { id, value } : old?.id === id ? null : old);
  }, []);

  const focusView = useCallback((stepped = false) => {
    const before = document.activeElement;
    if (isEditable(before)) return;
    requestAnimationFrame(() => {
      const target = document.activeElement;
      // A pane may claim focus as it mounts. Fall back when the prior target was removed, and after
      // Back or Forward when a field claimed it: the next Alt+Left or Alt+Right must still work.
      if (target === before || target === document.body || (stepped && isEditable(target))) main.current?.focus({ preventScroll: true });
    });
  }, []);
  // A page load starts like an app switch: the keyboard goes to the workspace unless a
  // pane claimed it while mounting (a heading, a landing), never staying on <body>.
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const active = document.activeElement;
      if (active === null || active === document.body) main.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, []);
  const switchApp = useCallback((app: AppId) => {
    setSettingsTarget(undefined);
    dispatch({ type: "switchApp", app });
    focusView();
  }, [dispatch, focusView]);
  const focusPane = useCallback((id: string) => dispatch({ type: "activateTab", id }), [dispatch]);
  const activateTab = (id: string) => { focusPane(id); focusView(); };
  const newTab = () => {
    dispatch({ type: "newTab" });
    dispatch({ type: "switchApp", app: "kubernetes" });
    focusView();
  };
  const closeTab = (id = activeId) => {
    dispatch({ type: "closeTab", id });
    if (id === activeId) focusView();
  };
  // Alt+W, the tab strip's close buttons and the app's own tab actions: a way out of a page asks
  // the app's leave check first, and a held action changes nothing (returns true).
  const dispatchMonitoring = useCallback((action: MonitoringTabAction): boolean => {
    if (monitoringLeaveHeld(action)) return true;
    dispatch({ type: "monitoring", action });
    return false;
  }, [dispatch]);
  // `section` is optional; anything else (a click event handed straight in) is ignored.
  const openSettings = useCallback((section?: "mail-accounts" | "channels") => {
    switchApp("settings");
    if (section === "mail-accounts" || section === "channels") setSettingsTarget({ section });
  }, [switchApp]);
  const openKubernetes = useCallback(() => switchApp("kubernetes"), [switchApp]);
  const monitoringProps: MonitoringAppProps = {
    tabs: ws.monitoring, nav: monitoringNav, dispatchTabs: dispatchMonitoring, onOpenSettings: () => openAppSettings("clusters"), onOpenKubernetes: openKubernetes,
  };
  // An app's Settings tab has its own address, written first so the shell keeps it.
  const openAppSettings = useCallback((id: SettingsTab) => {
    try { window.history.pushState(window.history.state, "", settingsHash(id)); } catch { /* throttled: the tab still opens */ }
    switchApp("settings");
    setSettingsTarget({ tab: id });
  }, [switchApp]);
  const editPinned = useCallback(() => { openAppSettings("kubernetes"); setSettingsTarget({ section: "pinned-kinds" }); }, [openAppSettings]);
  const openView = useCallback((view: KubeView, split?: boolean) => {
    dispatch({ type: "newTab", view, split });
    focusView();
  }, [dispatch, focusView]);
  const splitTab = (id: string) => { dispatch({ type: "splitTab", id }); focusView(); };
  const closeSplit = () => { dispatch({ type: "closeSplit" }); focusView(); };
  const onKind = (key: string) => {
    if (activeTarget) activeTarget.onKind(key);
    else {
      dispatch({ type: "switchApp", app: "kubernetes" });
      nav.navigate((v) => kindView(v, key), "push");
      focusView();
    }
  };
  /**
   * Back from the dock to the selected row, else `<main>`. A key press (`now`) lands in this tick, so
   * nothing can take the focus first; a removal waits a frame and yields to whatever claimed it.
   */
  const focusWorkspaceFromDock = useCallback((opts?: { now?: boolean }) => {
    const land = () => {
      if (document.querySelector('[aria-modal="true"]')) return;
      const pane = main.current?.querySelector<HTMLElement>('[data-active-pane="true"]');
      if (pane && focusTableRow(pane, { selectedOnly: true, revealSelected: opts?.now })) return;
      main.current?.focus({ preventScroll: true });
    };
    if (opts?.now) {
      land();
      return;
    }
    const origin = document.activeElement;
    requestAnimationFrame(() => {
      const focused = document.activeElement;
      if (focused !== origin && focused !== document.body) return;
      land();
    });
  }, []);

  const focusAfterPalette = () => {
    const pane = main.current?.querySelector<HTMLElement>('[data-active-pane="true"]');
    if (pane && kube) {
      if (nav.view.page === "home") {
        const search = pane.querySelector<HTMLInputElement>('[aria-label="Search Kubernetes"]');
        if (search) { search.focus(); return; }
      } else {
        if (focusTableRow(pane)) return;
        const tab = pane.querySelector<HTMLElement>('[aria-label="Kinds"] [role="tab"][aria-selected="true"]');
        if (tab) { tab.focus(); return; }
      }
    }
    main.current?.focus({ preventScroll: true });
  };

  // In Monitoring, Ctrl K is its Find and ":" (kinds) does nothing.
  // Email, Calendar, Cloud, Compliance and Security have no kinds: their palette only goes places.
  const APP_PAGES: SettingsTab[] = ["kubernetes", "monitoring", "email", "calendar", "infra", "assistant"];
  const placesOnly = !kube && !monitoring; // Today, Audit and Settings have no kinds either
  const canAudit = !grants || canDo(grants, "omnikrux", "auditor");
  const canSeePeople = !!grants && canDo(grants, "omnikrux", "viewer");
  const people = usePeople(palette !== null && canSeePeople).data?.users;
  const pageOk = (tab: string) => (tab !== "audit" || canAudit) && (!HUB_ONLY.includes(tab as SettingsTab) || canSeePeople) && (!APP_PAGES.includes(tab as SettingsTab) || listedApp(tab)) && wantsPage(tab, ids);
  const places = [
    { id: "today", label: "Go to Today", keywords: ["today", "home", "overview"], run: () => switchApp("today") },
    ...(listedApp("assistant") ? [{ id: "assistant", label: "Ask the OmniKrux assistant about this", keywords: ["assistant", "ask"], run: () => askAssistant("open") }] : []),
    ...(people ?? []).filter((p) => p.kind !== "break_glass").map((p) => ({ id: `person:${p.id}`, group: "People", label: p.name, keywords: [p.name, p.email ?? "", "person", "people"], run: () => { location.hash = settingsHash("people"); markRow(p.name); } })),
    ...APPS.filter((a) => listedApp(a.id)).map((a) => ({ id: a.id, label: `Go to ${a.title}`, keywords: [a.title, a.id, "app"], run: () => switchApp(a.id) })),
    ...(appById("kubernetes") ? clusters.map((c) => ({ id: `cluster:${c.id}`, label: `Pods on ${c.name}`, keywords: [c.name, "cluster"],
      run: () => { switchApp("kubernetes"); nav.navigate((v) => kindView(v, "pods", [c.id]), "push"); } })) : []),
    ...(appById("kubernetes") ? [{ id: "usage", label: "Requested against used", keywords: ["usage", "requests", "limits", "cpu", "memory"], run: () => { switchApp("kubernetes"); nav.navigate(() => ({ page: "usage" }), "push"); } }] : []),
  ];
  usePaletteKeys((mode) => {
    if (noAccess || (placesOnly && mode === "kinds")) return;
    if (!monitoring) setPalette(mode);
    else if (mode === "all") findInMonitoring();
  });
  const onKey = useEffectEvent((e: KeyboardEvent) => {
    // Monitoring's tab keys work from its search box too (it is focused on a new Home tab).
    const tabKey = monitoring && (["newTab", "closeTab", "nextTab", "previousTab"] as const).some((id) => pressed(id, e));
    const app = appForKey(e);
    // Ctrl and the backquote key reach the agent terminal from anywhere, a terminal's own keyboard included.
    if (isAdmin && appById("agents") && !phoneTerm && !e.shiftKey && pressed("terminal", e)) { e.preventDefault(); toggleTerminal(); return; }
    // The app keys work from an input too (Monitoring's search box holds focus on a new Home tab), but
    // not when the key types a character, as Mac Option+digit does. Editors keep every key.
    if (!pageKey(e, tabKey || (app !== undefined && /^\d$/.test(e.key) && (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement)))) return;
    if (app) { if (app === "today" || app === "audit" || app === "settings" || appById(app)) { e.preventDefault(); switchApp(app); } return; }
    if (pressed("assistant", e)) { e.preventDefault(); askAssistant("toggle"); return; }
    if (pressed("help", e)) { e.preventDefault(); setHelp(true); return; }
    if (noAccess) return;
    // Alt+Down: into the logs, from any app (the dock is shared). Held, it moves in once.
    if (pressed("enterLogs", e)) { e.preventDefault(); if (!e.repeat && !(kube && active.view.page === "home")) dockRef.current?.enter(); return; }
    if (monitoring) {
      // Monitoring's own tabs while it is shown; the Kubernetes tabs stay as they are.
      // A held key leaves the keyboard where it is: the app's leave dialog takes it.
      let held: boolean;
      const stepped = pressed("back", e) || pressed("forward", e);
      if (pressed("newTab", e)) held = dispatchMonitoring({ type: "newTab" });
      else if (pressed("closeTab", e)) held = dispatchMonitoring({ type: "closeTab", id: ws.monitoring.active });
      else if (pressed("nextTab", e)) held = dispatchMonitoring({ type: "nextTab" });
      else if (pressed("previousTab", e)) held = dispatchMonitoring({ type: "previousTab" });
      else if (pressed("back", e)) held = history.stepMonitoring(ws.monitoring.active, "back");
      else if (pressed("forward", e)) held = history.stepMonitoring(ws.monitoring.active, "forward");
      else return;
      e.preventDefault();
      if (!held) focusView(stepped);
      return;
    }
    if (!kube) return;
    if (pressed("newTab", e)) newTab();
    else if (pressed("closeTab", e)) closeTab();
    else if (pressed("nextTab", e) || pressed("previousTab", e)) {
      dispatch({ type: pressed("nextTab", e) ? "nextTab" : "previousTab" });
      focusView();
    } else if (pressed("back", e)) nav.back();
    else if (pressed("forward", e)) nav.forward();
    else return;
    e.preventDefault();
  });
  useEffect(() => {
    const handle = (e: KeyboardEvent) => onKey(e);
    document.addEventListener("keydown", handle);
    return () => document.removeEventListener("keydown", handle);
  }, []);

  return (
    <ActionsProvider>
      <div className={s.shell}>
        {/* A button, not a link: the address is the router's. */}
        <button type="button" className={s.skip} onClick={() => main.current?.focus()}>Skip to main content</button>
        <Rail app={current} apps={railApps} onSelect={switchApp} audit={canAudit} assistant={listedApp("assistant")} />
        <div className={s.content}>
          <TopBar appName={pageTitle} crumb={kube && active.view.page !== "home" ? page : undefined} clusters={activeScope}
            nav={kube ? nav : monitoring ? monitoringNav : undefined} bell={<Suspense fallback={null}><NoticeBell /></Suspense>} account={<Suspense><AccountMenu /></Suspense>} forwards={ids?.includes("kubernetes") ? <ForwardsMenu openRequest={forwardsAsk} poll={ws.app === "kubernetes"} /> : undefined}
            onAppSettings={!noAccess && !missingApp && (kube || monitoring || email || calendar || current === "infra") ? () => openAppSettings(current as SettingsTab) : undefined}
            onHelp={() => setHelp(true)}
            onPalette={noAccess ? undefined : monitoring ? findInMonitoring : () => setPalette("all")} {...(monitoring && !noAccess && MONITORING_FIND_BOX)} {...(noAccess && { hint: "" })} {...(!kube && !monitoring && !noAccess && { hint: "search OmniKrux…", prompt: "" })} />
          <div className={s.island} data-assistant-bounds data-bare={OWN_ISLANDS.has(current) || undefined}>
          {kube && !noAccess && <WorkspaceTabs app={current} tabs={tabs} active={activeId} clusters={clusters} kinds={kinds}
            onActivate={activateTab} onClose={closeTab} onNew={newTab} onEditPinned={editPinned} onSplit={splitTab}
            onOpenSplit={view => openView(view, true)} split={ws.split} />}
          {current !== "settings" && <StorageSaveNotices workspaceProblem={saveProblem} className={s.saveProblem} />}
          <main ref={main} className={s.main} tabIndex={-1} data-page-keys data-docked={(dockShown && dock.state.sessions.length > 0) || undefined} data-keys={keyBar || undefined} data-flush={current === "assistant" || undefined}>
            {reconnecting && <p key={hits.at(-1)} className={s.reconnecting} role="status">Reconnecting…</p>}
            {missingApp ? <AppStop title={`${titleOf(missingApp)} is not installed`} text={isAdmin ? "Install it from Apps and versions." : "Ask an administrator to install it."}>
                {isAdmin && <a className="okx-btn" href="#/settings/apps">Open Apps and versions</a>}</AppStop>
            : kube || monitoring || email || calendar || infra ? (
              !hubApps || !appById(current) ? (
                hub.isError ? <AppStop title="The hub is not answering" text="OmniKrux could not read its list of apps. Check that the hub is running, then try again." onRetry={() => void hub.refetch()} />
                  : <p className={dockStyles.hint} role="status">Loading the apps…</p>
              ) : noAccess ? <AppStop title={`No access to ${appById(current)!.title} yet`} text={`Ask an administrator to grant you a role on ${appById(current)!.title}.`} />
                : (
                <AppHost app={appById(current)!} hubVersion={hub.data!.hub.version} down={hits.length >= 3}
                  onRetry={() => retryApp(current)} onSettings={() => openAppSettings("apps")}
                  render={(Entry) => kube ? (
                    <>
                      {ws.split && <div className={s.splitTools}><button type="button" onClick={closeSplit}>Close split</button></div>}
                      <div className={ws.split ? s.split : s.single}>
                        {visible.map((tab) => (
                          <KubePane key={tab.id} Entry={Entry as ComponentType<KubernetesTabProps>} tab={tab} title={tabLabel(tab.view, { clusters, kinds })} history={history}
                            active={tab.id === activeId} zoneActive={keysUsed && zone === "table" && tab.id === activeId && tab.view.page === "kind"} split={ws.split !== undefined} onFocusPane={focusPane}
                            reportScope={reportScope} reportTarget={reportTarget}
                            dock={dock} closed={closed} onReopen={(index) => dispatch({ type: "reopenClosed", index })}
                            loadProblem={loadProblem} onDismissLoadProblem={dismissLoadProblem} onEditPinned={editPinned} onOpenView={openView} />
                        ))}
                      </div>
                    </>
                  ) : infra ? (() => { const Infra = Entry as ComponentType<Record<string, unknown>>; return <Infra {...(current === "agents" && { place: "page", where: phoneTerm ? "page" : termWin.where, canWindow: !phoneTerm, onWhere: (where: "page" | "window") => setTermWin({ where, mode: "normal" }), onShow: () => setTermWin({ mode: "normal" }) })} />; })() : calendar ? (() => { const Calendar = Entry as ComponentType<{ onOpenSettings(section?: "mail-accounts" | "channels"): void }>; return <Calendar onOpenSettings={openSettings} />; })() : monitoring ? (() => { const Monitoring = Entry as ComponentType<MonitoringAppProps>; return <Monitoring {...monitoringProps} />; })() : (() => { const Email = Entry as ComponentType<{ onOpenSettings(section?: string): void; onOpenAppSettings(): void }>; return <Email onOpenSettings={openSettings} onOpenAppSettings={() => openAppSettings("email")} />; })()} />
              )
            ) : current === "today" ? (
              <ViewBoundary key="today" label="Today">
                <TodayView />
              </ViewBoundary>
            ) : current === "incidents" ? (
              <ViewBoundary key="incidents" label="incidents">
                <IncidentsPage />
              </ViewBoundary>
            ) : current === "changes" ? (
              <ViewBoundary key="changes" label="changes">
                <ChangesView />
              </ViewBoundary>
            ) : current === "audit" ? (
              <ViewBoundary key="audit" label="the audit log">
                <AuditView filters={ws.audit.filters} onFilters={(filters) => dispatch({ type: "auditFilters", filters })} />
              </ViewBoundary>
            ) : (
              <ViewBoundary key="settings" label="settings">
                <SettingsView kinds={kinds} saveProblem={saveProblem} section={settingsSection} tab={settingsTarget?.tab} mailReturn={settingsTarget?.mailReturn} />
              </ViewBoundary>
            )}
          </main>
          {/* A shell is in the dock: the dock keeps its outline, the bar says how to leave the terminal. */}
          {/* shortcut: one dock shared by all tabs, hidden on Home; key its sessions by tab id if users ask. Kept mounted (its sessions stay connected) but out of sight on a Kubernetes Home tab, which has no row to follow, and in every other app (X30: the dock belongs to Kubernetes). */}
          <div style={{ display: dockShown ? "contents" : "none" }} data-testid="dock-slot">
            <Dock ref={dockRef} emptyHint="" dock={dock} zoneActive={zone === "logs" || zone === "shell"} onFocusWorkspace={focusWorkspaceFromDock} />
          </div>
          {keyBar && <ShortcutBar kind={kind} zone={zone ?? "table"} onOpen={() => setHelp(true)} />}
          </div>
        </div>
      </div>
      {!!appById("agents") && isAdmin && termWin.where === "window" && !phoneTerm && <Suspense fallback={null}><TerminalWindow app={appById("agents")!} onRetry={() => retryApp("agents")} /></Suspense>}
      {!!appById("assistant") && <Suspense fallback={null}><Assistant app={current} page={page} /></Suspense>}
      {help && <Suspense fallback={null}><AllShortcuts kind={kind} app={current} installed={hubApps?.map(a => a.id)} onClose={() => setHelp(false)} /></Suspense>}
      {palette && <ViewBoundary label="the commands" overlay={{ className: s.overlayFailed, onClose: () => setPalette(null) }}><CommandPalette mode={palette} kinds={placesOnly ? [] : kinds} kindsError={placesOnly ? null : kindsError} slowClusters={slowClusters}
        places={places} placesOnly={placesOnly} pageOk={pageOk} taskOk={listedApp("calendar") && !!grants && canDo(grants, "calendar", "operator")}
        selection={activeTarget?.selection ?? null} onKind={onKind} onRowAction={activeTarget?.onRowAction ?? (() => {})}
        onAudit={canAudit ? () => switchApp("audit") : undefined} onSettings={() => switchApp("settings")} onNewTab={placesOnly ? undefined : newTab}
        onCloseTab={kube ? () => closeTab() : undefined} onForwards={forwards ? () => setForwardsAsk((n) => n + 1) : undefined}
        onNewYaml={kube ? activeTarget?.onNewYaml ?? (() => { askNewYaml(); onKind("pods"); }) : undefined}
        onClose={() => setPalette(null)} onFocusLost={focusAfterPalette} /></ViewBoundary>}
    </ActionsProvider>
  );
}
