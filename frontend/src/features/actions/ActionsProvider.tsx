import { lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { Plan, PlanRequest } from "../../api/types";
import { discardPlans, StartActionContext, useActions, type ActionOutcome, type StartAction } from "./useActions";

// The review dialog is not needed until the first change is reviewed.
const ActionDialog = lazy(() => import("./ActionDialog").then((m) => ({ default: m.ActionDialog })));

/**
 * Holds the change being reviewed and draws its dialog over the page. `start` plans a change and
 * opens the dialog on it; it resolves when the dialog closes, with what the change did (null when
 * cancelled), and rejects with the server's words when the plan can't be made. Only the newest
 * start opens, and only while its caller still wants it (`isCurrent`): a plan that comes back after
 * you moved on is dropped, so it never opens a dialog or takes focus.
 */
export function ActionsProvider({ children }: { children: ReactNode }) {
  const actions = useActions();
  const [open, setOpen] = useState<{ req: PlanRequest; plan: Plan; origin?: (plan: Plan) => ReactNode } | null>(null);
  const latest = useRef(0);
  const settle = useRef<((outcome: ActionOutcome | null) => void) | null>(null);
  // The review on screen. One that is dropped, replaced or closed without an apply is closed on
  // the server too, so it never holds a place among the open delete reviews.
  const shown = useRef<string | null>(null);
  const show = useCallback((next: { req: PlanRequest; plan: Plan; origin?: (plan: Plan) => ReactNode } | null) => {
    if (shown.current !== null && shown.current !== next?.plan.plan_id) discardPlans([shown.current]);
    shown.current = next?.plan.plan_id ?? null;
    setOpen(next);
  }, []);
  useEffect(() => () => {
    if (shown.current !== null) discardPlans([shown.current]);
    shown.current = null;
  }, []);

  const start = useCallback<StartAction>(
    async (req, opts) => {
      const seq = ++latest.current;
      const plan = await actions.plan(req);
      if (seq !== latest.current || (opts?.isCurrent && !opts.isCurrent())) {
        discardPlans([plan.plan_id]);
        return null;
      }
      settle.current?.(null);
      return new Promise<ActionOutcome | null>((resolve) => {
        settle.current = resolve;
        show({ req, plan, origin: opts?.origin });
      });
    },
    [actions, show],
  );

  const review = useCallback(
    async (params?: Record<string, unknown>) => {
      if (open === null) return;
      const req = params ? { ...open.req, params: { ...open.req.params, ...params } } : open.req;
      const seq = ++latest.current;
      const plan = await actions.plan(req);
      if (seq === latest.current) show({ req, plan, origin: open.origin });
      else discardPlans([plan.plan_id]);
    },
    [actions, open, show],
  );

  const done = useCallback((outcome?: ActionOutcome) => {
    latest.current += 1;
    // With an outcome the review was applied (and used up); without one it was cancelled.
    if (outcome !== undefined) shown.current = null;
    show(null);
    settle.current?.(outcome ?? null);
    settle.current = null;
  }, [show]);

  return (
    <StartActionContext.Provider value={start}>
      {children}
      {open && (
        <Suspense fallback={null}>
          <ActionDialog plan={open.plan} onDone={done} onReview={review} origin={open.origin?.(open.plan)} />
        </Suspense>
      )}
    </StartActionContext.Provider>
  );
}
