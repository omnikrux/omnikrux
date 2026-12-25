// Explore opened from a pod: the way back to it, and its memory beside whatever is being queried.

import { lazy, Suspense, useMemo } from "react";
import { podMemoryExpr } from "../../podExplore";
import { podHash, type PodRef } from "../../route";
import type { ProjectOut } from "../api/types";
import { PANEL_COPY } from "../dashboards/grid/PanelState";
import type { TimeSpec } from "../dashboards/schema";
import { resolveTime, timeLabel } from "../dashboards/time";
import { DEFAULT_EXPLORE_TIME } from "./exploreDefaults";
import { explorePanel, useExploreRun } from "./useExploreRun";
import s from "./ExplorePage.module.css";

const ChartView = lazy(() => import("../charts/ChartView"));

export function PodStrip({ pod, seen }: { pod: PodRef; seen: boolean }) {
  return (
    <p className={s.podStrip}>
      <span>Pod <code>{pod.name}</code> in {pod.namespace}</span>
      <a href={podHash(pod)}>Back to the pod</a>
      {!seen && <strong role="status">This project watches another cluster: what it shows is not this pod.</strong>}
    </p>
  );
}

export function PodMemory({ pod, project, time, tick, tabId, reduced }: {
  pod: PodRef; project: ProjectOut | null; time: TimeSpec; tick: number; tabId: string; reduced: boolean;
}) {
  const source = project?.links.find((l) => l.source_type === "prometheus") ?? null;
  const range = useMemo(
    () => resolveTime(time, Math.floor(Date.now() / 1000)) ?? (resolveTime(DEFAULT_EXPLORE_TIME, Math.floor(Date.now() / 1000)) as { start: number; end: number }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [time.from, time.to, tick, source?.source_id],
  );
  const expr = podMemoryExpr(pod);
  const panelId = `explore-mem:${tabId}`;
  const { state } = useExploreRun({ project, source, expr, range, kind: "metrics", panelId, timeText: timeLabel(time), enabled: source !== null });
  const panel = useMemo(() => {
    const p = explorePanel(panelId, expr, source, "metrics");
    return p.type === "timeseries" ? { ...p, title: "Memory of this pod", options: { ...p.options, unit: "bytes" as const } } : p;
  }, [panelId, expr, source]);
  if (!source) return null;
  return (
    <section className={s.podMemory} aria-label="Memory of this pod">
      <h2>Memory of this pod</h2>
      {state.shown === "done" && state.data && state.range && state.data.state !== "empty" ? (
        <div className={s.chartBox}>
          <Suspense fallback={<p className={s.note}>{PANEL_COPY.loading}</p>}>
            <ChartView panel={panel} data={state.data} range={state.range} animate={!reduced} changeId={state.runId} />
          </Suspense>
        </div>
      ) : (
        <p className={s.note}>{state.shown === "done" ? PANEL_COPY.empty : state.message ?? PANEL_COPY.loading}</p>
      )}
    </section>
  );
}
