import { onRetryLoad } from "../features/shell/retries";
import { useQuery } from "@tanstack/react-query";
import { dashboardKey, getDashboard } from "./dashboards/api";
import { useAssistantContext } from "../features/shell/assistant";
import { useCan } from "../api/useCan";
import { lazy, Suspense, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ComponentType } from "react";
import { useClusters } from "../api/useClusters";
import type { TabNav } from "../features/shell/browserHistory";
import type { AppTabs } from "../features/shell/workspace";
import { useMonitoringTree, useSources } from "./api/hooks";
import type { SourceOut, TreeOut } from "./api/types";
import { pageKey, pressed } from "../features/chrome/shortcuts";
import { focusMainFrom, focusNextHeading } from "./focus";
import { readRecent, recordRecent } from "./home/recent";
import GroupForm from "./groups/GroupForm";
import GroupPage from "./groups/GroupPage";
import MonitoringHome from "./home/MonitoringHome";
import DashboardPage from "./dashboards/page/DashboardPage";
import { draftsWork, removeDraft } from "./dashboards/drafts/draftStore";
import { heldLeave } from "./dashboards/drafts/leaveGuard";
import { LeaveDialog } from "./dashboards/drafts/LeaveDialog";
import { forgetSession, keepNow } from "./dashboards/drafts/useDraft";
import { editSessions } from "./dashboards/editor/useDashboardEditor";
import { openMade, settleHeadingFocus } from "./dashboards/create/arrival";
import { currentOwner, pageOwner, type Owner } from "./dashboards/create/currentOwner";
import { NewDashboardDialog } from "./dashboards/create/NewDashboardDialog";
import { pageLetter } from "./dashboards/page/keys";
import { ToolReviewHost } from "./alerts/reviews/ToolReviewHost";
import { InstallReviewHost } from "./install/InstallReviewHost";
import {
  alertFormMarks, clearAlertForms, endRuleForm, FORM_LEAVE_BODY, heldFormLeave, heldRuleLeave, markAlertForm, pruneRuleForms, RULE_LEAVE_BODY,
  SETUP_LEAVE_BODY, SETUP_MARK,
} from "./alerts/rules/formSessions";
import { Gone, type GoneWhat } from "./pages/Gone";
import ProjectPage from "./projects/ProjectPage";
import SourcesPage, { SourcePage } from "./sources/SourcesPage";
import SetupPage from "./setup/SetupPage";
import { buildSearchIndex } from "./search/search";
import { dropLegacySetupDrafts, removeSetupDraft, setupDraftChosen } from "./setup/setupDraftStore";
import { MonitoringTabs } from "./shell/MonitoringTabs";
import {
  equalMonitoringView, MONITORING_HOME, monitoringTabLabel, setMonitoringLeaveCheck, setMonitoringSwitchCheck, type MonitoringTabAction,
  type MonitoringView,
} from "./shell/tabState";
import { DOT, Sidebar } from "./sidebar/Sidebar";
import s from "./MonitoringApp.module.css";

/** What the shell hands the Monitoring app. The shell imports this type only, so this module stays lazy. */
export interface MonitoringAppProps {
  tabs: AppTabs<MonitoringView>;
  nav: TabNav<MonitoringView>;
  /** True when the action was held: the app's leave check asks first and performs it itself. */
  dispatchTabs(action: MonitoringTabAction): boolean | void;
  onOpenSettings(): void;
  onOpenKubernetes(): void;
}

/** What every page gets: its view, the active tab's navigation, and a way to open a new tab. */
export interface MonitoringPageProps {
  view: MonitoringView;
  /** The workspace tab this page is shown in (an edit session is kept per tab). */
  tabId: string;
  nav: TabNav<MonitoringView>;
  openInNewTab(view: MonitoringView): void;
  /** Shows another workspace tab (the one editing this dashboard). */
  activateTab(id: string): void;
  onOpenSettings(): void;
  /** Opens the New dashboard dialog, as the sidebar's button does (absent while there is no project to put one in). */
  onNewDashboard?(from: HTMLElement | null): void;
  /**
   * Replaces the view of tab `tabId` (not the active one) with `view`, only while that tab still
   * shows `expected`. For a page that leaves with a view change still waiting (Explore's last keys).
   */
  replaceTabView?(tabId: string, view: MonitoringView, expected: MonitoringView): void;
  /**
   * The page's item was deleted from this tab: the tab shows Home, or closes when another tab
   * shows Home already (that one becomes active).
   */
  leaveDeleted?(): void;
  /** A dashboard being edited names tab `tabId` after its draft title; null: its saved name again. */
  setTabTitle?(tabId: string, title: string | null): void;
}

/** Ctrl K and the top bar's box in Monitoring (Shell sends it; the same literal there). */
const MONITORING_FIND_EVENT = "omnikrux:monitoring-find";

/** Up to this width the sidebar folds into a drawer (a tablet in portrait, 768, included). */
const NARROW_QUERY = "(max-width: 900px)";

/** Whether the window is narrow enough for the drawer, following it as it changes. */
function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(() => (typeof window.matchMedia === "function" ? window.matchMedia(NARROW_QUERY).matches : false));
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(NARROW_QUERY);
    const on = () => setNarrow(mq.matches);
    on();
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, []);
  return narrow;
}

type Page = MonitoringView["page"];

/** Explore, Alerts and the Monitoring tools are their own chunks: each loads when a tab first shows it. */
/**
 * A page that loads again after a failed load: React keeps a rejected lazy for good. The fresh one is
 * made only when the shell's Try again forgets the failure, never on the failure itself (that loops).
 */
export function lazyPage(load: () => Promise<{ default: ComponentType<MonitoringPageProps> }>): ComponentType<MonitoringPageProps> {
  let failed = false;
  const make = () => lazy(() => load().catch((e) => { failed = true; throw e; }));
  let Page = make();
  onRetryLoad(() => { if (failed) { failed = false; Page = make(); } });
  return function LazyPage(props) { return <Page {...props} />; };
}
const ExplorePage = lazyPage(() => import("./explore/ExplorePage"));
const AlertsPage = lazyPage(() => import("./alerts/page/AlertsPage"));
const ServersPage = lazyPage(() => import("./servers/ServersPage"));
const ToolsPage = lazyPage(() => import("./install/ToolsPage"));
const ImportPage = lazyPage(() => import("./transfer/ImportPage"));

/**
 * Every page by `view.page`.
 */
const PAGES: Record<Page, ComponentType<MonitoringPageProps>> = {
  home: MonitoringHome,
  sources: SourcesPage,
  source: SourcePage,
  setup: SetupPage,
  project: ProjectPage,
  group: GroupPage,
  newGroup: GroupForm,
  explore: ExplorePage,
  alerts: AlertsPage,
  servers: ServersPage,
  dashboard: DashboardPage,
  tools: ToolsPage,
  import: ImportPage,
};

/** Opening a project, group or dashboard (in this tab or a new one) puts it first in Recently opened. */
function recordOpened(view: MonitoringView) {
  if (view.page === "project" || view.page === "group" || view.page === "dashboard") recordRecent({ kind: view.page, id: view.id });
}

/**
 * The same page about the same item: a replace that only changes its view state (time, variables,
 * tab). Explore and Alerts have no item: every replace on them is their own view write (Explore's
 * project, source, query and time; the Alerts tab and the selected rule).
 */
function samePageAndItem(a: MonitoringView, b: MonitoringView): boolean {
  return a.page === b.page && (a.page === "explore" || a.page === "alerts" || (a.page === "servers" && b.page === "servers" && a.server === b.server && a.add === b.add) || ("id" in a && "id" in b && a.id === b.id));
}

/** The key a project, group, source or dashboard view's last known name is kept under; null for other pages. */
function itemKey(view: MonitoringView): string | null {
  return view.page === "project" || view.page === "group" || view.page === "source" || view.page === "dashboard" ? `${view.page}:${view.id}` : null;
}

/** Whether a dashboard is listed in the tree, under its project (saved or ready-made) or its group. */
function listsDashboard(tree: TreeOut, id: string): boolean {
  return tree.projects.some((p) => p.dashboards.some((d) => d.id === id)) || tree.groups.some((g) => g.dashboards.some((d) => d.id === id));
}

/** Whether the item a view names is known to be gone: only once the list it belongs to has loaded. */
function goneKind(view: MonitoringView, tree: TreeOut | undefined, sources: SourceOut[] | undefined): GoneWhat | null {
  if (view.page === "project" && tree && !tree.projects.some((p) => p.id === view.id)) return "project";
  if (view.page === "group" && tree && !tree.groups.some((g) => g.id === view.id)) return "group";
  if (view.page === "source" && sources && !sources.some((x) => x.id === view.id)) return "source";
  if (view.page === "dashboard" && tree && !listsDashboard(tree, view.id)) return "dashboard";
  return null;
}

/** A list as PageView reads it: its data, and whether a newer copy is on its way. */
interface Listed<T> { data: T | undefined; fetching: boolean; /** Reads it again; true when that read worked. */ reread(): Promise<boolean> }

/** Renders the page for a view, after checking that what it names still exists. */
function PageView({ page, tree, sources, known, onHome }: {
  page: MonitoringPageProps; tree: Listed<TreeOut>; sources: Listed<SourceOut[]>;
  /** The last known name of the item the view shows. */
  known?: string;
  onHome(): void;
}) {
  const { view } = page;
  const operator = useCan("monitoring", "operator");
  const admin = useCan("monitoring", "admin");
  const need = view.page === "setup" || view.page === "newGroup" ? "Admin" : view.page === "import" ? "Operator" : null;
  const id = "id" in view ? view.id : null;
  const key = `${view.page}:${id}`;
  // A list being read again may be about to name something just made: it isn't called gone until
  // that answer is in. Once a view is shown as gone, a later re-read doesn't take that back early.
  const shownGone = useRef<string | null>(null);
  const raw = goneKind(view, tree.data, sources.data);
  let gone = raw;
  const fetching = view.page === "source" ? sources.fetching : tree.fetching;
  if (gone && fetching && shownGone.current !== key) gone = null;
  // The list on hand may be older than the item (made in another tab or through the API): ask once and wait for that answer before calling it gone.
  const [answer, setAnswer] = useState<{ key: string; failed: boolean } | null>(null);
  const started = useRef<string | null>(null);
  const seen = useRef<string | null>(null);
  const doubt = raw !== null && shownGone.current !== key && seen.current !== key;
  const unsure = doubt && (answer?.key !== key || fetching);
  const failed = doubt && answer?.key === key && answer.failed;
  const list = view.page === "source" ? sources : tree;
  useEffect(() => {
    if (!doubt || started.current === key) return;
    started.current = key;
    // Wait for the read itself, not for `fetching`: the answer is acted on only once the list holds it (a tick later, after its watchers were told).
    void list.reread().then((ok) => setTimeout(() => setAnswer({ key, failed: !ok }), 0));
  }, [doubt, key, answer]); // eslint-disable-line react-hooks/exhaustive-deps
  if (failed && raw) {
    return (
      <p className={s.loadingPage} role="status">
        Could not check this {raw}. <button type="button" className="okx-btn" onClick={() => { started.current = null; setAnswer(null); }}>Try again</button>
      </p>
    );
  }
  if (unsure) return <p className={s.loadingPage} role="status">Loading…</p>;
  // An open form with typed text on this very item keeps its page: it shows its own deleted notice, and Close lets the page go.
  if (gone && [...(alertFormMarks.get(page.tabId)?.values() ?? [])].some((m) => m.page === view.page && m.id === id)) gone = null;
  shownGone.current = gone ? key : null;
  if (!raw) seen.current = key;
  if (gone) return <Gone key={key} what={gone} name={known} onHome={onHome} />;
  if ((need === "Admin" && !admin) || (need === "Operator" && !operator)) {
    return <p className={s.loadingPage} role="status">This page needs the {need} role in Monitoring.</p>;
  }
  const Component = PAGES[view.page];
  // A page in its own chunk says it is on its way; the keyboard stays where it is meanwhile.
  return (
    <Suspense fallback={<p className={s.loadingPage} role="status">Loading…</p>}>
      <Component {...page} />
    </Suspense>
  );
}

/** A way out held by the leave check: the dialog's question, and how to go on when it's answered. */
interface Leaving {
  tabId: string;
  dashboardId: string;
  title: string;
  draftsWork: boolean;
  /** Performs the held action again, through the same path. */
  proceed(): void;
  /** Where the keyboard was: Stay returns it there. */
  from: HTMLElement | null;
  /** An alert rule being written, not a dashboard: no draft is kept, Discard ends the form. */
  rule?: boolean;
  /** A Silences or Contact points form: no draft is kept, Discard lets the page take it away. */
  form?: boolean;
  /** What leaving loses, when it isn't a dashboard's draft. */
  body?: string;
  /** Closing a tab with a setup started in it: Discard drops the tab's setup draft too. */
  setupDraft?: boolean;
}

/**
 * A tab that is gone takes its edit session with it (closed without changes, or dropped). Run as the
 * app renders, before its pages read the sessions; it only ever removes, so running again is harmless.
 */
function pruneSessions(tabs: AppTabs<MonitoringView>) {
  if (editSessions.size === 0) return;
  const ids = new Set(tabs.tabs.map((t) => t.id));
  for (const id of [...editSessions.keys()]) {
    if (ids.has(id)) continue;
    editSessions.delete(id);
    forgetSession(id);
  }
}

export default function MonitoringApp({ tabs, nav, dispatchTabs, onOpenSettings }: MonitoringAppProps) {
  pruneSessions(tabs);
  pruneRuleForms(tabs);
  const root = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const tree = useMonitoringTree();
  const sources = useSources();
  const clusters = useClusters().data;
  const view = nav.view;
  // The dashboard page fills this cache; disabled here, so nothing is asked twice. The title names the chip.
  const dashId = view.page === "dashboard" ? view.id : "";
  const dashTitle = useQuery({ queryKey: dashboardKey(dashId), queryFn: () => getDashboard(dashId), enabled: false }).data?.title;
  useAssistantContext({ app: "monitoring", page: view.page, ref: "id" in view ? { kind: view.page, id: view.id, name: dashTitle } : undefined });
  const operator = useCan("monitoring", "operator");
  // A heading the page after a delete never took is dropped as the tab moves on.
  useEffect(() => { settleHeadingFocus(view); }, [view]);
  // A tab closed here takes its setup draft with it. Only a close seen in this page counts: the tab list is shared
  // between browser tabs, so a tab another one closed (or a list read at load) never deletes a draft held here.
  const tabIds = JSON.stringify(tabs.tabs.map((t) => t.id));
  const seenIds = useRef<string[] | null>(null);
  useEffect(() => {
    const now = JSON.parse(tabIds) as string[];
    for (const id of seenIds.current ?? []) if (!now.includes(id)) removeSetupDraft(id);
    seenIds.current = now;
  }, [tabIds]);
  useEffect(() => { dropLegacySetupDrafts(); }, []);
  // After a reload, a tab not showing its setup still keeps the draft: it is marked from storage,
  // so closing it asks as it did before. A setup page on screen marks its own tab.
  useEffect(() => {
    const { tabs: t } = latest.current;
    for (const tab of t.tabs) {
      if (tab.id === t.active && tab.view.page === "setup") continue;
      if (!alertFormMarks.get(tab.id)?.has("setup") && setupDraftChosen(tab.id)) markAlertForm(tab.id, "setup", SETUP_MARK);
    }
  }, []);

  const clusterNames = useMemo(() => Object.fromEntries((clusters ?? []).map((c) => [c.id, c.name])), [clusters]);
  const index = useMemo(
    () => (tree.data ? buildSearchIndex({ tree: tree.data, sources: sources.data ?? [], clusterNames, pages: true }) : []),
    [tree.data, sources.data, clusterNames],
  );
  const known = tabs.names;
  const names = useMemo(() => {
    const projects = new Map(tree.data?.projects.map((p) => [p.id, p]));
    const groups = new Map(tree.data?.groups.map((g) => [g.id, g.name]));
    const sourceNames = new Map(sources.data?.map((x) => [x.id, x.name]));
    const dashboards = new Map([...(tree.data?.projects ?? []), ...(tree.data?.groups ?? [])].flatMap((o) => o.dashboards.map((d) => [d.id, d.title])));
    /** The last known name of the item a view shows, kept by the tabs. */
    const knownName = (v: MonitoringView) => { const key = itemKey(v); return key === null ? undefined : known?.[key]; };
    return {
      known: knownName,
      /** The current name of the item a view shows; undefined when it has none or isn't listed. */
      of: (v: MonitoringView): string | undefined => v.page === "project" ? projects.get(v.id)?.name : v.page === "group" ? groups.get(v.id)
        : v.page === "source" ? sourceNames.get(v.id) : v.page === "dashboard" ? dashboards.get(v.id) : undefined,
      label: (v: MonitoringView) => monitoringTabLabel(v, {
        // An item no longer listed keeps its last known name.
        project: (id) => projects.get(id)?.name ?? known?.[`project:${id}`], group: (id) => groups.get(id) ?? known?.[`group:${id}`],
        source: (id) => sourceNames.get(id) ?? known?.[`source:${id}`], dashboard: (id) => dashboards.get(id) ?? known?.[`dashboard:${id}`],
        cluster: (id) => (Object.hasOwn(clusterNames, id) ? clusterNames[id] : undefined),
      }),
      color: (v: MonitoringView) => {
        const p = v.page === "project" ? projects.get(v.id) : undefined;
        return p ? DOT[p.color] : "var(--focus)";
      },
    };
  }, [tree.data, sources.data, clusterNames, known]);
  // A dashboard being edited names its tab after the draft title (a blank one: the saved name). The
  // page on screen reports it as it is typed; a tab in the background reads its edit session.
  // The tabs keep the name of what they show, so once that is deleted its tab and Gone page still say which.
  useEffect(() => {
    for (const tab of tabs.tabs) {
      const key = itemKey(tab.view);
      const name = names.of(tab.view);
      if (key !== null && name !== undefined && name !== tabs.names?.[key]) dispatchTabs({ type: "name", key, name });
    }
  }, [tabs, names, dispatchTabs]);
  const [tabTitles, setTabTitles] = useState<Record<string, string>>({});
  const setTabTitle = useCallback((id: string, title: string | null) => {
    const text = title?.trim() || null;
    setTabTitles((was) => {
      if ((was[id] ?? null) === text) return was;
      const next = { ...was };
      if (text === null) delete next[id];
      else next[id] = text;
      return next;
    });
  }, []);
  const tabLabel = (v: MonitoringView, id: string) => {
    const session = editSessions.get(id);
    const draft = v.page === "dashboard" && session?.mode === "edit" && session.dashboardId === v.id ? session.draft.title.trim() : "";
    return (v.page === "dashboard" ? tabTitles[id] : undefined) || draft || names.label(v);
  };

  // A page about to be replaced takes the keyboard with it: hand it to the workspace first, so it
  // never falls to <body>. The tree and Find keep their own focus.
  const handOff = useCallback(() => {
    const active = document.activeElement;
    if (active === null || active === document.body || scroller.current?.contains(active)) focusMainFrom(root.current);
  }, []);

  // --- leaving a dashboard with unsaved changes -------------------------------------------------
  // Every way out of a tab (the shell's keys and tab strip, the top bar, and this app's own
  // navigations) asks first; a held action changes nothing until the dialog is answered.
  const latest = useRef({ tabs, nav, dispatchTabs });
  latest.current = { tabs, nav, dispatchTabs };
  const [leaving, setLeaving] = useState<Leaving | null>(null);
  const asking = useRef(false);
  const returnFocus = useRef<HTMLElement | null>(null);
  const ask = useCallback((action: MonitoringTabAction, proceed: () => void): boolean => {
    const held = heldLeave(action, latest.current.tabs, editSessions);
    // An alert rule being written with changes holds its tab the same way.
    const rule = held ? null : heldRuleLeave(action, latest.current.tabs);
    // So does a Silences or Contact points form with changes (switching tabs included).
    const form = held || rule ? null : heldFormLeave(action, latest.current.tabs);
    if (!held && !rule && !form) return false;
    // Already asking: the first question stands.
    if (asking.current) return true;
    asking.current = true;
    returnFocus.current = null;
    const active = document.activeElement;
    if (rule) {
      setLeaving({
        tabId: rule.tabId, dashboardId: "", title: rule.title, draftsWork: false, rule: true, body: RULE_LEAVE_BODY, proceed,
        from: active instanceof HTMLElement && active !== document.body ? active : null,
      });
      return true;
    }
    if (form) {
      // A setup started in the tab holds only its closing. Closing it loses the whole setup (a form
      // open in it included), so the question names that, whichever mark was found.
      const setup = action.type === "closeTab" ? [...(alertFormMarks.get(form.tabId)?.values() ?? [])].find((m) => m.closeOnly) : undefined;
      setLeaving({
        tabId: form.tabId, dashboardId: "", title: setup?.title ?? form.title, draftsWork: false, form: true, proceed, setupDraft: setup !== undefined,
        body: setup ? SETUP_LEAVE_BODY : FORM_LEAVE_BODY,
        from: active instanceof HTMLElement && active !== document.body ? active : null,
      });
      return true;
    }
    if (!held) return false;
    const session = editSessions.get(held.tabId);
    setLeaving({
      ...held, proceed, draftsWork: draftsWork(),
      title: (session?.mode === "edit" && session.base.title) || "this dashboard",
      from: active instanceof HTMLElement && active !== document.body ? active : null,
    });
    return true;
  }, []);

  const pageNavRef = useRef<TabNav<MonitoringView> | null>(null);
  useEffect(() => {
    // Held by the shell: performed again through the path it came by, no longer held.
    const again = (action: MonitoringTabAction) => () => {
      const { tabs: t, nav: n, dispatchTabs: d } = latest.current;
      if (action.type === "navigate" && action.id === t.active && pageNavRef.current) pageNavRef.current.navigate(action.view, action.mode);
      else if ((action.type === "back" || action.type === "forward") && action.id === t.active) n[action.type]();
      else d(action);
    };
    setMonitoringLeaveCheck((action) => ask(action, again(action)));
    setMonitoringSwitchCheck((action) => ask(action, again(action)));
    return () => {
      setMonitoringLeaveCheck(null);
      setMonitoringSwitchCheck(null);
    };
  }, [ask]);

  const answer = useCallback((how: "stay" | "discard" | "keep") => {
    const l = leaving;
    if (!l) return;
    if (how === "stay") {
      returnFocus.current = l.from?.isConnected ? l.from : (root.current?.closest("main") ?? null);
      asking.current = false;
      setLeaving(null);
      return;
    }
    if (l.rule || l.form) {
      // The form ends first, so the action goes through when performed again.
      if (l.rule) endRuleForm(l.tabId);
      else clearAlertForms(l.tabId);
      if (l.setupDraft) removeSetupDraft(l.tabId);
      returnFocus.current = root.current?.closest("main") ?? null;
      focusMainFrom(root.current);
      focusNextHeading(root.current);
      asking.current = false;
      setLeaving(null);
      l.proceed();
      return;
    }
    const session = editSessions.get(l.tabId);
    if (how === "keep" && session?.mode === "edit" && !keepNow(l.tabId, session)) {
      // Storage refused the draft just now: say leaving loses the changes, and stay.
      setLeaving({ ...l, draftsWork: false });
      return;
    }
    // Only this session's draft: another tab's or window's stays.
    if (how === "discard" && session?.mode === "edit") removeDraft(l.dashboardId, session.writer);
    // The session ends first, so the action goes through when performed again.
    editSessions.delete(l.tabId);
    forgetSession(l.tabId);
    returnFocus.current = root.current?.closest("main") ?? null;
    focusMainFrom(root.current);
    focusNextHeading(root.current);
    asking.current = false;
    setLeaving(null);
    l.proceed();
  }, [leaving]);


  const activateTab = useCallback((id: string) => {
    handOff();
    dispatchTabs({ type: "activateTab", id });
  }, [dispatchTabs, handOff]);

  const openInNewTab = useCallback((v: MonitoringView) => {
    handOff();
    dispatchTabs({ type: "newTab", view: v });
    recordOpened(v);
  }, [dispatchTabs, handOff]);
  // The tab's navigation as pages see it: going to a project, group or dashboard records it as
  // opened. Back, Forward, switching tabs and reloading show a page without opening it again. A
  // replace that keeps the page and its item (a dashboard's time, variables or tab) changes only
  // view state: the page stays, so the keyboard stays where it is and nothing is opened again.
  // Leaving a page with unsaved changes asks first: held, nothing moves and nothing is recorded.
  const tabId = tabs.active;
  const pageNav = useMemo<TabNav<MonitoringView>>(() => ({
    ...nav,
    navigate: (move, mode) => {
      const next = typeof move === "function" ? move(nav.view) : move;
      const stays = mode === "replace" && samePageAndItem(nav.view, next);
      if (!stays && ask({ type: "navigate", id: tabId, view: next, mode }, () => pageNavRef.current?.navigate(next, mode))) return;
      if (!stays) handOff();
      nav.navigate(next, mode);
      if (!stays) recordOpened(next);
    },
  }), [nav, handOff, ask, tabId]);
  pageNavRef.current = pageNav;
  const open = useCallback((v: MonitoringView, newTab: boolean) => {
    if (newTab) openInNewTab(v);
    else pageNav.navigate(v, "push");
  }, [pageNav, openInNewTab]);
  // --- The narrow window's drawer: Projects and pages -------------------------------------------
  // Up to 760 px the sidebar folds away behind the bar's button and the page takes the full height.
  // Opened, it lies over the page from the left. Choosing a row or a page closes it and the keyboard
  // goes to the page; Esc, a click outside or Find's Esc close it and the keyboard goes back to the
  // button; the keyboard leaving it any other way closes it where the keyboard went.
  const narrow = useNarrow();
  const drawerId = useId();
  const drawerButton = useRef<HTMLButtonElement>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  // Read by handlers that run before a render (Find's choose calls open, then leave).
  const drawerShown = useRef(false);
  drawerShown.current = narrow && drawerOpen;
  const drawerFocus = useRef<"find" | "first" | null>(null);
  const navOf = useCallback(() => document.getElementById(drawerId), [drawerId]);
  const openDrawer = useCallback((focus: "find" | "first") => {
    drawerFocus.current = focus;
    drawerShown.current = true;
    setDrawerOpen(true);
  }, []);
  /** Closes the drawer; the keyboard goes to the button, to the page, or stays where it went. */
  const closeDrawer = useCallback((to: "button" | "page" | "stay") => {
    if (!drawerShown.current) return;
    drawerShown.current = false;
    drawerFocus.current = null;
    // The keyboard first, so it never sits in the drawer as it is hidden.
    if (to === "button") drawerButton.current?.focus();
    else if (to === "page") focusMainFrom(root.current);
    setDrawerOpen(false);
  }, []);
  // Wide again: the sidebar is back in its column, and a later fold starts closed.
  useEffect(() => { if (!narrow) setDrawerOpen(false); }, [narrow]);
  // Folding with the keyboard in the sidebar (the window narrowed): it goes to the button.
  useLayoutEffect(() => {
    if (!narrow || drawerOpen) return;
    const active = document.activeElement;
    if (active && navOf()?.contains(active)) drawerButton.current?.focus();
  }, [narrow, drawerOpen, navOf]);
  // Opened: the keyboard goes in, to Find or to the open page's row (else the tree's row, else a page).
  useLayoutEffect(() => {
    const focus = drawerFocus.current;
    if (!narrow || !drawerOpen || focus === null) return;
    drawerFocus.current = null;
    if (focus === "find") {
      findInput.current?.focus();
      return;
    }
    const nav = navOf();
    (nav?.querySelector<HTMLElement>('[role="treeitem"][aria-current="page"]')
      ?? nav?.querySelector<HTMLElement>('[role="treeitem"][tabindex="0"]')
      ?? nav?.querySelector<HTMLElement>('button[aria-current="page"]')
      ?? nav?.querySelector<HTMLElement>("button"))?.focus();
  }, [narrow, drawerOpen, navOf]);
  // A click outside closes it (the scrim takes the press, so nothing behind it is clicked too).
  useEffect(() => {
    if (!narrow || !drawerOpen) return;
    const onDown = (e: PointerEvent) => {
      const at = e.target as Node | null;
      if (!at || navOf()?.contains(at) || drawerButton.current?.contains(at)) return;
      closeDrawer("button");
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [narrow, drawerOpen, closeDrawer, navOf]);

  const leave = useCallback(() => {
    // Find's Esc in the drawer: it closes, back to its button.
    if (drawerShown.current) closeDrawer("button");
    else focusMainFrom(root.current);
  }, [closeDrawer]);
  // A row, a page or Find's answer chosen in the drawer: it closes and the keyboard goes to the page.
  const openFromSidebar = useCallback((v: MonitoringView, newTab: boolean) => {
    closeDrawer("page");
    // An Explore already open (with its query) is gone back to; the + and Ctrl+click make a new one.
    const kept = !newTab && v.page === "explore" && view.page !== "explore"
      ? tabs.tabs.find((t) => t.view.page === "explore" && (v.project === undefined || t.view.project === v.project)) : undefined;
    if (kept) activateTab(kept.id);
    else open(v, newTab);
  }, [open, closeDrawer, view, tabs.tabs, activateTab]);

  // --- New dashboard: the L1 bar, N, and the current project's or group's + in the tree --------
  // The bar, the tree's + and Import name only the project or group the active tab's page is
  // about (`here`), so they never name one left behind on another page. The New dashboard dialog
  // starts on `owner`: `here`, else the most recently opened one. `view` changes whenever
  // something is opened (and Recently opened with it), so both follow.
  const here = useMemo(() => (tree.data ? pageOwner(view, tree.data) : null), [view, tree.data]);
  const owner = useMemo(() => (tree.data ? currentOwner(view, tree.data, readRecent()) : null), [view, tree.data]);
  const canCreate = (tree.data?.projects.length ?? 0) > 0;
  const [creating, setCreating] = useState<{ owner: Owner | null } | null>(null);
  const createFrom = useRef<HTMLElement | null>(null);
  const newDashboard = useCallback((o: Owner | null, from: HTMLElement | null) => {
    // From the drawer: it closes with the keyboard on its button (never left in the hidden drawer
    // while the dialog opens), and the dialog gives the keyboard back to that button.
    const fromDrawer = drawerShown.current && from !== null && navOf()?.contains(from) === true;
    createFrom.current = (fromDrawer ? drawerButton.current : from) ?? root.current?.closest("main") ?? null;
    if (fromDrawer) closeDrawer("button");
    setCreating({ owner: o });
  }, [closeDrawer, navOf]);
  // N anywhere in Monitoring, outside a field, a dialog, a menu or edit mode.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!operator || !pressed("monitoringNewDashboard", e) || !pageLetter(e)) return;
      if (editSessions.get(latest.current.tabs.active)?.mode === "edit" || creating || !canCreate) return;
      e.preventDefault();
      if (e.repeat) return;
      const active = document.activeElement;
      newDashboard(owner, active instanceof HTMLElement && active !== document.body ? active : null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [owner, canCreate, creating, newDashboard, operator]);
  // I anywhere in Monitoring, outside a field, a dialog, a menu or edit mode: Import, for the current project or group.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!operator || !pressed("monitoringImport", e) || !pageLetter(e)) return;
      if (editSessions.get(latest.current.tabs.active)?.mode === "edit" || creating) return;
      e.preventDefault();
      if (e.repeat) return;
      pageNav.navigate({ page: "import", ...(here ? { target: { kind: here.kind, id: here.id } } : {}) }, "push");
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [here, pageNav, creating, operator]);
  const goHome = useCallback(() => pageNav.navigate(MONITORING_HOME, "push"), [pageNav]);

  // --- Find: "/", Ctrl K and the top bar's box (MONITORING_FIND_EVENT) -------------------------
  const findInput = useRef<HTMLInputElement>(null);
  // The one way to Find. A folded sidebar opens first, and the field takes the keyboard once shown.
  const openFind = useCallback(() => {
    if (narrow && !drawerShown.current) {
      openDrawer("find");
      return;
    }
    findInput.current?.focus();
  }, [narrow, openDrawer]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!pressed("monitoringFind", e) || !pageKey(e)) return;
      e.preventDefault();
      openFind();
    };
    document.addEventListener("keydown", onKey);
    window.addEventListener(MONITORING_FIND_EVENT, openFind);
    return () => {
      document.removeEventListener("keydown", onKey);
      window.removeEventListener(MONITORING_FIND_EVENT, openFind);
    };
  }, [openFind]);

  // A project deleted from its own tab: Home takes the tab's place, unless a Home tab is open already.
  const leaveDeleted = useCallback(() => {
    const { tabs: t, dispatchTabs: d } = latest.current;
    const from = t.active;
    const home = t.tabs.find((x) => x.id !== from && x.view.page === "home");
    // What was open about the deleted item has nothing left to hold the tab for.
    clearAlertForms(from);
    if (!home) {
      pageNavRef.current?.navigate(MONITORING_HOME, "replace");
      return;
    }
    handOff();
    if (d({ type: "activateTab", id: home.id }) !== true) d({ type: "closeTab", id: from });
  }, [handOff]);

  // Each tab keeps where its page was scrolled: showing a tab again puts it back. A page opened
  // anew in the same tab (push, replace, Back or Forward onto another page or item) starts at the
  // top; a replace that keeps the page and its item (a dashboard's time, Explore's query) stays put.
  // The tab keeps one place, not one per history entry, so Back can't put an old one back.
  const shown = useRef<{ tabId: string; view: MonitoringView } | null>(null);
  useLayoutEffect(() => {
    const was = shown.current;
    shown.current = { tabId, view };
    const el = scroller.current;
    if (!el) return;
    if (was === null || was.tabId !== tabId) {
      el.scrollTop = nav.scrollTop;
      return;
    }
    if (samePageAndItem(was.view, view)) return;
    el.scrollTop = 0;
    if (nav.scrollTop !== 0) nav.setScroll(0);
    // Only when the tab or its view changes; scrolling itself updates nav.scrollTop.
  }, [tabId, view]);

  const replaceTabView = useCallback((id: string, next: MonitoringView, expected: MonitoringView) => {
    const tab = latest.current.tabs.tabs.find((t) => t.id === id);
    if (!tab || !equalMonitoringView(tab.view, expected)) return;
    latest.current.dispatchTabs({ type: "navigate", id, view: next, mode: "replace" });
  }, []);
  const page: MonitoringPageProps = { view, tabId, nav: pageNav, openInNewTab, activateTab, onOpenSettings, onNewDashboard: canCreate ? (from) => newDashboard(owner, from) : undefined, replaceTabView, leaveDeleted, setTabTitle };
  return (
    <div ref={root} className={s.app} data-narrow={narrow || undefined}>
      {/* Install, uninstall and contact-point reviews, one at a time; around the tool review queue,
          which hands it the contact points' review (F21). */}
      <InstallReviewHost place={`${tabs.active}:${view.page}`} onConnect={(clusterId) => pageNav.navigate({ page: "setup", clusterId }, "push")}>
      {/* Cluster reviews of tool-run alert rules, one at a time, for every page of the app. */}
      <ToolReviewHost place={`${tabs.active}:${view.page}`}>
        {narrow && (
          <div className={s.drawerBar}>
            <button ref={drawerButton} type="button" className={s.drawerButton} aria-expanded={drawerOpen} aria-controls={drawerId}
              onClick={() => (drawerShown.current ? closeDrawer("button") : openDrawer("first"))}>
              <svg className={s.drawerIcon} viewBox="0 0 16 16" aria-hidden="true">
                <rect x="1.75" y="2.75" width="12.5" height="10.5" rx="2" />
                <path d="M6 2.75v10.5M3.25 5.75h1.25M3.25 8h1.25M3.25 10.25h1.25" />
              </svg>
              Projects and pages
            </button>
          </div>
        )}
        <Sidebar view={view} tree={tree.data} treeFailed={tree.isError && !tree.data} onRetry={() => void tree.refetch()}
          index={index} onOpen={openFromSidebar} onLeave={leave} owner={here}
          onNewDashboard={(o, from) => newDashboard(o ?? owner, from)} findInput={findInput}
          drawer={narrow ? {
            id: drawerId, open: drawerOpen, onEscape: () => closeDrawer("button"),
            onFocusOut: (to) => { if (!drawerButton.current?.contains(to)) closeDrawer("stay"); },
          } : undefined} />
        {narrow && drawerOpen && <div className={`okx-scrim ${s.scrim}`} data-drawer-scrim="" aria-hidden="true" />}
        <div className={s.work}>
          <MonitoringTabs tabs={tabs} labelFor={tabLabel} colorFor={names.color}
            onActivate={(id) => dispatchTabs({ type: "activateTab", id })}
            onClose={(id) => dispatchTabs({ type: "closeTab", id }) === true}
            onNew={() => dispatchTabs({ type: "newTab" })} />
          <div ref={scroller} className={s.page} data-monitoring-page data-monitoring-tab={tabId} onScroll={(e) => nav.setScroll(e.currentTarget.scrollTop)}>
            <PageView key={tabId} page={page} onHome={goHome} known={names.known(view)}
              tree={{ data: tree.data, fetching: tree.isFetching, reread: () => tree.refetch().then((x) => !x.isError) }} sources={{ data: sources.data, fetching: sources.isFetching, reread: () => sources.refetch().then((x) => !x.isError) }} />
          </div>
        </div>
        {creating && (
          <NewDashboardDialog owner={creating.owner} restoreFocusTo={createFrom} onCancel={() => setCreating(null)}
            onCreated={(out) => { setCreating(null); openMade(out, { edit: true }, { tabId, nav: pageNav, openInNewTab }); }} />
        )}
        {leaving && (
          <LeaveDialog title={leaving.title} draftsWork={leaving.draftsWork} restoreFocusTo={returnFocus}
            body={leaving.body}
            onStay={() => answer("stay")} onDiscard={() => answer("discard")} onKeep={() => answer("keep")} />
        )}
      </ToolReviewHost>
      </InstallReviewHost>
    </div>
  );
}
