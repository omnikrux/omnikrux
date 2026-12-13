import { useEffect, useRef, useState } from "react";
import { useCanChange } from "../roles";
import { failure, HttpError, needsReason } from "../../api/http";
import { ReasonField } from "../../features/actions/ReasonField";
import { useNow } from "../../hooks/useNow";
import { ago } from "../api";
import { applyPlan, cancelPlan, chooseDrift, getPlan, planOutput, startPlan, usePlanCost, type Action, type Environment, type Plan } from "./api";
import BuildCanvas from "./BuildCanvas";
import { plural } from "../discovery/parts";
import { CostHead, LineCost } from "./Cost";
import { Fields } from "./Fields";
import { counts, destructive, labelOf, real, typeLabel } from "./model";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

const SIGN: Record<Action, string> = { create: "+", update: "~", replace: "±", delete: "-", import: "⇣", none: "" };
const RUNNING = ["planning", "applying", "waiting"];

/** Follows one plan: its state and its output lines, until nothing runs any more. */
function usePlan(id: string) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [lines, setLines] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  const after = useRef(0);
  useEffect(() => { setPlan(null); setLines([]); after.current = 0; }, [id]);
  useEffect(() => {
    let on = true, timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const p = await getPlan(id);
        // Output is read after the state, so the last lines of a run that just ended are not lost.
        const out = await planOutput(id, after.current);
        if (!on) return;
        after.current = out.next;
        if (out.lines.length) setLines(l => [...l, ...out.lines]);
        setPlan(p);
        setError(null);
        // A clean adoption finishes on its own right after "ready", so keep looking.
        const finishing = p.adopt && p.status === "ready" && p.changes.every(c => c.action === "import" || c.action === "none");
        if (RUNNING.includes(p.status) || finishing) timer = setTimeout(tick, 1500);
      } catch (err) {
        if (!on) return;
        setError(failure(err));
        if (!(err instanceof HttpError && err.status < 500)) timer = setTimeout(tick, 5000);
      }
    };
    void tick();
    return () => { on = false; clearTimeout(timer); };
  }, [id, round]);
  return { plan, lines, error, take: (p: Plan) => { setPlan(p); setRound(r => r + 1); } };
}

function Countdown({ to }: { to: string }) {
  const now = useNow(1000);
  const s = Math.max(0, Math.round((new Date(to).getTime() - now.getTime()) / 1000));
  return <b className={styles.count}>{String(Math.floor(s / 60)).padStart(2, "0")}:{String(s % 60).padStart(2, "0")}</b>;
}

export default function PlanView({ env, planId, focus, onBack, onPlan, onRun, onChanged }: {
  env: Environment; planId: string; focus: boolean; onBack(): void; onPlan(id: string): void; onRun(): void; onChanged(e: Environment): void;
}) {
  const now = useNow(30_000);
  const { plan, lines, error, take } = usePlan(planId);
  const price = usePlanCost(planId, plan?.status);
  const cost = price.data?.cost;
  const costs = new Map(cost?.lines?.map(l => [l.address, l]));
  const [typed, setTyped] = useState("");
  const [sending, setSending] = useState(false);
  const [reason, setReason] = useState<string | null>(null); // null: none asked
  const [refused, setRefused] = useState<string | null>(null);
  const can = useCanChange(env);
  const log = useRef<HTMLPreElement>(null);
  const pressed = useRef(false);
  const done = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { setTyped(""); setRefused(null); setReason(null); pressed.current = false; }, [planId]);
  // The button that was pressed is gone with the state it was in, so what came of it takes the focus.
  useEffect(() => { if (pressed.current) done.current?.focus(); }, [plan?.status]);
  // Opening a plan replaces the button that opened it.
  useEffect(() => { if (focus) heading.current?.focus(); }, [planId]); // eslint-disable-line react-hooks/exhaustive-deps
  // The environment bar must not keep saying what was true before this run moved on.
  useEffect(() => { if (plan) onRun(); }, [plan?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [lines]);

  const act = (fn: () => Promise<void>) => { setSending(true); setRefused(null); fn().catch(err => { if (needsReason(err)) setReason(r => r ?? ""); else setRefused(failure(err)); }).finally(() => setSending(false)); };
  const changes = plan ? real(plan.changes) : [];
  const gone = destructive(changes);
  const adopting = !!plan?.adopt || changes.some(c => c.action === "import");
  const needsName = env.protected && gone.length > 0;
  const colours = plan && plan.status !== "planning" ? Object.fromEntries(plan.changes.map(c => [c.key, c.action])) : {};
  const typeName = (c: Plan["changes"][number]) => { const d = env.definitions.find(x => x.key === c.key); return d ? labelOf(d.type) : typeLabel(c.type); };
  const again = () => act(async () => onPlan((await startPlan(env.id)).id));
  const keepLive = (key: string) => act(async () => {
    const r = await chooseDrift(env.id, key, "keep");
    onChanged(r.environment);
    // On an unfinished adoption the server starts the new import plan itself.
    onPlan(r.plan?.id ?? (await startPlan(env.id)).id);
  });

  const code = !!env.from_cloud; // no blocks to draw, only what was written
  const backLabel = code ? "Back to the environment" : "Back to canvas";
  const summary = () => {
    if (changes.length) return `${changes.length} ${changes.length === 1 ? "change" : "changes"}: ${counts(changes)}.`;
    if (plan!.status === "failed") return "The plan failed.";
    if (env.gone) return `Out of date: ${env.gone} ${env.gone === 1 ? "resource of this environment is" : "resources of this environment are"} no longer in the cloud. Check against the cloud to plan again.`;
    return code ? `${plural(env.resource_count ?? plan!.changes.length, "resource")} checked, no changes.` : "Nothing to change. Live matches the definitions.";
  };
  // A link can name any plan: another environment's must never show, or be applied, under this one.
  if (plan && plan.environment_id !== env.id) return <p className={shared.alert} data-tone="bad" role="alert"><span><b>This plan belongs to another environment.</b></span><button type="button" className={shared.btn} onClick={onBack}>{backLabel}</button></p>;
  return (
    <div className={styles.planMain}>
      <section className={`${shared.island} ${styles.cv}`} aria-label={code ? "Output of the plan" : "Plan on the diagram"}>
        <p className={styles.legend}>
          {!code && <><span><i data-plan="create" />Added</span><span><i data-plan="update" />Changed</span><span><i data-plan="delete" />Destroy or replace</span></>}
          <span className={shared.push}>{plan?.status === "ready" ? "Reviewing a plan, nothing has changed yet" : ""}</span>
        </p>
        {!code && <BuildCanvas defs={env.definitions} plan={colours} applied={plan?.status === "applied"} bad={plan?.error?.key ? [plan.error.key] : []} />}
        {lines.length > 0 && <pre ref={log} className={styles.log} tabIndex={0} aria-label="Live output">{lines.join("\n")}</pre>}
        {lines.length === 0 && (plan?.status === "failed" || plan?.status === "cancelled") && <p className={`${shared.hint} ${styles.pad}`}>No output: it ended before OpenTofu ran.</p>}
      </section>
      <section className={`${shared.island} ${styles.planSide}`} aria-label={`Plan for ${env.service} / ${env.name}`}>
        <div className={styles.planHead}>
          <h2 ref={heading} tabIndex={-1}>Plan for {env.service} / {env.name}</h2>
          {env.protected && <span className={shared.badge} data-tone="warn">Protected</span>}
        </div>
        {plan?.status === "applied" && <p ref={done as React.RefObject<HTMLParagraphElement>} tabIndex={-1} className={shared.alert}><span><b>Applied.</b></span></p>}
        <p className={styles.planSum} role="status">
          {!plan && !error && "Loading the plan…"}
          {plan?.status === "planning" && <><span className={shared.spin} aria-hidden="true" /> Planning. This can take a minute.</>}
          {plan && plan.status !== "planning" && `${summary()} Planned ${ago(plan.created_at, now)}.`}
        </p>
        {changes.length > 0 && (cost || price.isFetching || price.isError) && (
          <p className={styles.planCost} role="status">
            {cost ? <CostHead cost={cost} change /> : price.isError ? `No price: ${failure(price.error)}` : "Getting prices"}
          </p>
        )}
        {changes.length > 0 && <p className={`${shared.hint} ${styles.planNote}`}>One block can be several cloud resources, so the log may count more.</p>}
        {code && plan?.status === "ready" && changes.length === 0 && !env.gone && <p className={`${shared.hint} ${styles.planNote}`}>Lines in the log that say drift detected can be values the cloud sets by itself. Nothing needs to change.</p>}
        {error && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
        <ul className={shared.plain}>
          {changes.map(c => (
            <li key={c.key} className={styles.change} data-plan={c.action}>
              <span aria-hidden="true">{SIGN[c.action]}</span>
              <span>
                <b>{c.key}</b> {typeName(c)} <span className={shared.sr}>{c.action}</span>
                {c.action === "delete" || c.action === "replace" ? <small className={styles.bad}>{c.action === "delete" ? "It will be destroyed." : "It will be destroyed and made again."}</small> : null}
                <Fields fields={c.fields} destroyed={c.action === "delete"} />
                {c.note && <small>{c.note}</small>}
                {costs.has(c.key) && <LineCost line={costs.get(c.key)!} />}
                {can && adopting && c.fields.length > 0 && plan?.status === "ready" && (
                  <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={sending} onClick={() => keepLive(c.key)}>Accept into code</button>
                )}
              </span>
            </li>
          ))}
        </ul>
        {gone.length > 0 && plan?.status === "ready" && (
          <p className={styles.danger}><b>Destroy:</b> {gone.map(c => c.key).join(", ")}. Deletes wait 10 minutes and can be cancelled until then.</p>
        )}
        {can && adopting && plan?.status === "ready" && changes.some(c => c.fields.length > 0) && <p className={shared.alert} data-tone="warn">Some resources differ from what is live. Accept into code, or apply to put back what is written here.</p>}

        <div className={styles.confirm}>
          {plan?.status === "ready" && changes.length > 0 && (
            <>
              {can && needsName && (
                <label className={styles.typeName}>
                  <span>{env.name} is protected. Type <b>{env.name}</b> to confirm.</span>
                  <input className={shared.field} value={typed} spellCheck={false} autoComplete="off" onChange={e => setTyped(e.target.value)} />
                </label>
              )}
              {reason !== null && <ReasonField value={reason} onChange={setReason} disabled={sending} />}
              <div className={styles.buttons}>
                <button type="button" className={shared.btn} onClick={onBack}>{backLabel}</button>
                {can && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={sending || (needsName && typed !== env.name) || reason?.trim() === ""}
                  onClick={() => act(async () => { pressed.current = true; take(await applyPlan(planId, needsName ? typed : undefined, reason?.trim())); })}>
                  Apply {changes.length} {changes.length === 1 ? "change" : "changes"}
                </button>}
              </div>
              <small className={shared.hint}>{can ? "OpenTofu applies it and saves the state. The audit log records who applied this plan." : "You can read this plan. Applying it needs more access than you have."}</small>
            </>
          )}
          {plan?.status === "waiting" && (
            <div role="group" aria-label="Waiting to delete" tabIndex={-1} ref={done as React.RefObject<HTMLDivElement>}>
              {plan.apply_at && <p>Deletes start in <Countdown to={plan.apply_at} />. Nothing is destroyed before then.</p>}
              <div className={styles.buttons}>
                <button type="button" className={shared.btn} onClick={onBack}>{backLabel}</button>
                {can && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={sending} onClick={() => act(async () => { pressed.current = true; take(await cancelPlan(planId)); })}>Cancel the delete</button>}
              </div>
            </div>
          )}
          {plan?.status === "applying" && <p ref={done as React.RefObject<HTMLParagraphElement>} tabIndex={-1}><span className={shared.spin} aria-hidden="true" /> Applying. You can leave this page, it keeps running.</p>}
          {plan?.status === "cancelled" && <p ref={done as React.RefObject<HTMLParagraphElement>} tabIndex={-1} className={shared.alert} data-tone="warn"><span><b>Cancelled.</b> What was still waiting was not done.</span></p>}
          {plan?.status === "failed" && <p ref={done as React.RefObject<HTMLParagraphElement>} tabIndex={-1} className={shared.alert} data-tone="bad" role="alert"><span><b>{plan.error?.key ? `${plan.error.key} failed. ` : "It failed. "}</b>{plan.error?.message}</span></p>}
          {refused && <p className={shared.alert} data-tone="bad" role="alert">{refused}</p>}
          {plan && !["ready", "waiting"].includes(plan.status) && (
            <div className={styles.buttons}>
              <button type="button" className={shared.btn} onClick={onBack}>{backLabel}</button>
              {can && plan.status === "planning" && <button type="button" className={shared.btn} disabled={sending} onClick={() => act(async () => { pressed.current = true; take(await cancelPlan(planId)); })}>Cancel the plan</button>}
              {can && (plan.status === "failed" || plan.status === "cancelled") && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={sending} onClick={again}>Plan again</button>}
            </div>
          )}
          {(!plan || (plan.status === "ready" && changes.length === 0)) && (
            <div className={styles.buttons}>
              <button type="button" className={shared.btn} onClick={onBack}>{backLabel}</button>
              {can && plan && !!env.gone && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={sending} onClick={again}>Check against the cloud</button>}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
