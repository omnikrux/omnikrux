import { keyboardIsFree } from "../pages/Gone";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { failure } from "../../api/http";
import type { Gap } from "../../design/Coverage";
import { useCan } from "../../api/useCan";
import { useClusters } from "../../api/useClusters";
import { useMonitoringTree, useProjects, useSourceHealth, useSources } from "../api/hooks";
import type { HealthOut, ProjectOut, SourceOut } from "../api/types";
import type { MonitoringPageProps } from "../MonitoringApp";
import { buildSearchIndex, hitSubtitle, searchMonitoring, type SearchEntry } from "../search/search";
import type { MonitoringView } from "../shell/tabState";
import { FirstUse } from "./FirstUse";
import { useAlertOverview } from "../alerts/api";
import { FiringSection } from "./FiringSection";
import { GroupCard } from "./GroupCard";
import { NEEDS_OPERATOR } from "../needsOperator";
import { stateOf } from "./ProjectCard";
import { ProjectRows } from "./ProjectRows";
import { readRecent } from "./recent";
import s from "./MonitoringHome.module.css";

/** What Home could read of the sources: an unreachable or never-checked one is a gap. */
/** `inRows`: sources a project row already names, with the reason: unreachable ones count in the line and are not listed again. */
export function sourceCoverage(sources: SourceOut[], health: Record<string, HealthOut>, onOpen: (newTab: boolean) => void, inRows?: Set<string>) {
  const gaps: Gap[] = sources.flatMap((x): Gap[] => {
    const state = stateOf(health[x.id]);
    if (state === "up") return [];
    return [{ name: x.name, kind: state === "down" ? "unreachable" : "never", why: state === "down" ? health[x.id].message : null, onOpen, unlisted: state === "down" && inRows?.has(x.id) }];
  });
  const checkedAt = sources.map((x) => health[x.id]?.checked_at ?? "").sort().at(-1) || null;
  return { total: sources.length, gaps, checkedAt };
}

function HomeSearch({ index, mayFocus, onOpen }: { index: SearchEntry[]; mayFocus(): boolean; onOpen(view: MonitoringView, newTab: boolean): void }) {
  const input = useRef<HTMLInputElement>(null);
  const id = useId();
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  const hits = useMemo(() => searchMonitoring(index, text), [index, text]);
  const showing = open && text.trim() !== "";
  const current = Math.min(active, Math.max(0, hits.length - 1));
  // Asked when the search appears (after the data is in), so a key the user pressed meanwhile keeps the keyboard.
  useEffect(() => { if (mayFocus()) input.current?.focus(); }, [mayFocus]);

  const choose = (hit: SearchEntry, newTab: boolean) => {
    setText("");
    setActive(0);
    onOpen(hit.view, newTab);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape" && text !== "") {
      e.preventDefault();
      setText("");
    } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && hits.length) {
      e.preventDefault();
      setActive((current + (e.key === "ArrowDown" ? 1 : -1) + hits.length) % hits.length);
    } else if (e.key === "Enter" && hits[current]) {
      e.preventDefault();
      choose(hits[current], e.ctrlKey || e.metaKey);
    }
  };
  return (
    <div className={s.search}>
      <svg className={s.searchIcon} viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.5" /><path d="M10.5 10.5 14 14" /></svg>
      <input
        ref={input}
        type="text"
        role="combobox"
        aria-label="Search Monitoring"
        aria-expanded={showing}
        aria-controls={`${id}-hits`}
        aria-autocomplete="list"
        aria-activedescendant={showing && hits.length ? `${id}-hit-${current}` : undefined}
        placeholder={window.matchMedia?.("(max-width: 719px)").matches ? "Find a project or dashboard" : "Find a project, group, dashboard or source"}
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(e) => { setText(e.target.value); setActive(0); setOpen(true); }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
      />
      <div className={s.hits} hidden={!showing}>
        <ul id={`${id}-hits`} role="listbox" aria-label="Search results">
          {hits.map((hit, i) => (
            <li key={`${hit.kind}:${hit.id}`} id={`${id}-hit-${i}`} role="option" aria-selected={i === current} className={s.hit}
              onMouseDown={(e) => e.preventDefault()} onClick={(e) => choose(hit, e.ctrlKey || e.metaKey)}>
              <span className={s.hitName}>{hit.name}</span>
              <span className={s.hitSub}>{hitSubtitle(hit)}</span>
            </li>
          ))}
        </ul>
        {hits.length === 0 && text.trim() !== "" && <p className={s.noHits} role="status">Nothing matches “{text.trim()}”.</p>}
      </div>
    </div>
  );
}

/** A clock that moves every 30 seconds, so a reading's age keeps up. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  return now;
}

export default function MonitoringHome({ nav, openInNewTab, onOpenSettings, onNewDashboard }: MonitoringPageProps) {
  const operator = useCan("monitoring", "operator");
  const projects = useProjects();
  const tree = useMonitoringTree();
  const sources = useSources();
  const healthQuery = useSourceHealth();
  const clusters = useClusters();
  const now = useNow();
  const overviewQuery = useAlertOverview();
  const overview = overviewQuery.isError ? undefined : overviewQuery.data;

  const health = healthQuery.data ?? {};
  const clusterNames = useMemo(() => Object.fromEntries((clusters.data ?? []).map((c) => [c.id, c.name])), [clusters.data]);
  const index = useMemo(
    () => (tree.data ? buildSearchIndex({ tree: tree.data, sources: sources.data ?? [], clusterNames }) : []),
    [tree.data, sources.data, clusterNames],
  );

  const open = (view: MonitoringView, newTab: boolean) => (newTab ? openInNewTab(view) : nav.navigate(view, "push"));
  const setup = (clusterId?: string) => nav.navigate(clusterId ? { page: "setup", clusterId } : { page: "setup" }, "push");
  // Reached by Back (there is somewhere forward to go): the search leaves the keyboard alone, so the
  // next Alt+Right still goes forward.
  const back = nav.canForward;
  const mayFocus = useCallback(() => !back && keyboardIsFree(), [back]);

  const failed = projects.isError && !projects.data;
  if (failed) {
    const error = projects.error;
    return (
      <section className={s.home}>
        <h1 className={s.title}>Monitoring</h1>
        <div className={s.note} role="alert">
          <p>{failure(error, "try again")}</p>
          <div className={s.actions}>
            <button type="button" className={s.primary} onClick={() => { void projects.refetch(); void tree.refetch(); }}>Try again</button>
          </div>
        </div>
      </section>
    );
  }
  if (projects.data?.length === 0) {
    return <FirstUse clusters={clusters} mayFocus={mayFocus} onSetup={setup} onOpenSettings={onOpenSettings} onAddServer={() => nav.navigate({ page: "servers", add: true }, "push")} />;
  }

  const clusterLoaded = clusters.data !== undefined;
  const projectById = new Map((projects.data ?? []).map((p) => [p.id, p]));
  const recent = readRecent().flatMap((r) => {
    if (r.kind === "project") {
      const p = projectById.get(r.id);
      return p ? [{ key: `project:${r.id}`, name: p.name, what: "Project", view: { page: "project", id: p.id } as MonitoringView }] : [];
    }
    if (r.kind === "group") {
      const g = tree.data?.groups.find((x) => x.id === r.id);
      return g ? [{ key: `group:${r.id}`, name: g.name, what: "Group", view: { page: "group", id: g.id } as MonitoringView }] : [];
    }
    // A dashboard opens itself, as long as its owner still lists it.
    const owner = tree.data?.projects.find((x) => x.dashboards.some((d) => d.id === r.id))
      ?? tree.data?.groups.find((x) => x.dashboards.some((d) => d.id === r.id));
    const title = owner?.dashboards.find((d) => d.id === r.id)?.title;
    return title ? [{ key: `dashboard:${r.id}`, name: `${title} · ${owner?.name ?? ""}`, what: "Dashboard", view: { page: "dashboard", id: r.id } as MonitoringView }] : [];
  });

  const groups = tree.data?.groups ?? [];
  const inRows = new Set((projects.data ?? []).flatMap((p) => p.links.map((l) => l.source_id)));
  const clusterNameOf = (p: ProjectOut) => {
    const gone = clusterLoaded && p.kind === "kubernetes" && p.cluster_id !== null && !clusters.data!.some((c) => c.id === p.cluster_id);
    return { gone, name: gone ? null : (p.cluster_name ?? (p.cluster_id ? (clusterNames[p.cluster_id] ?? null) : null)) };
  };

  return (
    <section className={s.home} aria-labelledby="monitoring-home-title" aria-busy={!projects.data}>
      <div className={s.top}>
        <h1 id="monitoring-home-title" className={s.title}>Monitoring</h1>
        {onNewDashboard && (
          <div className={s.newWrap}>
            <button type="button" className={s.primary} aria-disabled={operator ? undefined : true} aria-describedby={operator ? undefined : "monitoring-home-new-why"}
              title={operator ? undefined : NEEDS_OPERATOR} onClick={(e) => { if (operator) onNewDashboard(e.currentTarget); }}>New dashboard</button>
            {!operator && <p id="monitoring-home-new-why" className={s.newWhy}>{NEEDS_OPERATOR}</p>}
          </div>
        )}
      </div>
      <HomeSearch index={index} mayFocus={mayFocus} onOpen={open} />
      {projects.data && (
        <FiringSection projects={projects.data} onOpen={open}
          sources={sources.data && healthQuery.data && !healthQuery.isError
            ? sourceCoverage(sources.data, health, (newTab) => open({ page: "sources" }, newTab), inRows) : undefined} />
      )}
      {healthQuery.isError && <p className={s.note} role="status">{healthQuery.data ? "Source health couldn't be read just now, so what shows may be out of date." : "Source health couldn't be read, so it shows as not checked."}</p>}
      {sources.isError && !sources.data && <p className={s.note} role="status">Sources couldn't be read, so it isn't known whether all of them answer.</p>}

      {groups.length > 0 && (
        <section aria-labelledby="monitoring-home-groups">
          <h2 id="monitoring-home-groups" className={s.heading}>Groups</h2>
          <div className={s.cards}>
            {groups.map((g) => {
              const ids = [...new Set(g.project_ids.flatMap((pid) => projectById.get(pid)?.links.map((l) => l.source_id) ?? []))];
              return <GroupCard key={g.id} name={g.name} projectCount={g.project_ids.length} sourceIds={ids} health={health} now={now}
                firing={overview?.by_group[g.id]} onOpen={(t) => open({ page: "group", id: g.id }, t)} />;
            })}
          </div>
        </section>
      )}

      <section aria-labelledby="monitoring-home-projects">
        <h2 id="monitoring-home-projects" className={s.heading}>Projects</h2>
        <ProjectRows projects={projects.data} tree={tree.isError && !tree.data ? null : tree.data} health={health}
          healthDone={!healthQuery.isPending} now={now} overview={overview?.by_project} rules={overview?.counts.rules} overviewPending={overviewQuery.isPending}
          clusterNameOf={clusterNameOf} onOpen={(id, t) => open({ page: "project", id }, t)} />
      </section>

      {recent.length > 0 && (
        <section aria-labelledby="monitoring-home-recent">
          <h2 id="monitoring-home-recent" className={s.heading}>Recently opened</h2>
          <ul className={s.recent}>
            {recent.map((r) => (
              <li key={r.key}>
                <button type="button" className={s.recentItem} onClick={(e) => open(r.view, e.ctrlKey || e.metaKey)}>
                  <span className={s.recentName}>{r.name}</span>
                  <span className={s.recentWhat}>{r.what}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </section>
  );
}
