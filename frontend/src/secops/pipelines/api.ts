import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";

export type Platform = "github" | "gitlab" | "azure";
export interface RepoRef { id: string; full_name: string; url: string | null; platform: Platform }
export interface Stats {
  runs: number; success_rate: number | null; flaky_rate: number | null; flaky_jobs: { job: string; times: number }[];
  p50_seconds: number | null; p95_seconds: number | null; queue_p50_seconds: number | null; minutes: number;
  slowest_steps: { job: string; step: string; p50_seconds: number }[];
}
export interface PipelineRow extends Stats { repo: RepoRef; pipeline: string; weekly: (number | null)[] }
export interface PipelineList {
  days: number; read: boolean; pipelines: PipelineRow[]; minutes_by_platform: Partial<Record<Platform, number>>;
  not_read: { repo: RepoRef; need: string }[];
}
export interface RunItem {
  id: string; commit: string; branch: string | null; event: string | null; status: string;
  created: string; finished: string | null; failed_jobs: string[];
}
export interface RunFinding { id: string; title: string; severity: string; check: string; fixable: boolean }
export interface PipelineDetail extends PipelineRow { latest: RunItem[]; findings: RunFinding[] }
export interface Gap {
  connection_id: string; platform: Platform; repo: { id: string; full_name: string } | null; org: string | null; field: string; need: string;
}

export const usePipelines = (days: 30 | 90) =>
  useQuery({ queryKey: ["secops", "pipelines", days], queryFn: () => getJson<PipelineList>(`/api/secops/pipelines?days=${days}`) });
export const usePipeline = (repoId: string, pipeline: string) =>
  useQuery({
    queryKey: ["secops", "pipeline", repoId, pipeline],
    queryFn: () => getJson<PipelineDetail>(`/api/secops/pipelines/detail?repo_id=${encodeURIComponent(repoId)}&pipeline=${encodeURIComponent(pipeline)}`),
  });
export const useNotChecked = () =>
  useQuery({ queryKey: ["secops", "not-checked"], queryFn: () => getJson<{ not_checked: Gap[] }>("/api/secops/not-checked") });

export const PLATFORM_NAME: Record<Platform, string> = { github: "GitHub", gitlab: "GitLab", azure: "Azure DevOps" };

export function duration(seconds: number | null): string {
  if (seconds === null) return "-";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const m = Math.floor(seconds / 60), s = Math.round(seconds % 60);
  return m < 60 ? `${m}m ${s}s` : `${Math.floor(m / 60)}h ${m % 60}m`;
}
// A pipeline with no finished runs has no rate: a dash, never 0%.
export const percent = (r: number | null): string => (r === null ? "-" : `${Math.round(r * 100)}%`);
export const useRunFindings = () =>
  useQuery({ queryKey: ["secops", "findings", "runs"], queryFn: () => getJson<{ findings: (RunFinding & { repo: { full_name: string } | null })[] }>("/api/secops/findings?area=runs") });
