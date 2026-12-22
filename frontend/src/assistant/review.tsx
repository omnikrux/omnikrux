import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure, postJson, putJson } from "../api/http";
import type { Plan } from "../api/types";
import { useStartAction } from "../features/actions/useActions";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import { why, type Draft } from "./api";
import { WhyPrepared } from "./WhyPrepared";

/** Monitoring's changes: the dry run is the write route plus `/plan`; the person applies through the write route. */
const MON: Record<string, (a: Record<string, unknown>) => { path: string; method: "POST" | "PUT" }> = {
  dashboard_create: () => ({ path: "/dashboards", method: "POST" }),
  dashboard_save: a => ({ path: `/dashboards/${encodeURIComponent(String(a.id))}`, method: "PUT" }),
  alert_rule_create: () => ({ path: "/alerts/rules", method: "POST" }),
  alert_rule_save: a => ({ path: `/alerts/rules/${encodeURIComponent(String(a.id))}`, method: "PUT" }),
  silence_create: () => ({ path: "/alerts/silences", method: "POST" }),
};
type Change = { path: string; before: unknown; after: unknown };
interface MonPlan { title?: string; changes?: Change[]; affects?: unknown; apply?: Record<string, unknown>; before?: unknown; after?: unknown }
const show = (v: unknown) => v == null ? "(none)" : typeof v === "string" ? v : JSON.stringify(v);
/** The server compares the plan made now with the one prepared (both masked alike); a failed call warns, as the safe side. */
const differs = (d: Draft, body: { diff?: unknown; changes?: Change[] | null }) =>
  postJson<{ changed: string[] }>(`/api/assistant/proposals/${encodeURIComponent(d.id)}/changed`, body).then(r => r.changed.length > 0, () => true);
function Origin({ d, diff }: { d: Draft; diff: unknown }) {
  const [changed, setChanged] = useState(false);
  useEffect(() => { let on = true; void differs(d, { diff: diff && typeof diff === "object" ? diff : undefined }).then(c => on && setChanged(c)); return () => { on = false; }; }, [d, diff]);
  return <WhyPrepared why={why(d)} sources={read(d)} changed={changed} />;
}
const reach = (a: unknown) => { const r = a as { alerts?: number; rules?: unknown[] }; return typeof r?.alerts === "number" && Array.isArray(r.rules) ? `${r.alerts} firing alerts, ${r.rules.length} rules` : show(a); };
const read = (d: Draft) => (d.prepared_after ?? []).map(p => ({ name: p.source, read_at: p.at }));
/** Only Kubernetes and Monitoring changes can be applied from here; the other apps' packs only read. */
export const canReview = (d: Draft) => d.app === "kubernetes" || (d.app === "monitoring" && d.kind in MON);

export interface Applied { message: string; at: string }

/**
 * "Review and apply": plans the change again as the person (so nothing stale is applied), opens the shared review sheet
 * with why it was prepared, and says when the plan differs from the one prepared. Resolves with the app's words, or null.
 */
export function useReview(): { review: (d: Draft) => Promise<Applied | null>; sheet: ReactNode } {
  const start = useStartAction(), qc = useQueryClient();
  const [open, setOpen] = useState<{ d: Draft; plan: MonPlan; changed: boolean } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const done = useRef<(r: Applied | null) => void>(() => {}), going = useRef(false);
  useEffect(() => () => done.current(null), []);
  const finish = useCallback((r: Applied | null) => { setOpen(null); setProblem(null); done.current(r); }, []);

  const review = useCallback(async (d: Draft): Promise<Applied | null> => {
    if (d.app === "kubernetes") {
      if (!start) throw new Error("Changes to Kubernetes can only be reviewed inside the hub.");
      const a = d.args as { action: string; target: never; params?: Record<string, unknown> };
      const out = await start({ action: a.action, target: a.target, params: a.params ?? {}, origin: { assistant_proposal: d.id } } as never, {
        origin: (plan: Plan) => <Origin d={d} diff={plan.diff} />,
      });
      return out && { message: out.message, at: new Date().toISOString() };
    }
    const kind = MON[d.kind];
    if (!kind) throw new Error("This kind of change cannot be applied from the window.");
    const { id: _id, ...body } = d.args;
    void _id;
    const route = kind(d.args);
    const plan = await postJson<MonPlan>(`/api/monitoring${route.path}/plan`, body);
    done.current(null);
    setOpen({ d, plan, changed: await differs(d, { changes: plan.changes ?? [] }) });
    return new Promise<Applied | null>(resolve => { done.current = resolve; });
  }, [start]);

  async function apply() {
    if (!open || going.current) return;
    going.current = true;
    const route = MON[open.d.kind](open.d.args);
    const { id: _id, ...sent } = open.d.args;
    void _id;
    const body = open.plan.apply ?? sent;
    setBusy(true); setProblem(null);
    try {
      if (route.method === "PUT") await putJson(`/api/monitoring${route.path}`, body); else await postJson(`/api/monitoring${route.path}`, body);
      void qc.invalidateQueries({ queryKey: ["monitoring"] });
      finish({ message: `Applied: ${open.plan.title ?? open.d.title}.`, at: new Date().toISOString() });
    } catch (e) { setProblem(failure(e)); }
    going.current = false;
    setBusy(false);
  }

  const sheet = open && (
    <ReviewSheet title={open.plan.title ?? open.d.title} provider="monitoring" portal={false} confirmLabel="Apply" onConfirm={() => void apply()} onCancel={() => finish(null)} busy={busy} error={problem}
      origin={<WhyPrepared why={why(open.d)} sources={read(open.d)} changed={open.changed} />}
      facts={open.plan.affects ? [["Who it reaches", reach(open.plan.affects)]] : undefined}>
      <ul aria-label="What changes">
        {(open.plan.changes ?? []).map(c => <li key={c.path}><code>{c.path}</code>: {show(c.before)} to {show(c.after)}</li>)}
      </ul>
    </ReviewSheet>
  );
  return { review, sheet };
}
