// One offer over the rules: a project whose metrics tell of crashing pods, and no rule that reads
// them. It only opens the rule form, filled in; nothing is made until the person saves it.
import { useQueries } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useCan } from "../../../api/useCan";
import { useGroups, useProjects } from "../../api/hooks";
import type { ProjectOut } from "../../api/types";
import { labelValues } from "../../dashboards/api";
import type { RuleOut } from "../api";
import type { RuleFormOpen } from "../rules/formSessions";
import s from "./AlertsPage.module.css";

const CRASH_METRICS = ["kube_pod_container_status_waiting_reason", "kube_pod_container_status_restarts_total"];
const MATCH = `{__name__=~"${CRASH_METRICS.join("|")}"}`;
const metricsOf = (p: ProjectOut) => p.links.filter((l) => l.source_type === "prometheus").map((l) => l.source_id);

export function CrashOffer({ rules, preferred, onReview }: {
  rules: readonly RuleOut[];
  /** The project the person is on, offered first. */
  preferred?: string;
  onReview(form: RuleFormOpen): void;
}) {
  const operator = useCan("monitoring", "operator");
  const projects = useProjects();
  const groups = useGroups();

  // Paused counts: the person knows about it. Until the groups are read, whether a rule exists isn't known.
  const watched = new Set(rules
    .filter((r) => CRASH_METRICS.some((m) => r.expr.includes(m)))
    .flatMap((r) => r.scope.kind === "project" ? [r.scope.id] : groups.data?.find((g) => g.id === r.scope.id)?.project_ids ?? []));
  // Every Prometheus of a project: the cluster's own state metrics may sit in only one of them.
  const candidates = operator && groups.data
    ? [...(projects.data ?? [])]
      .filter((p) => !watched.has(p.id))
      .sort((a, b) => Number(b.id === preferred) - Number(a.id === preferred) || a.name.localeCompare(b.name))
      .flatMap((project) => metricsOf(project).map((source) => ({ project, source })))
      // shortcut: the first 10 sources are asked, raise when an install has more unwatched ones than that
      .slice(0, 10)
    : [];
  // One source at a time, the project in view first: the next is asked only when the last said no.
  const [asked, setAsked] = useState(1);
  const found = useQueries({
    queries: candidates.slice(0, asked).map(({ project, source }) => ({
      queryKey: ["monitoring", "crashMetrics", project.id, source],
      queryFn: ({ signal }: { signal: AbortSignal }) => {
        const end = Math.floor(Date.now() / 1000);
        return labelValues({ sourceId: source, projectId: project.id, label: "__name__", match: MATCH, start: end - 3600, end }, signal);
      },
      staleTime: 5 * 60_000,
      retry: false,
    })),
  });
  const settled = found.length > 0 && found.every((q) => !q.isPending);
  const more = settled && !found.some((q) => (q.data?.values.length ?? 0) > 0) && asked < candidates.length;
  useEffect(() => { if (more) setAsked((n) => n + 1); }, [more, asked]);
  const hit = candidates.find((_, i) => (found[i]?.data?.values.length ?? 0) > 0);
  if (!hit) return null;
  const { project, source } = hit;

  const review = () => onReview({
    mode: "new",
    scope: { kind: "project", id: project.id },
    prefill: {
      source: { type: "prometheus", id: source },
      // Over 5 minutes: a crashing pod is between restarts for part of the time.
      expr: 'max_over_time(kube_pod_container_status_waiting_reason{reason="CrashLoopBackOff"}[5m])',
      cond: { of: "each", op: "above", threshold: 0, for: "5m", every: "1m" },
      name: "Crash looping pods",
      message: "A pod keeps crashing and restarting.",
    },
  });
  return (
    <div className={s.stale} data-tone="warn">
      <p>No rule watches for crash looping pods in {project.name}.</p>
      <button type="button" className={s.barButton} onClick={review}>Review the rule</button>
    </div>
  );
}
