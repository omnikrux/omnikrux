import { useId, useMemo, type CSSProperties, type MouseEvent } from "react";
import { mayMixClusters, mixedLinkWords } from "../alerts/rules/clusterWarning";
import { useMonitoringQuery } from "../api/query";
import type { HealthOut, LinkOut, ProjectOut, QueryResponse, TreeOut } from "../api/types";
import { unreachableCluster } from "../projects/unreachable";
import { sortLinks, stateWords } from "../sources/sourceLabels";
import { ageNote, firingWords, kindLine, projectDot, stateOf, type Health } from "./ProjectCard";
import s from "./MonitoringHome.module.css";

const HOURS = 6;
const STEP = 300;

/** How the sources of a project read: counts of up and down, "not checked" for the rest. */
export function sourcesWords(links: LinkOut[], health: Health): { text: string; tone: "ok" | "bad" | "mixed" | "none" } {
  if (links.length === 0) return { text: "No sources yet", tone: "none" };
  const n = { up: 0, down: 0, unknown: 0 };
  for (const l of links) n[stateOf(health[l.source_id])] += 1;
  const parts = [n.up && `${n.up} up`, n.down && `${n.down} down`, n.unknown && `${n.unknown} not checked`].filter(Boolean);
  const tone = n.down ? (n.up ? "mixed" : "bad") : n.unknown ? "none" : "ok";
  return { text: parts.join(", "), tone };
}

/** The first Prometheus source the project reads, which the 6 hour chart asks. */
export const chartLink = (p: ProjectOut): LinkOut | undefined => sortLinks(p.links).find((l) => l.source_type === "prometheus");

const percent = (v: number) => `${Math.round(v * 100)}%`;

/** Share of scrape targets up over six hours, drawn on a fixed 0 to 100% scale. Nothing is drawn without points. */
function Spark({ source, project, health, now }: { source: LinkOut | undefined; project: string; health: HealthOut | undefined; now: number }) {
  // The window ends on the page clock rounded down to a step: it moves every 5 minutes and nothing asks in between.
  const end = Math.floor(now / 1000 / STEP) * STEP;
  const state = source ? stateOf(health) : "unknown";
  const req = useMemo(
    () => (source && state === "up"
      ? { source_id: source.source_id, project_id: project, kind: "range" as const, query: "avg(up)", start: end - HOURS * 3600, end, step: STEP }
      : null),
    [source, state, project, end],
  );
  const q = useMonitoringQuery(req, { keepPrevious: true });
  if (!source) return <span className={s.mute}>no metrics source</span>;
  if (state !== "up") return <span className={s.warnWord}>can't check</span>;
  if (q.isPending) return <span className={s.mute} role="status">loading</span>;
  if (q.isError) return <span className={s.warnWord} title={q.error.message}>can't check</span>;
  const points = firstSeries(q.data).filter((p): p is [number, number] => p[1] !== null);
  if (points.length < 2) return <span className={s.mute}>no data</span>;
  const first = points[0][1];
  const last = points[points.length - 1][1];
  const t0 = end - HOURS * 3600;
  const path = points.map(([t, v]) => `${(((t - t0) / (HOURS * 3600)) * 100).toFixed(1)},${(8 + (1 - Math.min(1, Math.max(0, v))) * 7).toFixed(1)}`).join(" ");
  const tone = last >= 0.999 ? "var(--ok)" : last >= 0.5 ? "var(--warn)" : "var(--bad)";
  const words = `Scrape targets up, from the source ${source.source_name}, 0 to 100%, last ${HOURS} hours, from ${percent(first)} to ${percent(last)} now`;
  return (
    <span className={s.sparkBox} title={words}>
      <svg className={s.spark} viewBox="0 0 100 16" preserveAspectRatio="none" role="img" aria-label={words}>
        <polyline points={path} fill="none" stroke={tone} strokeWidth="1.5" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
      </svg>
      <span className={s.sparkLast} aria-hidden="true">{percent(last)}</span>
    </span>
  );
}

/** "A, B and C". */
const listWords = (xs: string[]) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);

const firstSeries = (r: QueryResponse) => r.series[0]?.points ?? [];

interface RowProps {
  project: ProjectOut;
  health: Health;
  /** Whether the health was read (or failed): before that, counts say "checking". */
  healthDone: boolean;
  now: number;
  clusterName: string | null;
  clusterGone: boolean;
  /** Dashboards the tree lists for the project, ready-made views included; undefined while the tree is not read, null when it could not be. */
  dashboards: number | null | undefined;
  /** Alerts firing; undefined when the overview was not read. */
  firing: number | undefined;
  /** Alert rules in all, from the overview: with none, nothing is "quiet". */
  rules: number | undefined;
  overviewPending: boolean;
  onOpen(newTab: boolean): void;
}

function Row({ project, health, healthDone, now, clusterName, clusterGone, dashboards, firing, rules, overviewPending, onOpen }: RowProps) {
  const warnId = useId();
  const warned = project.links.filter((l) => mayMixClusters(project, l));
  const src = healthDone ? sourcesWords(project.links, health) : { text: "checking", tone: "none" as const };
  const down = project.links.filter((l) => stateOf(health[l.source_id]) === "down");
  // Sources that all fail for one unreachable cluster say it once; others keep their own reason.
  const clusterDown = healthDone ? unreachableCluster(project.links, health, (id) => (project.cluster_id === id ? clusterName : null)) : null;
  const stale = project.links.map((l) => ageNote(health[l.source_id]?.checked_at ?? null, now)).find(Boolean) ?? null;
  const upCount = project.links.filter((l) => stateOf(health[l.source_id]) === "up").length;
  const notRead = project.links.length - upCount;
  const chart = chartLink(project);
  // The whole row opens the project; a button inside it is the keyboard way in. Selecting text does not open it.
  const openRow = (e: MouseEvent) => { if (!window.getSelection()?.toString()) onOpen(e.ctrlKey || e.metaKey); };
  return (
    <tr className={s.prow} onClick={openRow} onAuxClick={(e) => { if (e.button === 1) onOpen(true); }}>
      <th scope="row" className={s.pname}>
        <button type="button" className={s.pbtn} aria-describedby={warned.length ? warnId : undefined}>
          <i className={s.pdot} style={{ "--mark": projectDot(project) } as CSSProperties} aria-hidden="true" />
          <span className={s.pnameText}>{project.name}</span>
        </button>
        <span className={s.psub}>{kindLine(project, clusterName)}</span>
        {clusterGone && <span className={s.cardWarn}>Cluster no longer connected</span>}
        {warned.length > 0 && <span id={warnId} className={s.cardWarn}>{warned.map((l) => mixedLinkWords(l.source_name)).join(" ")}</span>}
      </th>
      <td data-label="Sources" className={s.cell}>
        <span className={src.tone === "ok" ? s.okWord : src.tone === "bad" ? s.badWord : src.tone === "mixed" ? s.mixWord : s.mute}>{src.text}</span>
        {healthDone && clusterDown !== null && (
          <span className={s.reason}>{`Can't reach ${clusterDown}: ${listWords(down.map((l) => l.source_name.split(" · ")[0]))} not read. Check that the cluster is running.`}</span>
        )}
        {healthDone && clusterDown === null && down.map((l) => (
          <span key={l.source_id} className={s.reason}>{`${l.source_name} · ${health[l.source_id]?.message || stateWords(health[l.source_id], l.source_type)}`}</span>
        ))}
        {healthDone && stale && <span className={s.age}>{stale}</span>}
      </td>
      <td data-label="Dashboards" className={s.cell}>
        {dashboards === undefined ? <span className={s.mute}>…</span> : dashboards === null ? <span className={s.mute}>not known</span> : dashboards}
      </td>
      <td data-label="Targets up, last 6 h" className={s.cell}>
        <Spark source={chart} project={project.id} health={chart ? health[chart.source_id] : undefined} now={now} />
      </td>
      <td data-label="Alerts" className={s.cell}>
        {!healthDone || overviewPending ? <span className={s.mute}>…</span>
          : upCount === 0 ? <span className={s.warnWord}>can't check</span>
          : firing === undefined ? <span className={s.mute}>not known</span>
          : firing > 0 ? <button type="button" className={s.firingBtn} aria-label={`${firingWords(firing)} in ${project.name}`}>{firingWords(firing)}</button>
          : rules === 0 ? <span className={s.mute}>no rules yet</span>
          : notRead > 0 ? <><span className={s.mute}>none firing</span><span className={s.psub}>{notRead === 1 ? "1 source not read" : `${notRead} sources not read`}</span></>
          : <span className={s.okWord}>none firing</span>}
      </td>
    </tr>
  );
}

export function ProjectRows({ projects, tree, ...rest }: {
  projects: ProjectOut[] | undefined;
  tree: TreeOut | undefined | null;
  health: Health;
  healthDone: boolean;
  now: number;
  overview: Record<string, number> | undefined;
  rules: number | undefined;
  overviewPending: boolean;
  clusterNameOf(p: ProjectOut): { name: string | null; gone: boolean };
  onOpen(id: string, newTab: boolean): void;
}) {
  const counts = useMemo(
    () => (tree ? new Map(tree.projects.map((t) => [t.id, t.dashboards.length])) : undefined),
    [tree],
  );
  return (
    <table className={s.ptable}>
      <caption className={s.srOnly}>Projects</caption>
      <thead>
        <tr><th scope="col">Project</th><th scope="col">Sources</th><th scope="col">Dashboards</th><th scope="col">Targets up, last 6 h</th><th scope="col">Alerts</th></tr>
      </thead>
      <tbody>
        {projects === undefined && <tr><td colSpan={5} className={s.cell} role="status">Loading projects…</td></tr>}
        {projects?.map((p) => {
          const c = rest.clusterNameOf(p);
          return <Row key={p.id} project={p} health={rest.health} healthDone={rest.healthDone} now={rest.now} clusterName={c.name} clusterGone={c.gone}
            dashboards={tree === null ? null : counts?.get(p.id)} firing={rest.overview?.[p.id] ?? (rest.overview ? 0 : undefined)} rules={rest.rules}
            overviewPending={rest.overviewPending} onOpen={(t) => rest.onOpen(p.id, t)} />;
        })}
      </tbody>
    </table>
  );
}
