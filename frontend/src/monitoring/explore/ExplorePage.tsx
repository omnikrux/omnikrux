// Explore (X1): one-off questions without building a dashboard. Pick a project and one of its
// sources, type a query, and the result redraws as you type; each query that held is kept in a
// trail to jump back to. The page's state (project, source, query, time) lives in the tab's view,
// written with `replace` after a pause, so a reload or another tab brings it back.
// Under the chart, the log lines of the same time line (X3): a window dragged on the chart narrows them.
// A log query on a Loki source has no chart at all: its lines are the result. One query runs at a
// time, and everything on screen belongs to the query in the field (or, dimmed, names its own).
// A query never runs in the wrong language: when the source's language changes under a text, the
// text is held (nothing runs, nothing is kept) until it changes or a source of its language is back.

import { useCan } from "../../api/useCan";
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { pressed } from "../../features/chrome/shortcuts";
import { getProject } from "../api/client";
import type { LinkOut } from "../api/types";
import { projectKey, useMonitoringTree } from "../api/hooks";
import { RecommendationBar } from "../build/RecommendationBar";
import { firstMetric, isLogQlMetric, logSelector, metricNames, quickCheck, severalQueries } from "../build/promql";
import { guessUnit, humanTitle } from "../build/writeQuery";
import { useOwnerCatalog } from "../catalog/merge";
import { browseMetrics } from "../catalog/metrics";
import { useEmptyReason } from "../dashboards/emptyReason";
import { PANEL_COPY } from "../dashboards/grid/PanelState";
import { usePrefersReducedMotion } from "../dashboards/motion";
import { pageLetter } from "../dashboards/page/keys";
import { labelNames } from "../dashboards/api";
import { TimeRangePicker } from "../dashboards/page/TimeRangePicker";
import type { DashboardOwner } from "../dashboards/runPanel";
import type { PanelSpec, TimeSpec } from "../dashboards/schema";
import { zoomedTime } from "../dashboards/zoom";
import { resolveTime, timeLabel, TIME_PRESETS } from "../dashboards/time";
import { readRecent } from "../home/recent";
import type { MonitoringPageProps } from "../MonitoringApp";
import { isQueryable } from "../sources/sourceLabels";
import { keyboardIsFree } from "../pages/Gone";
import { equalMonitoringView, type ExploreView, type MonitoringView } from "../shell/tabState";
import { CopyLink } from "../dashboards/page/DashboardHeader";
import { NEEDS_OPERATOR } from "../needsOperator";
import { DEFAULT_EXPLORE_TIME, defaultExploreProject, defaultExploreSource, exploreTime } from "./exploreDefaults";
import { AddToDashboard, type Added } from "./AddToDashboardDialog";
import { BROAD_QUERY, broadSelector } from "./broadQuery";
import { BrowseList } from "./BrowseList";
import { builderActive, builderQuery, builderReducer, EMPTY_BUILDER, isAttached, writableLabel, type BuilderAction, type ExploreBuilder, metricMatch } from "./builderState";
import { LabelChips } from "./LabelChips";
import { LinkedLogs } from "./LinkedLogs";
import { PodMemory, PodStrip } from "./PodContext";
import { dataStarts } from "./dataStart";
import { quoteValue, withLabel, type LabelMode } from "./labelFilter";
import { linePodHash, linkedLogSelector, logMarks, podLogSelector } from "./logLinks";
import { FAILED_TITLE, MetaLine, NO_SUCH_METRIC, QueryBar } from "./QueryBar";
import { Trail, trailKey } from "./Trail";
import { heldWords, languageOf, textLanguage, useLanguageHold, type Language } from "./languageHold";
import { clearTrail, pushTrail, readTrail, TRAIL_SHOWN, type TrailChips, type TrailEntry } from "./trailStore";
import { EXPLORE_DEBOUNCE_MS, explorePanel, linesKey, useExploreRun, useLinesRun } from "./useExploreRun";
import s from "./ExplorePage.module.css";

const STOPPED_OLDER = "Stopped. The result below is from the query before.";
const STOPPED_NONE = "Stopped before it answered.";


const ChartView = lazy(() => import("../charts"));

/** A run that answered and whose text stayed this long goes into the trail. */
const TRAIL_SETTLE_MS = 2000;
/** The name, and the type only when the name does not already say it. */
const sourceLabel = (name: string, type: keyof typeof SOURCE_WORDS) =>
  name.toLowerCase().includes(type) ? name : `${name} · ${SOURCE_WORDS[type]}`;
const SOURCE_WORDS = { prometheus: "Prometheus-compatible", loki: "Loki", alertmanager: "Alertmanager" } as const;
/** Under this width the list folds away behind a button. */
const NARROW_QUERY = "(max-width: 959px)";
const ADD_FIRST = "Run a query first.";
const DEFAULT_PANEL_TITLE = "Explore query";
/** A text that can run: it reads as one query (balanced, and not several on separate lines). */
const runnable = (text: string) => quickCheck(text) === null && !severalQueries(text);

/**
 * The page. A view that changes under it (Back, Forward, the sidebar opening Explore on another
 * project) starts it again from that view; its own writes don't.
 */
export default function ExplorePage(props: MonitoringPageProps) {
  const { view, nav } = props;
  const written = useRef<MonitoringView | null>(null);
  const generation = useRef(0);
  if (written.current !== null && !equalMonitoringView(written.current, view)) generation.current++;
  written.current = view;
  const navRef = useRef(nav);
  navRef.current = nav;
  const write = useCallback((next: ExploreView) => {
    written.current = next;
    navRef.current.navigate(next, "replace");
  }, []);
  const explore: ExploreView = view.page === "explore" ? view : { page: "explore" };
  return <Explore key={generation.current} {...props} explore={explore} write={write} />;
}

interface ExploreProps extends MonitoringPageProps {
  explore: ExploreView;
  write(next: ExploreView): void;
}

function Explore({ explore, write, nav, tabId, replaceTabView, openInNewTab }: ExploreProps) {
  const operator = useCan("monitoring", "operator");
  const admin = useCan("monitoring", "admin");
  const tree = useMonitoringTree();
  const recent = useMemo(() => readRecent(), []);
  const reduced = usePrefersReducedMotion();
  const [projectId, setProjectId] = useState(explore.project);
  const [sourceId, setSourceId] = useState(explore.source);
  // On a project switch: the kind of source to keep when the same one isn't linked there.
  const [keepType, setKeepType] = useState<LinkOut["source_type"] | undefined>(undefined);
  const [expr, setExpr] = useState(explore.expr ?? "");
  const [time, setTime] = useState<TimeSpec>(() => exploreTime(explore.time));
  // Bumped by an explicit run (Ctrl+Enter, Try again, the trail): "now" is read again.
  const [tick, setTick] = useState(0);
  const [timeOpen, setTimeOpen] = useState(false);
  // The point-and-click builder (X2) and the list that feeds it.
  const [builder, setBuilder] = useState<ExploreBuilder>(EMPTY_BUILDER);
  // Bumped by each pick from the list: the chips start their fixed order again.
  const [pickSeq, setPickSeq] = useState(0);
  const [narrow, setNarrow] = useState(() => (typeof window.matchMedia === "function" ? window.matchMedia(NARROW_QUERY).matches : false));
  const [browseOpen, setBrowseOpen] = useState(false);
  // The Logs query field: `null` follows the Only chips; any edit makes it the user's own text.
  const [logsText, setLogsText] = useState<string | null>(explore.logs ?? null);
  // A window chosen on the chart, for the lines text, place and range it was chosen on.
  const [windowSel, setWindowSel] = useState<{ key: string; range: { start: number; end: number } } | null>(null);

  // Add to dashboard (X5): the dialog, and what the last add said.
  const [addOpen, setAddOpen] = useState(false);
  const [added, setAdded] = useState<Added | null>(null);
  const [addSeq, setAddSeq] = useState(0);
  const addButton = useRef<HTMLButtonElement>(null);
  const openAdd = useRef<() => void>(() => {});

  const heading = useRef<HTMLHeadingElement>(null);
  const queryField = useRef<HTMLTextAreaElement>(null);
  const timeButton = useRef<HTMLButtonElement>(null);
  const chartBox = useRef<HTMLDivElement>(null);
  const page = useRef<HTMLElement>(null);
  const listBox = useRef<HTMLDivElement>(null);
  // `b` asked for the list while it was folded away: it takes the keyboard once it exists.
  const wantList = useRef(false);
  const linesBox = useRef<HTMLElement>(null);
  const linesHeading = useRef<HTMLHeadingElement>(null);
  const showAll = useRef<HTMLButtonElement>(null);

  // --- project and source ---------------------------------------------------------------------
  // Opened from an address: a project or source it names that can't be found is said, never swapped for another.
  const [fromLink] = useState(explore.linked === true);
  const projectGone = fromLink && !!projectId && tree.data !== undefined && !tree.data.projects.some((p) => p.id === projectId);
  // From a pod, before anything is picked: the project that watches its cluster.
  const pod = explore.pod;
  const podProject = pod && tree.data?.projects.find((p) => p.cluster_id === pod.cluster)?.id;
  const project = tree.data && !projectGone ? defaultExploreProject({ project: projectId ?? podProject }, tree.data, recent) : null;
  const projectQuery = useQuery({ queryKey: projectKey(project ?? ""), queryFn: () => getProject(project as string), enabled: project !== null });
  const projectOut = project !== null && projectQuery.data?.id === project ? projectQuery.data : null;
  const sourceGone = fromLink && !!sourceId && projectOut !== null && !projectOut.links.some((l) => l.source_id === sourceId && isQueryable(l.source_type));
  const source = projectOut && !sourceGone ? defaultExploreSource(projectOut, sourceId, keepType) : null;
  // A link that names no source: the first source of the project that reads its language runs it.
  const fitted = useRef(false);
  useEffect(() => {
    if (!fromLink || fitted.current || !projectOut || explore.source) return;
    fitted.current = true;
    const from = textLanguage(expr);
    if (from === null || (source && languageOf(source.source_type) === from)) return;
    const fit = projectOut.links.find((l) => isQueryable(l.source_type) && languageOf(l.source_type) === from);
    if (fit) setSourceId(fit.source_id);
  }, [fromLink, projectOut, explore.source, expr, source]);
  const language: Language = source ? languageOf(source.source_type) : "PromQL";
  // A text in the other language is held (C1): nothing runs or is kept until it fits.
  const languageHold = useLanguageHold(source, expr);
  const { held, holding } = languageHold;
  const kind = source?.source_type === "loki" && !isLogQlMetric(expr) ? "logs" : "metrics";
  const projects = useMemo(() => [...(tree.data?.projects ?? [])].sort((a, b) => a.name.localeCompare(b.name)), [tree.data]);
  const projectName = projects.find((p) => p.id === project)?.name ?? projectOut?.name ?? "";

  // --- the run ---------------------------------------------------------------------------------
  const range = useMemo(
    () => resolveTime(time, Math.floor(Date.now() / 1000)) ?? (resolveTime(DEFAULT_EXPLORE_TIME, Math.floor(Date.now() / 1000)) as { start: number; end: number }),
    // A new text, place or explicit run reads "now" again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [time.from, time.to, expr, project, source?.source_id, tick],
  );
  const panelId = `explore:${tabId}`;
  // A log query has no chart: only its lines run (below), and this run stays idle.
  // A PromQL selector without a metric name may read every series the tool has: it runs only on request.
  const broad = language === "PromQL" && kind === "metrics" && !holding && broadSelector(expr);
  const { run, cancel, state } = useExploreRun({
    project: projectOut, source, expr, range, kind, panelId, timeText: timeLabel(time), enabled: kind !== "logs" && !holding,
    manual: broad,
  });
  // Once this very text has run there is nothing left to warn about.
  const waiting = broad && !(state.shown === "done" && state.expr === expr && state.timeText === timeLabel(time));
  const runNow = useCallback(() => { setTick((n) => n + 1); run(true); }, [run]);

  // --- the view: written a pause after a change; a replace keeps the keyboard where it is ---------
  const ready = tree.data !== undefined && (project === null || projectOut !== null);
  // The view change waiting for its pause, the last view written (or opened), and this page's tab.
  const pending = useRef<ExploreView | null>(null);
  const written = useRef<MonitoringView>(explore);
  const mountedTab = useRef(tabId);
  const logs = logsText ?? undefined;
  useEffect(() => {
    // A link whose project or source is gone writes nothing: the address keeps naming it until a pick is made.
    if (!ready || projectGone || sourceGone) return;
    const next: ExploreView = { page: "explore", time };
    if (project) next.project = project;
    if (source) next.source = source.source_id;
    if (expr) next.expr = expr;
    if (logs) next.logs = logs;
    if (pod) next.pod = pod;
    pending.current = next;
    const timer = setTimeout(() => {
      pending.current = null;
      written.current = next;
      write(next);
    }, EXPLORE_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [ready, projectGone, sourceGone, project, source, expr, time, logs, pod, write]);
  // Leaving before the pause is over (another tab, another app): the last change still goes to this
  // tab's own view, and only if that view is still the one this page wrote (not a page opened since).
  useEffect(() => () => {
    if (pending.current) replaceTabView?.(mountedTab.current, pending.current, written.current);
  }, [replaceTabView]);

  // --- the trail -------------------------------------------------------------------------------
  const [trailVersion, setTrailVersion] = useState(0);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const trail = useMemo(() => (project ? readTrail(project) : []), [project, trailVersion]);
  // Each entry keeps its source's name and kind, so a chip can still say where it ran (and in
  // which language) once the project no longer links that source.
  const projectLinks = projectOut?.links;
  // The chips that wrote the text in the field (set below, each render): kept with that text.
  const chipsNow = useRef<{ expr: string; chips: TrailChips } | null>(null);
  const record = useCallback((given: Omit<TrailEntry, "at">) => {
    if (!project || given.expr.trim() === "") return;
    const now = chipsNow.current;
    const entry = given.chips || now?.expr !== given.expr ? given : { ...given, chips: now.chips };
    const link = projectLinks?.find((l) => l.source_id === entry.sourceId && isQueryable(l.source_type));
    const named = link && (link.source_type === "prometheus" || link.source_type === "loki")
      ? { sourceName: link.source_name, sourceType: link.source_type }
      : {};
    pushTrail(project, { ...entry, ...named, at: Date.now() });
    setTrailVersion((n) => n + 1);
  }, [project, projectLinks]);
  // A run that answered with data, with its text left alone for two seconds, is worth keeping (an
  // empty, refused or failed run isn't: half-typed text ends that way). A log query's run is its
  // lines' (below).
  const hasSeries = (state.data?.series.length ?? 0) > 0;
  useEffect(() => {
    if (kind === "logs" || holding || state.status !== "done" || state.expr !== expr || !source || !hasSeries) return;
    const timer = setTimeout(() => record({ expr, sourceId: source.source_id }), TRAIL_SETTLE_MS);
    return () => clearTimeout(timer);
  }, [kind, holding, state.status, state.runId, state.expr, expr, source, hasSeries, record]);

  // What a pick from the trail did that the page doesn't show by itself (another source).
  const [switched, setSwitched] = useState<string | null>(null);
  const pickTrail = (entry: TrailEntry) => {
    setExpr(entry.expr);
    const here = entry.sourceId === source?.source_id;
    const other = here ? undefined : queryable.find((l) => l.source_id === entry.sourceId);
    setSwitched(other ? `Switched to ${other.source_name}.` : null);
    if (here || other) {
      record(entry);
      // It comes with its own source, so it fits: never held.
      languageHold.bring(entry.expr);
      if (other) setSourceId(other.source_id);
      bringChips(entry, !other);
      runNow();
      return;
    }
    // A source the project no longer links is never guessed at: the source shown stays, and a text
    // that doesn't fit it is held like any other (nothing runs, nothing is kept).
    followText(entry.expr);
    const from = entry.sourceType ? languageOf(entry.sourceType) : textLanguage(entry.expr);
    if (from !== null && from !== language) languageHold.hold(entry.expr, from);
    else runNow();
  };
  const clearAll = () => {
    if (!project) return;
    clearTrail(project);
    setTrailVersion((n) => n + 1);
    queryField.current?.focus();
  };

  // --- keys outside fields: q the query, t the time menu -----------------------------------------
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!pageLetter(e)) return;
      if (pressed("exploreQuery", e) && queryField.current) {
        e.preventDefault();
        queryField.current.focus();
      } else if (pressed("exploreTime", e) && timeButton.current) {
        e.preventDefault();
        if (!e.repeat) setTimeOpen(true);
      } else if (pressed("exploreBrowse", e)) {
        e.preventDefault();
        if (listBox.current) listBox.current.focus();
        else if (!e.repeat) { wantList.current = true; setBrowseOpen(true); }
      } else if (pressed("exploreAdd", e)) {
        e.preventDefault();
        if (!e.repeat) openAdd.current();
      } else if (pressed("exploreLogs", e) && linesBox.current) {
        e.preventDefault();
        // The line the list keeps active, else the section's heading: never <body>.
        const row = linesBox.current.querySelector<HTMLElement>('[role="listitem"][tabindex="0"]');
        (row ?? linesHeading.current)?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(NARROW_QUERY);
    const on = () => setNarrow(mq.matches);
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, []);
  useLayoutEffect(() => {
    if (wantList.current && listBox.current) {
      wantList.current = false;
      listBox.current.focus({ preventScroll: true });
    }
  });

  // The heading takes the keyboard when the page opens (unless the user is busy elsewhere).
  useEffect(() => { if (keyboardIsFree()) heading.current?.focus({ preventScroll: true }); }, []);

  // A part of the page that goes away with the keyboard on it (the failure's Try again, a trail
  // chip) hands it to the chart, the query or the heading: never to <body>.
  const lastFocused = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const last = lastFocused.current;
    if (!last || last.isConnected || document.activeElement !== document.body) return;
    lastFocused.current = null;
    (chartTarget() ?? queryField.current ?? heading.current)?.focus({ preventScroll: true });
  });
  const chartTarget = () => {
    const box = chartBox.current;
    return box ? (box.querySelector<HTMLElement>('[tabindex="0"]') ?? box) : null;
  };
  const leaveQuery = () => (chartTarget() ?? heading.current)?.focus();

  // --- recommendations: per second and a wider window rewrite the text -------------------------
  const owner = useMemo<DashboardOwner | null>(() => (projectOut ? { kind: "project", project: projectOut } : null), [projectOut]);
  const { catalog, loading: catalogLoading, error: catalogError, refresh: refreshCatalog } = useOwnerCatalog(owner);
  const recPanel = useMemo<PanelSpec>(() => {
    const p = explorePanel(panelId, expr, source, kind);
    // Explore draws lines it can't restyle: the stacking suggestion never applies here.
    return p.type === "timeseries" ? { ...p, options: { ...p.options, style: "area" } } : p;
  }, [panelId, expr, source, kind]);
  const recContext = useMemo(
    () => {
      // Only an answer about exactly this text, project and source: never one being replaced.
      const fresh = state.status === "done" && state.expr === expr && state.projectId === project && state.sourceId === (source?.source_id ?? null);
      return { panel: recPanel, data: fresh ? state.data : null, catalog, stepSeconds: fresh ? (state.step ?? 0) : 0, invalid: state.shown === "invalid" };
    },
    [recPanel, state.shown, state.status, state.expr, state.projectId, state.sourceId, state.data, state.step, expr, project, source, catalog],
  );
  // A metric the text names that this source's catalog (read whole, `ok`) doesn't list: said beside the run.
  const missingMetric = useMemo(() => {
    if (!catalog || !source || source.source_type !== "prometheus" || catalog.ownerKind !== "project") return null;
    if (catalog.sourceStates?.[source.source_id] !== "ok") return null;
    // Only an empty answer to this very text, project and source: a run that found series proves nothing missing.
    if (state.shown !== "done" || state.expr !== expr || state.data?.series.length !== 0) return null;
    if (state.projectId !== project || state.sourceId !== source.source_id) return null;
    const known = new Set(catalog.metrics.filter((m) => m.sourceId === null || m.sourceId === source.source_id).map((m) => m.name));
    const name = metricNames(expr).find((n) => !known.has(n));
    return name ? NO_SUCH_METRIC.replace("{name}", name).replace("{source}", source.source_name) : null;
  }, [catalog, source, project, state.shown, state.expr, state.data, state.projectId, state.sourceId, expr]);
  const applyRec = (apply: (p: PanelSpec) => PanelSpec): string | void => {
    const next = apply(recPanel).queries[0]?.expr;
    if (next === undefined || next === expr) return;
    // The hand-written text stays in the trail, if it answered.
    if (source && endedDone(expr)) record({ expr, sourceId: source.source_id });
    setExpr(next);
    followText(next);
    runNow();
  };

  // --- browse: the list and the chips write the text through the builder ------------------------
  const browseMode = source?.source_type === "loki" ? "streams" : "metrics";
  const metrics = useMemo(
    () => (catalog && browseMode === "metrics" ? browseMetrics(catalog).filter((m) => m.sourceId === null || m.sourceId === source?.source_id) : []),
    [catalog, browseMode, source?.source_id],
  );
  const streams = useMemo(
    () => (catalog && browseMode === "streams"
      ? catalog.streams.filter((st) => (st.sourceId === null || st.sourceId === source?.source_id) && writableLabel(st.name))
      : []),
    [catalog, browseMode, source?.source_id],
  );
  const metricExample = useMemo(() => {
    const m = metrics.find((x) => !x.name.includes("{"));
    return m ? (m.kind === "counter" ? `rate(${m.name}[5m])` : m.name) : undefined;
  }, [metrics]);
  /** `keyed`: a chip picked with the keyboard is an explicit run, kept on its answer like Ctrl+Enter. */
  const applyBuilder = (action: BuilderAction, keyed = false) => {
    const next = builderReducer(builder, action);
    const text = builderQuery(next, metrics, streams);
    // A name the writers refuse leaves the text alone.
    if (text === null) return;
    // Text the chips didn't write is kept in the trail before they replace it, if it answered.
    if (source && text !== expr && endedDone(expr) && (builder.detached || !builderActive(builder))) {
      record({ expr, sourceId: source.source_id });
    }
    if (action.type === "pickMetric" || action.type === "pickStream") setPickSeq((n) => n + 1);
    // A chip is a new query: what the last trail pick switched no longer describes it.
    setSwitched(null);
    setBuilder(next);
    // The same text again has nothing to run.
    if (text === expr) return;
    setExpr(text);
    if (keyed && source) {
      const logs = source.source_type === "loki" && !isLogQlMetric(text);
      explicit.current = { expr: text, sourceId: source.source_id, after: logs ? lines.runId : state.runId, logs };
    }
    runNow();
  };
  // A pick from the trail brings back the chips that wrote it (and with them its linked logs). A
  // text no chips wrote clears them (unless they write it now): nothing was edited by hand.
  function bringChips(entry: TrailEntry, sameList: boolean) {
    const c = entry.chips;
    if (c) {
      setBuilder({ metric: c.metric, stream: c.stream, split: c.split, only: c.only, detached: false });
      setLogsText(c.logs ?? null);
      setPickSeq((n) => n + 1);
    } else if (!sameList || !isAttached(builder, entry.expr, metrics, streams)) {
      setBuilder(EMPTY_BUILDER);
    }
  }
  // The chips follow the text: a hand edit detaches them, and their own query typed again attaches them.
  function followText(text: string) {
    setBuilder((b) => {
      if (!builderActive(b)) return b;
      if (isAttached(b, text, metrics, streams)) return b.detached ? { ...b, detached: false } : b;
      return builderReducer(b, { type: "typed" });
    });
  }
  const onType = (text: string) => {
    setExpr(text);
    setSwitched(null);
    followText(text);
  };
  const pickedMetric = builder.metric === null ? null : (metrics.find((m) => m.name === builder.metric) ?? null);
  const chipsShown = builder.stream || pickedMetric !== null;
  // Label values are read for a range that stays put while the text changes.
  const labelRange = useMemo(
    () => resolveTime(time, Math.floor(Date.now() / 1000)) ?? (resolveTime(DEFAULT_EXPLORE_TIME, Math.floor(Date.now() / 1000)) as { start: number; end: number }),
    [time.from, time.to, builder.metric, project, source?.source_id],
  );
  // A big source's catalog lists no labels per metric: the picked metric's are asked for on their own.
  // A histogram or summary has no series under its family name: metricMatch adds the suffix.
  const match = pickedMetric && pickedMetric.labels.length === 0 ? metricMatch(pickedMetric) : null;
  const unlisted = project && source && match !== null && !builder.stream
    ? { projectId: project, sourceId: source.source_id, match, start: labelRange.start, end: labelRange.end }
    : null;
  const asked = useQuery({
    queryKey: ["monitoring", "labelValues", "names", unlisted], enabled: unlisted !== null, retry: false,
    queryFn: ({ signal }) => labelNames(unlisted!, signal),
  });
  const metricLabels = unlisted ? (asked.data?.values.filter((l) => l !== "__name__") ?? []) : (pickedMetric?.labels ?? []);
  const chipLabels = builder.stream ? streams.map((st) => st.name) : metricLabels.filter((l) => l !== "le" && l !== "quantile");
  const read = project && source && pickedMetric && !builder.stream
    ? { projectId: project, sourceId: source.source_id, metric: { ...pickedMetric, labels: metricLabels }, start: labelRange.start, end: labelRange.end }
    : null;
  const known = builder.stream ? Object.fromEntries(streams.map((st) => [st.name, st.values])) : null;
  // Logs: values that go with the chosen ones are read from the source, like the metrics' (R7).
  const readLogs = project && source && builder.stream ? { projectId: project, sourceId: source.source_id, start: labelRange.start, end: labelRange.end } : null;

  const [refreshing, setRefreshing] = useState(false);
  const [chipsSeq, setChipsSeq] = useState(0); // remounts the label chips so they read the new list (CA-92)
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  const refreshList = () => {
    if (refreshing) return;
    setRefreshing(true);
    setRefreshError(null);
    refreshCatalog().then(
      () => { if (alive.current) { setRefreshing(false); setChipsSeq((n) => n + 1); } },
      (err: unknown) => { if (alive.current) { setRefreshing(false); setRefreshError(failure(err, "try again")); } },
    );
  };

  // --- the log lines on the same time line (X3) ------------------------------------------------
  const logsMode = source?.source_type === "loki";
  const linesSource = logsMode ? source : (projectOut?.links.find((l) => l.source_type === "loki") ?? null);
  const lokiLabels = useMemo(
    () => (catalog && linesSource
      ? catalog.streams.filter((st) => st.sourceId === null || st.sourceId === linesSource.source_id).map((st) => st.name)
      : []),
    [catalog, linesSource],
  );
  // The empty boxes show an example from what the source really has; nothing loaded, no example.
  const logExample = useMemo(() => {
    // A plain value reads as an example; an id or a very long name does not, so those come last.
    const plain = (v: string) => v.length <= 30 && !/[0-9a-f]{8}-[0-9a-f]{4}/i.test(v);
    const mine = (catalog?.streams ?? []).filter((x) => (x.sourceId === null || x.sourceId === linesSource?.source_id) && writableLabel(x.name) && x.values.length > 0);
    const st = mine.find((x) => x.values.some(plain)) ?? mine[0];
    return st ? `{${st.name}=${quoteValue(st.values.find(plain) ?? st.values[0])}}` : undefined;
  }, [catalog, linesSource]);
  // The Only chips' labels that Loki has, written by the Task 5 writer (F16).
  // A project that watches another cluster may have a pod of the same name: not this one.
  const podSeen = !projectOut?.cluster_id || projectOut.cluster_id === pod?.cluster;
  const linked = logsMode ? null
    : builder.metric !== null ? linkedLogSelector(builder.only, lokiLabels)
    : pod && podSeen ? podLogSelector(pod, lokiLabels) : null;
  // A log line that names a pod opens it, in the cluster this project watches.
  const podCluster = projectOut?.cluster_id ?? pod?.cluster;
  const podHref = useCallback((labels: Record<string, string>) => linePodHash(podCluster, labels), [podCluster]);
  const fieldText = logsText ?? linked ?? "";
  // An emptied field (or one of only spaces) follows the chips again.
  const editLogs = (text: string) => setLogsText(text.trim() === "" ? null : text);
  const linesText = logsMode ? expr : fieldText;
  // The next shorter range for lines that ran out of time: 6 hours, or 1 hour when it is 6 or less.
  const spanNow = resolveTime(time, Math.floor(Date.now() / 1000));
  const spanSeconds = spanNow ? spanNow.end - spanNow.start : 0;
  const shortPreset = spanSeconds > 3600 ? TIME_PRESETS.find((p) => p.from === (spanSeconds > 6 * 3600 ? "now-6h" : "now-1h")) : undefined;
  const shorter = shortPreset ? { label: shortPreset.label, pick: () => setTime({ from: shortPreset.from, to: "now" }) } : undefined;
  // An opened line's label: narrow the query that listed it (a stream label inside the selector, any other behind it).
  const labelWhy = (key: string, value: string, mode: LabelMode) => {
    const next = withLabel(linesText, key, value, mode, lokiLabels.includes(key));
    return next === null ? "This is the only label in the query" : next === linesText.trim() ? "The query already has this value" : null;
  };
  const labelLine = (key: string, value: string, mode: LabelMode) => {
    const next = withLabel(linesText, key, value, mode, lokiLabels.includes(key));
    if (next === null || next === linesText.trim()) return;
    // The opened line goes away with the click; keep focus on the lines section, not the page.
    linesHeading.current?.focus({ preventScroll: true });
    if (!logsMode) { editLogs(next); return; }
    if (source && endedDone(expr)) record({ expr, sourceId: source.source_id });
    setSwitched(null);
    setExpr(next);
    followText(next);
    runNow();
  };
  // Only a held query in the Loki source's own field lists nothing (P24); under a Prometheus source
  // the Log lines box holds LogQL of its own, and runs the text it shows (Q15).
  const heldLines = holding && logsMode;
  const metricQuery = !heldLines && linesText.trim() !== "" && isLogQlMetric(linesText);
  const linesQuery = metricQuery || heldLines ? "" : linesText;
  // A text that can't run is never named: the section says only what is wrong with it. Else the
  // whole text that runs is named, line filters and all.
  const linesNamed = linesQuery.trim() === "" || !runnable(linesQuery) ? null : linesQuery.trim();
  // The lines' whole range stays put while only the metric text changes; a new lines text, place or
  // explicit run reads "now" again, so the lines always cover the time their label names.
  const linesRange = useMemo(
    () => resolveTime(time, Math.floor(Date.now() / 1000)) ?? (resolveTime(DEFAULT_EXPLORE_TIME, Math.floor(Date.now() / 1000)) as { start: number; end: number }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [time.from, time.to, tick, project, linesSource?.source_id, linesQuery],
  );
  const linesFor = linesKey({ project: projectOut, source: linesSource, query: linesQuery, range: linesRange });
  // A window belongs to the text, place and range it was chosen on: any change shows all again.
  const chosen = windowSel !== null && windowSel.key === linesFor ? windowSel.range : null;
  const { state: lines, retry: retryLines, cancel: cancelLines } = useLinesRun({
    project: projectOut, source: linesSource, query: linesQuery, range: linesRange, window: chosen, timeText: timeLabel(time),
  });
  const linesCurrent = lines.key === linesFor
    && (lines.window === null ? chosen === null : chosen !== null && lines.window.start === chosen.start && lines.window.end === chosen.end);
  // Cancel: the answer left on screen may belong to an older text, so it is dimmed and says so. It
  // goes away when a run starts or the text, range or place changes (the key no longer matches).
  const runKey = kind === "logs" ? linesFor : `${expr}|${timeLabel(time)}`;
  const [stopped, setStopped] = useState<string | null>(null);
  const runStatus = kind === "logs" ? lines.status : state.status;
  useEffect(() => { if (runStatus === "running") setStopped(null); }, [runStatus]);
  const answerShown = kind === "logs" ? lines.shown === "done" : state.shown === "done";
  const answerCurrent = kind === "logs" ? linesCurrent : state.expr === expr && state.timeText === timeLabel(time);
  const stoppedNote = stopped === runKey && !(answerShown && answerCurrent)
    ? (answerShown ? STOPPED_OLDER : STOPPED_NONE) : null;
  // A failure of another text stays out of sight while the stopped note is up (the note speaks for the run just stopped).
  const oldFailure = stoppedNote !== null && (kind === "logs" ? lines.shown === "failed" && !linesCurrent : state.shown === "failed" && !answerCurrent);
  const stopRun = () => { setStopped(runKey); (kind === "logs" ? cancelLines : cancel)(); };
  // A log query's lines that answered, with the text left alone for two seconds, go into the trail.
  const hasLines = lines.lines.length > 0;
  useEffect(() => {
    if (kind !== "logs" || !source || !linesCurrent || lines.status !== "done" || linesQuery !== expr || !hasLines) return;
    const timer = setTimeout(() => record({ expr, sourceId: source.source_id }), TRAIL_SETTLE_MS);
    return () => clearTimeout(timer);
  }, [kind, source, linesCurrent, lines.status, lines.runId, linesQuery, expr, hasLines, record]);

  // Whether this text's last run on this page, project and source ended `done` (P24): only then is
  // a text kept in the trail by a path that runs nothing itself.
  function endedDone(text: string): boolean {
    if (!source || !project || holding) return false;
    if (kind === "logs") {
      if (lines.shown !== "done" || lines.key === null) return false;
      const [p, src, q] = JSON.parse(lines.key) as [string | null, string | null, string];
      return p === project && src === source.source_id && q === text;
    }
    return state.shown === "done" && state.expr === text && state.projectId === project && state.sourceId === source.source_id;
  }
  // Ctrl+Enter: the run it starts is kept when it answers, empty or not; never at the press.
  const explicit = useRef<{ expr: string; sourceId: string; after: number; logs: boolean } | null>(null);
  useEffect(() => {
    const want = explicit.current;
    if (!want) return;
    if (want.expr !== expr || want.sourceId !== source?.source_id || holding) { explicit.current = null; return; }
    const ran = want.logs ? lines : state;
    if (ran.runId <= want.after) return;
    if (ran.status === "done") {
      explicit.current = null;
      record({ expr: want.expr, sourceId: want.sourceId });
    } else if (ran.status === "invalid" || ran.status === "failed") {
      explicit.current = null;
    }
  }, [state, lines, expr, source, holding, record]);
  const runExplicitly = () => {
    if (source && !holding && runnable(expr)) {
      explicit.current = { expr, sourceId: source.source_id, after: kind === "logs" ? lines.runId : state.runId, logs: kind === "logs" };
    }
    runNow();
    if (kind === "logs") retryLines();
  };
  // No Loki in the project: no section and no ticks.
  const linesShown = projectOut !== null && linesSource !== null;
  const linesOn = linesShown && linesNamed !== null;
  const marks = useMemo(
    () => (linesShown && lines.marksFor === linesFor ? logMarks(lines.marks) : []),
    [linesShown, lines.marksFor, lines.marks, linesFor],
  );
  // A window from the keyboard leaves it on the chart: more Shift+arrows adjust it, and Esc shows
  // all again. The lines' status line says which window is shown.
  const onSelectWindow = useCallback((range: { start: number; end: number } | null) => {
    if (range === null) { setWindowSel(null); return; }
    setWindowSel({ key: linesFor, range });
  }, [linesFor]);
  const zoomToWindow = () => {
    if (chosen) setTime(zoomedTime(chosen).time);
    setWindowSel(null);
  };
  const showAllLines = () => {
    // Show all leaves with the click: the keyboard goes to the chart, never <body>.
    (chartTarget() ?? linesHeading.current)?.focus({ preventScroll: true });
    setWindowSel(null);
  };

  // --- add to dashboard -------------------------------------------------------------------------
  // Only a text that reads as a query can be added. What the builder wrote names the panel.
  // A log query is judged by its lines' run, any other by the main run.
  const refusedNow = kind === "logs"
    ? linesCurrent && lines.status === "invalid"
    : state.shown === "invalid" && state.expr === expr;
  const canAdd = operator && source !== null && expr.trim() !== "" && runnable(expr) && !refusedNow && !holding;
  const builderWrote = builderActive(builder) && !builder.detached;
  chipsNow.current = builderWrote
    ? { expr, chips: { metric: builder.metric, stream: builder.stream, split: builder.split, only: builder.only, ...(logsText ? { logs: logsText } : {}) } }
    : null;
  const panelKind = kind;
  const defaultPanelTitle = (() => {
    if (panelKind === "logs") return `Logs from ${logSelector(expr) ?? expr.trim()}`.slice(0, 120);
    const metric = builderWrote && pickedMetric ? pickedMetric.name : firstMetric(expr);
    if (!metric) return DEFAULT_PANEL_TITLE;
    const title = humanTitle(metric);
    // A rate is not the count the metric's name says.
    const perSecond = /\b(rate|irate)\(/.test(expr) && !expr.includes("histogram_quantile(") && !/\)\s*\//.test(expr) && !title.endsWith("per second");
    return perSecond ? `${title} per second` : title;
  })();
  openAdd.current = () => { if (canAdd && !addOpen) setAddOpen(true); };
  // A new text (or project) is another question: what was said about the last add no longer fits.
  useEffect(() => { setAdded(null); }, [expr, project]);

  // --- what is drawn -------------------------------------------------------------------------
  const drawPanel = useMemo(
    () => state.panel ?? explorePanel(panelId, state.expr ?? expr, source, state.kind ?? kind),
    [state.panel, panelId, state.expr, expr, source, state.kind, kind],
  );
  const lastGoodPanel = state.lastGood?.panel ?? null;
  // An empty metric answer: why, about the request whose answer is shown, once the check proves it.
  // A log query says it under its lines instead.
  const emptyShown = state.shown === "done" && state.data?.state === "empty" && state.kind === "metrics";
  const emptyType = state.panel?.queries[0]?.source.type;
  const emptyReason = useEmptyReason(emptyShown && state.request && (emptyType === "prometheus" || emptyType === "loki")
    ? { sourceType: emptyType, request: state.request, range: state.range ?? undefined }
    : null);
  let result: ReactNode = null;
  if (kind === "logs") {
    // A log query: no chart, no last good result. The Log lines section is the whole answer.
  } else if (state.shown === "done" && state.data && state.range) {
    const empty = state.data.state === "empty";
    const started = empty ? null : dataStarts(state.data.series, state.range);
    result = empty ? (
      emptyReason
        ? <p className={`${s.note} ${s.reason}`} data-empty-reason="">{emptyReason}</p>
        : <p className={s.note}>{PANEL_COPY.empty}</p>
    ) : (
      <>
        {state.data.state === "partial" && state.data.problems[0] && <p className={s.partial}>{state.data.problems[0]}</p>}
        <div ref={chartBox} className={`${s.chartBox} ${stoppedNote ? s.dim : ""}`} data-explore-chart="" data-dim={stoppedNote ? "true" : "false"} tabIndex={-1}>
          <Suspense fallback={<p className={s.note}>{PANEL_COPY.loading}</p>}>
            <ChartView panel={drawPanel} data={state.data} range={state.range} animate={!reduced} changeId={state.runId}
              selection={linesOn ? chosen : undefined} onSelect={linesOn ? onSelectWindow : undefined} marks={linesShown ? marks : undefined}
              step={state.step ?? undefined} />
          </Suspense>
        </div>
        {started && <p className={s.dataStarts}>{started}</p>}
      </>
    );
  } else if (state.shown === "invalid" && state.lastGood && lastGoodPanel) {
    result = (
      <figure className={s.lastGood} data-last-good="">
        <figcaption className={s.lastGoodCaption}>
          <span className={s.lastGoodLabel}>Last good result</span>
          <code className={s.lastGoodQuery}>{state.lastGood.expr}</code>
        </figcaption>
        <div ref={chartBox} className={`${s.chartBox} ${s.dim}`} data-explore-chart="" data-dim="true" tabIndex={-1}>
          <Suspense fallback={<p className={s.note}>{PANEL_COPY.loading}</p>}>
            <ChartView panel={lastGoodPanel} data={state.lastGood.data} range={state.lastGood.range} animate={false} changeId={0} />
          </Suspense>
        </div>
      </figure>
    );
  } else if (state.shown === "failed" && !oldFailure) {
    result = (
      <div className={s.failure} role="group" aria-labelledby="explore-failure-title">
        <h2 id="explore-failure-title" className={s.failureTitle}>{FAILED_TITLE[state.failure ?? "error"]}</h2>
        {state.message && <p className={s.failureReason}>{state.message}</p>}
        <button type="button" className={s.retry} onClick={runNow}>Try again</button>
      </div>
    );
  }

  // --- the page ------------------------------------------------------------------------------
  const noProjects = tree.data !== undefined && tree.data.projects.length === 0;
  const queryable = projectOut ? projectOut.links.filter((l) => isQueryable(l.source_type)) : [];
  const noSources = projectOut !== null && queryable.length === 0;
  const working = projectOut !== null && !noSources;
  const shown = trail.slice(-TRAIL_SHOWN);
  // The chip for the query in the field, when it ran on the source shown (one chip per text).
  const fieldKey = trailKey({ expr });
  const current = source && shown.some((e) => e.sourceId === source.source_id && trailKey(e) === fieldKey) ? fieldKey : "";
  const sourceNames = Object.fromEntries(queryable.map((l) => [l.source_id, l.source_name]));
  const heldNote = holding && held && source
    ? heldWords(held, source.source_name, language)
    : null;
  const clearHeld = () => {
    onType("");
    queryField.current?.focus();
  };

  return (
    <section
      ref={page}
      className={s.page}
      aria-labelledby="explore-title"
      onFocus={(e) => { lastFocused.current = e.target as HTMLElement; }}
      onBlur={(e) => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node)) lastFocused.current = null; }}
    >
      <header className={s.header}>
        <h1 id="explore-title" ref={heading} tabIndex={-1} className={s.title}>Explore</h1>
        {!noProjects && tree.data && (
          <div className={s.controls}>
            <label className={s.field}>
              <span className={s.fieldLabel}>Project</span>
              <select className={s.select} value={project ?? ""}
                onChange={(e) => {
                  // The same source if the new project links it, else one of the same kind (C1).
                  setProjectId(e.target.value);
                  setSourceId(source?.source_id);
                  setKeepType(source?.source_type);
                  setBuilder(EMPTY_BUILDER);
                  setLogsText(null);
                  setAdded(null);
                  setSwitched(null);
                }}>
                {projectGone && <option value="" disabled>Pick a project</option>}
                {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </label>
            {working && projectOut && (
              <label className={s.field}>
                <span className={s.fieldLabel}>Source</span>
                <select className={s.select} value={source?.source_id ?? ""} onChange={(e) => { setSourceId(e.target.value); setBuilder(EMPTY_BUILDER); setSwitched(null); }}>
                  {sourceGone && <option value="" disabled>Pick a source</option>}
                  {queryable.map((l) => (
                    <option key={l.source_id} value={l.source_id}>{sourceLabel(l.source_name, l.source_type)}</option>
                  ))}
                </select>
              </label>
            )}
            {working && (
              <TimeRangePicker time={time} open={timeOpen} buttonRef={timeButton}
                onOpen={() => setTimeOpen(true)}
                onClose={(restore) => { setTimeOpen(false); if (restore) timeButton.current?.focus(); }}
                onPick={(t) => { setTime(t); setTimeOpen(false); timeButton.current?.focus(); }} />
            )}
            {working && <CopyLink title="Copy a link to this view: the query, project, source and time range" />}
            {working && (
              <button ref={addButton} type="button" className={`${s.add} okx-btn`} aria-keyshortcuts="a" aria-disabled={canAdd ? undefined : "true"}
                title={canAdd ? undefined : operator ? ADD_FIRST : NEEDS_OPERATOR} onClick={() => openAdd.current()}>
                Add to dashboard
              </button>
            )}
          </div>
        )}
      </header>
      {working && (
        // A row of its own under the header, always there: the note never makes the header reflow.
        <div className={s.addRow} data-explore-added="">
          <span className={s.addStatus} role="status">
            {added && (
              // Keyed by the add, so each new message settles in; the empty region never does.
              <span key={addSeq} className={s.addMessage}>
                <span className={s.addTitle} title={`Added to "${added.title}".`}>{`Added to "${added.title}".`}</span>
                <button type="button" className={s.addOpen} onClick={() => openInNewTab({ page: "dashboard", id: added.id })}>Open dashboard</button>
              </span>
            )}
          </span>
        </div>
      )}

      {addOpen && projectOut && source && (
        <AddToDashboard project={projectOut} source={source} expr={expr} kind={panelKind} defaultTitle={defaultPanelTitle}
          unit={builderWrote && pickedMetric ? guessUnit(pickedMetric) : "none"} restoreFocusTo={addButton}
          onCancel={() => setAddOpen(false)}
          onAdded={(done) => {
            // The query that was added is worth keeping in the trail, if it answered here.
            if (endedDone(expr)) record({ expr, sourceId: source.source_id });
            setAdded(done);
            setAddSeq((n) => n + 1);
            setAddOpen(false);
          }} />
      )}

      {tree.data === undefined && <p className={s.note} role="status">{tree.isError ? "Couldn't load your projects. Try again from the sidebar." : "Loading projects…"}</p>}

      {noProjects && (
        <div className={s.empty}>
          <p className={s.emptyText}>Explore reads the sources of a project. Set up a project first.</p>
          {admin && <button type="button" className={s.primary} onClick={() => nav.navigate({ page: "setup" }, "push")}>Set up a project</button>}
        </div>
      )}

      {noSources && projectOut && (
        <div className={s.empty}>
          <p className={s.emptyText}>{projectOut.links.length === 0 ? `${projectOut.name} has no sources yet. Add one on the project page.` : `${projectOut.name} has no source Explore can query. Add a Prometheus-compatible or Loki source on the project page.`}</p>
          <button type="button" className={s.primary} onClick={() => nav.navigate({ page: "project", id: projectOut.id }, "push")}>
            {`Open ${projectOut.name}`}
          </button>
        </div>
      )}

      {(projectGone || sourceGone) && (
        <div className={s.empty} role="alert" data-link-missing="">
          <p className={s.emptyText}>{projectGone
            ? "The project in this link is gone, or you can't open it. The query is kept here. Pick a project to run it."
            : "The source in this link is gone, or this project doesn't link it any more. The query is kept here. Pick a source to run it."}</p>
          {expr && <pre className={s.heldQuery}>{expr}</pre>}
        </div>
      )}

      {project !== null && projectOut === null && projectQuery.isError && (
        <p className={s.note} role="alert">{`Couldn't read ${projectName || "this project"}. Pick it again, or try again later.`}</p>
      )}

      {working && (
        <div className={s.shell}>
          {narrow && (
            <button type="button" className={s.browseToggle} aria-expanded={browseOpen} aria-controls="explore-browse"
              onClick={() => setBrowseOpen((o) => !o)}>
              {browseMode === "metrics" ? "Metrics" : "Log streams"}
            </button>
          )}
          {(!narrow || browseOpen) && (
            <aside id="explore-browse" className={s.browse}>
              {/* A hand-edited query isn't the list's pick: nothing shows as chosen. */}
              <BrowseList ref={listBox} mode={browseMode} sourceId={source?.source_id ?? ""} sourceName={source?.source_name ?? ""}
                metrics={metrics} streams={streams}
                selectedMetric={builder.detached ? null : builder.metric} selectedStreams={builder.stream && !builder.detached ? builder.only : {}}
                loading={catalogLoading && catalog === null} error={catalogError}
                problems={catalog?.problems ?? []}
                answered={!!source && catalog?.sourceStates?.[source.source_id] === "ok"}
                notes={catalog ? (browseMode === "streams" ? catalog.notesBy.loki : catalog.notesBy.prometheus) : []}
                streamWindowSeconds={catalog?.streamWindowSeconds ?? null} builtAt={catalog?.builtAt ?? null}
                refreshing={refreshing} refreshError={refreshError} onRefresh={refreshList}
                onPickMetric={(metric) => applyBuilder({ type: "pickMetric", metric })}
                onPickStream={(label, value) => applyBuilder({ type: "pickStream", label, value })} />
            </aside>
          )}
          <div className={s.work}>
          <div className={s.card}>
            {pod && <PodStrip pod={pod} seen={podSeen} />}
            <QueryBar ref={queryField} expr={expr} language={language} example={language === "LogQL" ? logExample : metricExample} onChange={onType} onRun={runExplicitly} onLeave={leaveQuery} />
            {chipsShown && (
              <LabelChips key={`${pickSeq}-${chipsSeq}-${chipLabels.length > 0}`} builder={builder} labels={chipLabels} loki={lokiLabels} known={known} read={read} logs={readLogs}
                onSplit={(label, keyed) => applyBuilder({ type: "split", label }, keyed)}
                onOnly={(label, value, keyed) => applyBuilder({ type: "only", label, value }, keyed)} />
            )}
            {/* The labels of a metric the catalog did not list were asked for and did not come: say so, and let them be asked again. */}
            {unlisted !== null && asked.isError && (
              <p className={s.note} role="status">
                {`Couldn't read the labels of ${builder.metric ?? "this metric"}. `}
                <button type="button" className={s.retry} onClick={() => { void asked.refetch(); }}>Try again</button>
              </p>
            )}
            {/* Always there (empty while the query names its metric), so the warning is read when it comes. */}
            <div className={waiting ? s.held : undefined} data-explore-broad="">
              <p className={s.heldText} role="status">{waiting ? BROAD_QUERY : ""}</p>
              {waiting && <button type="button" className={s.retry} onClick={runExplicitly}>Run it</button>}
            </div>
            <div className={stoppedNote && answerShown ? s.dim : undefined}>
              {!oldFailure && <MetaLine state={state} expr={expr} kind={kind} language={language} narrow={narrow} onCancel={stopRun} lines={kind === "logs" ? lines : undefined} missing={kind === "logs" ? null : missingMetric} />}
            </div>
            {/* Always there, like the notes around it, so the stop is read when it comes. */}
            <div className={stoppedNote ? s.held : undefined} data-explore-stopped="">
              <p className={s.heldText} role="status">{stoppedNote ?? ""}</p>
              {stoppedNote && <button type="button" className={s.retry} onClick={runExplicitly}>Run it</button>}
            </div>
            {/* The live region is always there (empty while nothing is held), so the note is read when it comes. */}
            <div className={heldNote ? s.held : undefined} data-explore-held="">
              <p className={s.heldText} role="status">{heldNote ?? ""}</p>
              {heldNote && <button type="button" className={s.retry} onClick={clearHeld}>Clear the query</button>}
            </div>
            <RecommendationBar context={recContext} scope={`explore:${project}`} onApply={applyRec}
              onDone={() => queryField.current?.focus()} />
            <div className={s.result}>{result}</div>
            {pod && podSeen && (
              <PodMemory pod={pod} project={projectOut} time={time} tick={tick} tabId={tabId} reduced={reduced} />
            )}
            {linesShown && linesSource && (
              <div className={stoppedNote && kind === "logs" && answerShown ? s.dim : undefined}>
              <LinkedLogs ref={linesBox} headingRef={linesHeading} showAllRef={showAll}
                mode={logsMode ? "logs" : "metrics"} sourceName={linesSource.source_name}
                example={logExample} field={logsMode ? undefined : { value: fieldText, onChange: editLogs }} chips={chipsShown && chipLabels.length > 0}
                query={linesNamed} metricQuery={metricQuery} state={lines} current={linesCurrent}
                window={chosen} range={linesRange} onShowAll={showAllLines} onZoom={zoomToWindow} onRetry={retryLines} shorter={shorter} onLabel={labelLine} labelWhy={labelWhy} podHref={podHref} />
              </div>
            )}
          </div>
          <Trail entries={shown} currentKey={current} sourceId={source?.source_id ?? null} sourceNames={sourceNames} note={switched}
            onPick={pickTrail} onClear={clearAll} />
          </div>
        </div>
      )}
    </section>
  );
}
