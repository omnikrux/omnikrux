import { useCallback, useEffect, useMemo, useRef } from "react";
import { auditHash, dashboardHash, exploreHash, hashFor, parseHash, podRef } from "../../route";
import { NO_AUDIT_FILTER } from "../audit/useAudit";
import { equalMonitoringView, isZoomStep, monitoringLeaveHeld, sameMonitoringView, type MonitoringView } from "../../monitoring/shell/tabState";
import { NO_FILTER } from "../territories/model";
import { kindView, sameView, type AppId, workspaceReducer, type KubeView, type PreparedWorkspaceAction, type Tab, type Workspace, type WorkspaceAction } from "./workspace";

type Move<V> = V | ((view: V) => V);
type Mode = "push" | "replace";
type Direction = "back" | "forward";

export interface TabNav<V> {
  view: V;
  navigate(view: Move<V>, mode: Mode): void;
  back(): void;
  forward(): void;
  canBack: boolean;
  canForward: boolean;
  setScroll(top: number): void;
  scrollTop: number;
}

/**
 * Browsers rate-limit history writes (WebKit throws, Chromium drops them), so a refused write
 * leaves the in-app history as the only history rather than breaking navigation.
 */
function write(kind: "pushState" | "replaceState", entry: number, hash: string, app?: string): void {
  // `linked`: the address of this entry was typed or followed, not made by the shell; it stays so through rewrites.
  const state = history.state;
  const at = parseHash(location.hash);
  const linked = !!at && ("legacyKind" in at ? "kubernetes" : at.app) === app && (state?.omnikrux === undefined || (!!state.linked && state.app === app));
  try {
    history[kind]({ omnikrux: entry, app, linked }, "", hash);
  } catch {
    // Throttled: the browser's Back and Forward lag behind until the next write lands.
  }
}

/** `shown` is the app on screen: the saved one, or the one shown in its place while it is not installed. */
export function useWorkspaceNav(ws: Workspace, dispatch: (action: WorkspaceAction) => void, shown: AppId = ws.app) {
  const view = shown === ws.app ? ws : { ...ws, app: shown };
  const current = useRef(view);
  current.current = view;
  const seq = useRef(Number.isFinite(history.state?.omnikrux) ? history.state.omnikrux as number : 0);

  // Only a changed address or entry number is written: a row move or filter keystroke that
  // keeps the tab needs no browser write at all.
  const addressNow = useCallback(() => {
    const state = current.current;
    // Settings keeps its tab or section address, Email, Calendar, Cloud and Compliance the part after their own #/<app> (#/calendar/task/5): their own views or a link wrote them.
    const own = (state.app === "settings" && (() => { const t = parseHash(location.hash); return !!t && "app" in t && t.app === "settings" && (t.settingsTab !== undefined || t.section !== undefined || t.missing !== undefined); })()) || (["email", "calendar", "infra", "compliance", "secops", "agents", "assistant", "changes"].includes(state.app) && location.hash.startsWith(`#/${state.app}`));
    if (own) return location.hash;
    if (state.app === "audit") return auditHash(state.audit.filters);
    if (state.app === "monitoring") {
      const view = state.monitoring.tabs.find((t) => t.id === state.monitoring.active)?.view;
      if (view?.page === "dashboard") return dashboardHash(view);
      if (view?.page === "explore") return exploreHash(view);
    }
    return hashFor(state.app, state.app === "monitoring" ? state.monitoring.active : state.kubernetes.active);
  }, []);
  const replace = useCallback(() => {
    const hash = addressNow();
    if (location.hash === hash && history.state?.omnikrux === seq.current && history.state?.app === current.current.app) return;
    write("replaceState", seq.current, hash, current.current.app);
  }, [addressNow]);

  const applyLink = useCallback(() => {
    const target = parseHash(location.hash);
    const state = current.current;
    if (!target) return;
    // The reducer runs here too: replace() right after must see the new app, not the last render's.
    const send = (action: PreparedWorkspaceAction) => { current.current = workspaceReducer(current.current, action); dispatch(action); };
    // A half-written form asks before the link leaves it; the app makes the move itself on a yes.
    const move = (action: Extract<PreparedWorkspaceAction, { type: "monitoring" }>["action"]) => { if (!monitoringLeaveHeld(action)) send({ type: "monitoring", action }); };
    if ("legacyKind" in target) {
      send({ type: "switchApp", app: "kubernetes" });
      const tab = state.kubernetes.tabs.find((t) => t.id === state.kubernetes.active)!;
      const pick = target.select;
      const base = kindView(tab.view, target.legacyKind, pick && [pick.cluster]);
      const view = pick ? {
        // the name goes in the text filter, a substring match; the uid picks the one row
        ...base, filters: { ...NO_FILTER, namespace: pick.namespace ?? null, text: pick.name ?? "" },
        ...(pick.uid && { selected: { clusterId: pick.cluster, uid: pick.uid }, open: true }),
      } : base;
      if (tab.view.page === "kind") send({ type: "navigate", id: tab.id, view, mode: "push" });
      else dispatch({ type: "newTab", view }); // gets its id in the dispatcher: not mirrored
      return;
    }
    send({ type: "switchApp", app: target.app });
    if (target.app === "audit" && target.query) {
      const q = target.query;
      send({ type: "auditFilters", filters: { cluster: q.cluster ?? "", action: q.action ?? "", text: q.text ?? "", outcome: q.outcome === "failed" ? "failed" : NO_AUDIT_FILTER.outcome, who: q.who ?? "", from: q.from ?? "", to: q.to ?? "" } });
    }
    if (target.app === "kubernetes" && target.tab && state.kubernetes.tabs.some((t) => t.id === target.tab)) {
      send({ type: "activateTab", id: target.tab });
    }
    if (target.app === "monitoring" && target.rule) {
      const { tabs, active: id } = current.current.monitoring;
      // Alerts pages count as one place, where a push does nothing: the rule replaces the one shown.
      const mode = tabs.find((t) => t.id === id)?.view.page === "alerts" ? "replace" : "push";
      move({ type: "navigate", id, view: { page: "alerts", tab: "rules", rule: target.rule }, mode });
    }
    if (target.app === "monitoring" && target.incident) {
      const { tabs, active: id } = current.current.monitoring;
      const mode = tabs.find((t) => t.id === id)?.view.page === "alerts" ? "replace" : "push";
      move({ type: "navigate", id, view: { page: "alerts", tab: "incidents", incident: target.incident }, mode });
    }
    if (target.app === "monitoring" && target.newIncident) {
      const { tabs, active: id } = current.current.monitoring;
      const mode = tabs.find((t) => t.id === id)?.view.page === "alerts" ? "replace" : "push";
      move({ type: "navigate", id, view: { page: "alerts", tab: "incidents", newIncident: target.newIncident }, mode });
    }
    if (target.app === "monitoring" && target.dashboard) {
      const { id, ...link } = target.dashboard;
      const { tabs, active } = current.current.monitoring;
      const open = [tabs.find((t) => t.id === active), ...tabs].find((t) => t?.view.page === "dashboard" && t.view.id === id);
      if (open && open.view.page === "dashboard") {
        // A link means "this exact view": the saved dashboard plus what the link names, not the tab's own range,
        // refresh and variables. Which sub-page and highlighted panel the tab shows stay; nothing is saved.
        const view = { page: "dashboard" as const, id, tab: open.view.tab, panel: open.view.panel, ...link };
        send({ type: "monitoring", action: { type: "activateTab", id: open.id } });
        send({ type: "monitoring", action: { type: "navigate", id: open.id, view, mode: "replace" } });
      } else dispatch({ type: "monitoring", action: { type: "newTab", view: { page: "dashboard", id, ...link } } }); // its id is made in the dispatcher: the app-active effect writes the address
    }
    if (target.app === "monitoring" && target.tab) {
      const page = target.tab;
      if (state.monitoring.tabs.some((t) => t.id === page)) move({ type: "activateTab", id: page });
      // A typed page address ("#/monitoring/sources") names a page, not a tab.
      else if (page === "incidents") {
        const { tabs, active: id } = current.current.monitoring;
        move({ type: "navigate", id, view: { page: "alerts", tab: "incidents" }, mode: tabs.find((t) => t.id === id)?.view.page === "alerts" ? "replace" : "push" });
      }
      else if (page === "sources" || page === "alerts" || page === "explore") {
        const { tabs, active } = current.current.monitoring;
        // The query is view state, so a push onto Explore would be ignored: a new query on an open Explore replaces.
        const q = target.query;
        const shown = tabs.find((t) => t.id === active)?.view;
        const onExplore = !!q && shown?.page === "explore";
        // The address a page wrote itself says what it already shows: the open view stays (with its Logs box text), only marked as opened from an address.
        const pod = q ? podRef(q.cluster, q.namespace, q.pod, q.uid) ?? undefined : undefined;
        const same = q && shown?.page === "explore" && exploreHash(shown) === exploreHash({ ...q, pod, time: q.from && q.to ? { from: q.from, to: q.to } : undefined });
        const view: MonitoringView = same && shown ? { ...shown, linked: true } : page === "explore" && q
          ? { page, linked: true, ...(q.expr && { expr: q.expr }), ...(q.project && { project: q.project }), ...(q.source && { source: q.source }), ...(q.from && q.to && { time: { from: q.from, to: q.to } }), ...(pod && { pod }) }
          : { page };
        move({ type: "navigate", id: active, view, mode: onExplore ? "replace" : "push" });
      }
    }
  }, [dispatch]);

  useEffect(() => {
    applyLink();
    replace();
    const onPopState = (e: PopStateEvent) => {
      const n = e.state?.omnikrux;
      if (typeof n !== "number" || !Number.isFinite(n)) {
        applyLink();
        seq.current++;
      } else {
        const state = current.current;
        const entryApp = e.state?.app as AppId | undefined;
        if (entryApp && entryApp !== state.app) {
          // Back or Forward across an app switch: show that app, leave tab histories as they are.
          const action = { type: "switchApp", app: entryApp } as const;
          current.current = workspaceReducer(state, action);
          dispatch(action);
        } else if (state.app === "kubernetes" && n !== seq.current) {
          const action = { type: n < seq.current ? "back" : "forward", id: state.kubernetes.active } as const;
          current.current = workspaceReducer(state, action);
          dispatch(action);
        } else if (state.app === "monitoring" && n !== seq.current) {
          const action = { type: "monitoring", action: { type: n < seq.current ? "back" : "forward", id: state.monitoring.active } } as const;
          current.current = workspaceReducer(state, action);
          dispatch(action);
        }
        seq.current = n;
      }
      replace();
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [applyLink, dispatch, replace]);

  // Switching apps adds an entry (Back returns to the app before); anything else rewrites the current one.
  // An entry with no app (a typed or followed link) is rewritten in place, never pushed.
  const shownApp = useRef(ws.app);
  useEffect(() => {
    const was = history.state?.app;
    const changed = shownApp.current !== ws.app; // not on mount: a reload restores the app, it does not switch
    shownApp.current = ws.app;
    if (changed && typeof was === "string" && was !== ws.app) write("pushState", ++seq.current, addressNow(), ws.app);
    else replace();
  }, [ws.app, ws.kubernetes.active, ws.monitoring.active, replace, addressNow]);
  // The audit filters are in its address, so a reload keeps them.
  useEffect(() => { replace(); }, [ws.audit.filters, replace]);
  // A stand-in app taking the screen rewrites the address in place: nobody switched apps.
  useEffect(() => { replace(); }, [shown, replace]);

  const navigate = useCallback((id: string, view: Move<KubeView>, mode: Mode) => {
    const state = current.current;
    const tab = state.kubernetes.tabs.find((t) => t.id === id);
    if (!tab) return;
    const next = typeof view === "function" ? view(tab.view) : view;
    if (sameView(tab.view, next)) return;
    const action = { type: "navigate", id, view: next, mode } as const;
    current.current = workspaceReducer(state, action);
    dispatch(action);
    if (state.app !== "kubernetes" || id !== state.kubernetes.active) return;
    if (mode === "push") write("pushState", ++seq.current, hashFor("kubernetes", id), "kubernetes");
    else replace();
  }, [dispatch, replace]);

  const step = useCallback((id: string, type: Direction) => {
    const state = current.current;
    const action = { type, id };
    current.current = workspaceReducer(state, action);
    dispatch(action);
    if (state.app === "kubernetes" && id === state.kubernetes.active) replace();
  }, [dispatch, replace]);

  // Monitoring tabs: the same browser entries, written only while Monitoring is shown.
  const monitoringView = useCallback((id: string): MonitoringView | undefined => current.current.monitoring.tabs.find((t) => t.id === id)?.view, []);

  /**
   * A push to the same place is dropped; a replace lands whenever the view state differs. Going
   * somewhere else asks the app's leave check first; a held move changes nothing (returns true).
   */
  const navigateMonitoring = useCallback((id: string, view: MonitoringView, mode: Mode): boolean => {
    const state = current.current;
    const tab = state.monitoring.tabs.find((t) => t.id === id);
    if (!tab) return false;
    const same = sameMonitoringView(tab.view, view);
    if (mode === "push" ? same && !isZoomStep(tab.view, view) : equalMonitoringView(tab.view, view)) return false;
    const inner = { type: "navigate", id, view, mode } as const;
    if (!same && monitoringLeaveHeld(inner)) return true;
    const action = { type: "monitoring", action: inner } as const;
    current.current = workspaceReducer(state, action);
    dispatch(action);
    if (state.app !== "monitoring" || id !== state.monitoring.active) return false;
    if (mode === "push") write("pushState", ++seq.current, addressNow(), "monitoring");
    else replace();
    return false;
  }, [dispatch, replace, addressNow]);

  /** Back or Forward in a Monitoring tab, after the leave check when there is somewhere to go. */
  const stepMonitoring = useCallback((id: string, direction: Direction): boolean => {
    const state = current.current;
    const tab = state.monitoring.tabs.find((t) => t.id === id);
    if (tab && (direction === "back" ? tab.back : tab.forward).length && monitoringLeaveHeld({ type: direction, id })) return true;
    const action = { type: "monitoring", action: { type: direction, id } } as const;
    current.current = workspaceReducer(state, action);
    dispatch(action);
    if (state.app === "monitoring" && id === state.monitoring.active) replace();
    return false;
  }, [dispatch, replace]);

  const monitoringScrolls = useRef(new Map<string, { top: number; timer: ReturnType<typeof setTimeout> }>());
  const flushMonitoringScroll = useCallback((id: string) => {
    const entry = monitoringScrolls.current.get(id);
    if (!entry) return;
    clearTimeout(entry.timer);
    monitoringScrolls.current.delete(id);
    dispatch({ type: "monitoring", action: { type: "scroll", id, top: entry.top } });
  }, [dispatch]);
  const setMonitoringScroll = useCallback((id: string, top: number) => {
    clearTimeout(monitoringScrolls.current.get(id)?.timer);
    monitoringScrolls.current.set(id, { top, timer: setTimeout(() => flushMonitoringScroll(id), 200) });
  }, [flushMonitoringScroll]);

  const pending = useRef(new Map<string, { top: number; timer: ReturnType<typeof setTimeout> }>());
  const flushScroll = useCallback((id: string) => {
    const entry = pending.current.get(id);
    if (!entry) return;
    clearTimeout(entry.timer);
    pending.current.delete(id);
    dispatch({ type: "scroll", id, top: entry.top });
  }, [dispatch]);
  const setScroll = useCallback((id: string, top: number) => {
    clearTimeout(pending.current.get(id)?.timer);
    pending.current.set(id, { top, timer: setTimeout(() => flushScroll(id), 200) });
  }, [flushScroll]);

  return useMemo(() => ({
    navigate, step, setScroll, flushScroll,
    monitoringView, navigateMonitoring, stepMonitoring, setMonitoringScroll, flushMonitoringScroll,
  }), [navigate, step, setScroll, flushScroll, monitoringView, navigateMonitoring, stepMonitoring, setMonitoringScroll, flushMonitoringScroll]);
}

export type WorkspaceNav = ReturnType<typeof useWorkspaceNav>;

export function usePaneNav(history: WorkspaceNav, tab: Tab<KubeView>, flushOnUnmount = true): TabNav<KubeView> {
  const id = tab.id;
  const commands = useMemo(() => ({
    navigate: (view: Move<KubeView>, mode: Mode) => history.navigate(id, view, mode),
    back: () => history.step(id, "back"),
    forward: () => history.step(id, "forward"),
    setScroll: (top: number) => history.setScroll(id, top),
  }), [history, id]);
  useEffect(() => {
    if (flushOnUnmount) return () => history.flushScroll(id);
  }, [history, id, flushOnUnmount]);
  return {
    view: tab.view, canBack: tab.back.length > 0, canForward: tab.forward.length > 0,
    scrollTop: tab.scrollTop, ...commands,
  };
}

export function useTabNav(ws: Workspace, dispatch: (action: WorkspaceAction) => void): TabNav<KubeView> {
  const history = useWorkspaceNav(ws, dispatch);
  return usePaneNav(history, ws.kubernetes.tabs.find((t) => t.id === ws.kubernetes.active)!);
}

/** A Monitoring tab's navigation; a function view is resolved against the tab's latest view first. */
export function useMonitoringNav(history: WorkspaceNav, tab: Tab<MonitoringView>): TabNav<MonitoringView> {
  const id = tab.id;
  const commands = useMemo(() => ({
    navigate: (view: Move<MonitoringView>, mode: Mode) => {
      const from = history.monitoringView(id);
      if (!from) return;
      history.navigateMonitoring(id, typeof view === "function" ? view(from) : view, mode);
    },
    back: () => history.stepMonitoring(id, "back"),
    forward: () => history.stepMonitoring(id, "forward"),
    setScroll: (top: number) => history.setMonitoringScroll(id, top),
  }), [history, id]);
  useEffect(() => () => history.flushMonitoringScroll(id), [history, id]);
  return {
    view: tab.view, canBack: tab.back.length > 0, canForward: tab.forward.length > 0,
    scrollTop: tab.scrollTop, ...commands,
  };
}
