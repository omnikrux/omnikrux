import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure, postJson, writeJson } from "../api/http";
import type { Plan } from "../api/types";
import { useStartAction } from "../features/actions/useActions";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import { why, type Draft } from "./api";
import { WhyPrepared } from "./WhyPrepared";
import s from "./Card.module.css";

type Change = { path: string; before: unknown; after: unknown };
interface AppPlan { title?: string; changes?: Change[]; affects?: unknown; apply?: Record<string, unknown>; warnings?: string[] | null; confirm_text?: string | null; blocked?: unknown }
export type Method = "POST" | "PUT" | "PATCH" | "DELETE";
const METHODS = new Set<string>(["POST", "PUT", "PATCH", "DELETE"]);

/**
 * `path` with its `{places}` filled from the args, each value one quoted segment, and the args left over (as the server's `fill`).
 * Null unless it stays a path of the draft's own app: the model's words fill values only, never the method or the path.
 */
export function fill(app: string, path: string, args: Record<string, unknown>): { path: string; rest: Record<string, unknown> } | null {
  if (app === "kubernetes" || !/^[a-z][a-z0-9_]*$/.test(app) || !path.startsWith(`/api/${app}/`) || /[?#%\\]|\/\/|\/\.\.?(\/|$)/.test(path)) return null;
  const used = new Set<string>();
  let bad = false;
  const out = path.replace(/\{(\w+)\}/g, (_, k: string) => {
    const v = args[k], t = typeof v === "string" || typeof v === "number" ? String(v) : "";
    if (t === "" || t === "." || t === ".." || /[/\\]/.test(t)) bad = true;
    used.add(k);
    return encodeURIComponent(t);
  });
  return bad || /[{}]/.test(out) ? null : { path: out, rest: Object.fromEntries(Object.entries(args).filter(([k]) => !used.has(k))) };
}
/** The dry run and the write, both filled and both the app's own; null when the draft cannot be applied from here. */
const routeOf = (d: Draft) => {
  const r = d.route;
  if (!r || !METHODS.has(r.method) || !r.plan.endsWith("/plan")) return null;
  const plan = fill(d.app, r.plan, d.args), write = fill(d.app, r.path, d.args);
  return plan && write ? { method: r.method, plan, write } : null;
};
/** Kubernetes goes through the action pipeline; any other app's draft needs the write route its pack named. */
export const canReview = (d: Draft) => d.app === "kubernetes" || !!routeOf(d);

/** A DELETE has no body: the plan's flat `apply` goes as the query string, and without it nothing goes besides the path. */
export function query(apply: unknown): string {
  if (apply == null) return "";
  const flat = apply && typeof apply === "object" && !Array.isArray(apply) ? Object.entries(apply as Record<string, unknown>) : null;
  if (!flat || flat.some(([, v]) => !["string", "number", "boolean"].includes(typeof v))) throw new Error("This change cannot be applied from the window.");
  const q = new URLSearchParams(flat.map(([k, v]) => [k, String(v)])).toString();
  return q ? `?${q}` : "";
}
/** A value as it reads best: several lines and lists or objects as a block, never one endless line of JSON. */
function Value({ v }: { v: unknown }) {
  if (v == null) return <span className={s.sub}>(none)</span>;
  if (typeof v === "object") return <pre className={s.block}>{JSON.stringify(v, null, 2)}</pre>;
  if (typeof v === "string" && v.includes("\n")) return <pre className={s.block}>{v}</pre>;
  return <span className={typeof v === "string" ? s.text : s.mono}>{String(v)}</span>;
}
/** The server compares the plan made now with the one prepared (both masked alike); a failed call warns, as the safe side. */
const differs = (d: Draft, body: { diff?: unknown; changes?: Change[] | null }) =>
  postJson<{ changed: string[] }>(`/api/assistant/proposals/${encodeURIComponent(d.id)}/changed`, body).then(r => r.changed.length > 0, () => true);
function Origin({ d, diff }: { d: Draft; diff: unknown }) {
  const [changed, setChanged] = useState(false);
  useEffect(() => { let on = true; void differs(d, { diff: diff && typeof diff === "object" ? diff : undefined }).then(c => on && setChanged(c)); return () => { on = false; }; }, [d, diff]);
  return <WhyPrepared why={why(d)} sources={read(d)} changed={changed} />;
}
/** Monitoring says who an alert reaches in counts; any other app's `affects` is shown as it came. */
const affects = (a: unknown): [string, ReactNode] => {
  const r = a as { alerts?: number; rules?: unknown[] };
  return typeof r?.alerts === "number" && Array.isArray(r.rules) ? ["Who it reaches", `${r.alerts} firing alerts, ${r.rules.length} rules`] : ["What it affects", <Value v={a} />];
};
const read = (d: Draft) => (d.prepared_after ?? []).map(p => ({ name: p.source, read_at: p.at }));
const one = (v: unknown) => typeof v === "string" || typeof v === "number" ? String(v).slice(0, 200) : undefined;
/** What the write made, from its answer: the id and the name (or title) only. */
const madeOf = (out: unknown): Made | null => {
  const o = out && typeof out === "object" && !Array.isArray(out) ? out as Record<string, unknown> : {};
  const m = { id: one(o.id), name: one(o.name) ?? one(o.title) };
  return m.id || m.name ? m : null;
};

export interface Made { id?: string; name?: string }
export interface Applied { message: string; at: string; made?: Made | null }

/**
 * "Review and apply": plans the change again as the person (so nothing stale is applied), opens the shared review sheet
 * with why it was prepared, and says when the plan differs from the one prepared. Resolves with the app's words, or null.
 */
export function useReview(): { review: (d: Draft) => Promise<Applied | null>; sheet: ReactNode } {
  const start = useStartAction(), qc = useQueryClient();
  const [open, setOpen] = useState<{ d: Draft; plan: AppPlan; changed: boolean } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [typed, setTyped] = useState("");
  const done = useRef<(r: Applied | null) => void>(() => {}), going = useRef(false);
  useEffect(() => () => done.current(null), []);
  const finish = useCallback((r: Applied | null) => { setOpen(null); setProblem(null); setTyped(""); done.current(r); }, []);

  const review = useCallback(async (d: Draft): Promise<Applied | null> => {
    if (d.app === "kubernetes") {
      if (!start) throw new Error("Changes to Kubernetes can only be reviewed inside the hub.");
      const a = d.args as { action: string; target: never; params?: Record<string, unknown> };
      const out = await start({ action: a.action, target: a.target, params: a.params ?? {}, origin: { assistant_proposal: d.id } } as never, {
        origin: (plan: Plan) => <Origin d={d} diff={plan.diff} />,
      });
      return out && { message: out.message, at: new Date().toISOString() };
    }
    const r = routeOf(d);
    if (!r) throw new Error("This change cannot be applied from the window.");
    const plan = await postJson<AppPlan>(r.plan.path, r.plan.rest);
    done.current(null);
    setTyped("");
    setOpen({ d, plan, changed: await differs(d, { changes: plan.changes ?? [] }) });
    return new Promise<Applied | null>(resolve => { done.current = resolve; });
  }, [start]);

  const need = open && (open.d.destructive || open.plan.confirm_text) ? open.plan.confirm_text || open.d.confirm || "confirm" : null;
  const blocked = open?.plan.blocked ? (Array.isArray(open.plan.blocked) ? open.plan.blocked.join(" ") : typeof open.plan.blocked === "string" ? open.plan.blocked : "This change cannot be applied now.") : null;

  async function apply() {
    const r = open && routeOf(open.d);
    if (!open || !r || going.current || blocked || (need !== null && typed !== need)) return;
    going.current = true;
    setBusy(true); setProblem(null);
    try {
      const out = r.method === "DELETE" ? await writeJson(r.method, r.write.path + query(open.plan.apply)) : await writeJson(r.method, r.write.path, open.plan.apply ?? r.write.rest);
      void qc.invalidateQueries({ queryKey: [open.d.app] });
      finish({ message: `Applied: ${open.plan.title ?? open.d.title}.`, at: new Date().toISOString(), made: madeOf(out) });
    } catch (e) { setProblem(failure(e)); }
    going.current = false;
    setBusy(false);
  }

  const warnings = open ? open.plan.warnings ?? open.d.warnings ?? [] : [];
  const sheet = open && (
    <ReviewSheet title={open.plan.title ?? open.d.title} provider={open.d.app} portal={false} confirmLabel="Apply" onConfirm={() => void apply()} onCancel={() => finish(null)} busy={busy} error={problem ?? blocked}
      danger={need !== null} disabled={!!blocked || (need !== null && typed !== need)}
      origin={<WhyPrepared why={why(open.d)} sources={read(open.d)} changed={open.changed} />}
      warning={warnings.length ? <div>{warnings.map(w => <p key={w} className={s.warn}>{w}</p>)}</div> : undefined}
      facts={open.plan.affects != null ? [affects(open.plan.affects)] : undefined}
      pinned={need !== null && <label className={s.typed}><span>Type {need} to confirm</span>
        <input className={s.input} value={typed} onChange={e => setTyped(e.target.value)} autoComplete="off" spellCheck={false} /></label>}>
      <ul aria-label="What changes" className={s.changes}>
        {(open.plan.changes ?? []).map(c => <li key={c.path}><code className={s.mono}>{c.path}</code>
          <div className={s.diff}><div className={s.old} aria-label="Before"><Value v={c.before} /></div><div className={s.new} aria-label="After"><Value v={c.after} /></div></div></li>)}
      </ul>
    </ReviewSheet>
  );
  return { review, sheet };
}
