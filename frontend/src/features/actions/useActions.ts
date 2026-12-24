import { createContext, type ReactNode, useCallback, useContext, useMemo } from "react";
import { useQuery, useQueryClient, type QueryClient, type UseQueryResult } from "@tanstack/react-query";
import { deleteEmpty, getJson, HttpError, postJson } from "../../api/http";
import type { ApplyResult, Job, Link, Plan, PlanRequest, Revision } from "../../api/types";

/** What a successful apply can have changed: the audit log and the details of the object. */
const AFTER_APPLY = ["audit", "resource-describe", "resource-yaml", "describe", "pod-yaml", "revisions"] as const;

export const JOB_POLL_MS = 1000;

/** After a change lands (an apply, or a drain's job ending): read the audit log and the details again. */
export function invalidateAfterChange(queryClient: QueryClient): void {
  for (const key of AFTER_APPLY) void queryClient.invalidateQueries({ queryKey: [key] });
}

export interface Actions {
  /** Asks the server to work the change out; nothing changes yet. */
  plan: (req: PlanRequest) => Promise<Plan>;
  /**
   * Applies a plan by its id. The body is `{}` or `{"confirm_text": …}`: the cluster, the object
   * and the change itself come only from the plan the server keeps.
   */
  apply: (planId: string, confirmText?: string, reason?: string) => Promise<ApplyResult>;
}

export function useActions(): Actions {
  const queryClient = useQueryClient();
  const plan = useCallback(
    (req: PlanRequest) =>
      postJson<Plan>("/api/actions/plan", { action: req.action, target: req.target, params: req.params ?? {}, ...(req.origin && { origin: req.origin }) }),
    [],
  );
  const apply = useCallback(
    async (planId: string, confirmText?: string, reason?: string) => {
      const body = { ...(confirmText !== undefined && { confirm_text: confirmText }), ...(reason && { reason }) };
      const out = await postJson<ApplyResult>(`/api/actions/${encodeURIComponent(planId)}/apply`, body);
      invalidateAfterChange(queryClient);
      return out;
    },
    [queryClient],
  );
  return useMemo(() => ({ plan, apply }), [plan, apply]);
}

/**
 * Closes reviews that won't be applied, so they don't count against the server's limit of open
 * delete reviews. Best effort: an unknown or already used plan is fine, and a lost request only
 * keeps the review until it expires.
 */
export function discardPlans(planIds: Iterable<string>): void {
  for (const planId of planIds) void deleteEmpty(`/api/actions/${encodeURIComponent(planId)}`).catch(() => {});
}

function jobPath(jobId: string, base = "/api/actions"): string {
  return `${base}/jobs/${encodeURIComponent(jobId)}`;
}

/** A job (a drain) as it is now, read every second while it runs, and not after. */
export function useJob(jobId: string | null): UseQueryResult<Job> {
  return useQuery({
    queryKey: ["action-job", jobId],
    queryFn: () => getJson<Job>(jobPath(jobId!)),
    enabled: jobId !== null,
    retry: false,
    refetchInterval: (query) => {
      const { data, error } = query.state;
      if (error instanceof HttpError && error.status === 404) return false; // forgotten: nothing to wait for
      return data === undefined || data.state === "running" ? JOB_POLL_MS : false;
    },
  });
}

/** Stops a running job; what it already did stays done (a drained node stays cordoned). */
export function cancelJob(jobId: string, base?: string): Promise<Job> {
  return postJson<Job>(`${jobPath(jobId, base)}/cancel`);
}

/** A deployment's revisions, newest first, for a rollback. */
export function useRevisions(clusterId: string, namespace: string, name: string, enabled = true, version = ""): UseQueryResult<Revision[]> {
  return useQuery({
    enabled,
    // `version` is the deployment's resource version: a new rollout reads the revisions again.
    queryKey: ["revisions", clusterId, namespace, name, version],
    // Kept only for the same deployment: another one's revisions would judge its Roll back button.
    placeholderData: (kept, q) => (q?.queryKey[1] === clusterId && q.queryKey[2] === namespace && q.queryKey[3] === name ? kept : undefined),
    queryFn: () =>
      getJson<Revision[]>(
        `/api/clusters/${encodeURIComponent(clusterId)}/deployments/${encodeURIComponent(namespace)}/${encodeURIComponent(name)}/revisions`,
      ),
    retry: false,
  });
}

/** What a change did, in the server's words, for the details to show once the dialog closes. */
export interface ActionOutcome {
  message: string;
  /** `warn`: it ended short of what it set out to do (a drain that stopped, was cancelled or is lost). */
  tone: "ok" | "warn";
  /** An object the change made, offered as a link (Run now: the new Job). */
  link?: Link;
}

/**
 * Starts a change: plans it and opens the review dialog. Resolves when the dialog closes, with what
 * the change did (null: cancelled, or never opened); rejects with the server's words when the plan
 * can't be made, for the caller to show where the change was asked for. A plan that comes back
 * after `isCurrent()` turned false (you moved to another row, closed the details) or after a newer
 * start is dropped: it never opens a dialog or takes focus (Plan 2 R16).
 */
export type StartAction = (req: PlanRequest, opts?: { isCurrent?: () => boolean; origin?: (plan: Plan) => ReactNode }) => Promise<ActionOutcome | null>;

export const StartActionContext = createContext<StartAction | null>(null);

/** Null outside an `ActionsProvider`: the details then offer no change tools. */
export function useStartAction(): StartAction | null {
  return useContext(StartActionContext);
}
