import { useState } from "react";
import { failure, needsReason } from "../../api/http";
import type { Plan } from "../../api/types";
import { ReviewSheet } from "../../features/shell/ReviewSheet";
import { useJob } from "../../features/actions/useActions";
import s from "../Secops.module.css";
import { useAgentStatus, useApplyAgents, useApplyPlan, type AgentPlan } from "./api";
import i from "./Siem.module.css";

const Audit = () => <p className={s.tiny} style={{ margin: 0 }}>Recorded in the audit log.</p>;
const Reason = ({ v, set }: { v: string; set: (v: string) => void }) => (
  <label style={{ display: "grid", gap: 4 }}>Reason (kept in the audit log)<input className="okx-input" value={v} onChange={e => set(e.target.value)} /></label>
);

/** A Kubernetes plan: what will change, then apply, wait for approval if compliance asks, and follow the job. */
export function KubePlanDialog({ plan, done, onClose, onAbandon }: { plan: Plan; done: string; onClose: () => void; onAbandon?: () => void }) {
  const apply = useApplyPlan();
  const [typed, setTyped] = useState(""), [reason, setReason] = useState(""), [askReason, setAskReason] = useState(!!plan.needs_reason);
  const res = apply.data, job = useJob(res?.outcome === "started" ? res.job_id : null).data;
  const blocked = plan.blocked.length > 0, locked = blocked || (plan.confirm_text !== null && typed !== plan.confirm_text) || (askReason && !reason.trim());
  const go = () => apply.mutate({ id: plan.plan_id, body: { ...(plan.confirm_text ? { confirm_text: typed } : {}), ...(reason.trim() ? { reason: reason.trim() } : {}) } }, { onError: e => needsReason(e) && setAskReason(true) });
  const phase = !res ? "plan" : res.outcome === "pending" ? "wait" : res.outcome === "started" && job?.state !== "succeeded" ? (job?.state === "failed" || job?.state === "cancelled" ? "failed" : "run") : "done";
  // Closing before apply leaves nothing behind.
  const cancel = () => { if (apply.isPending) return; onAbandon?.(); onClose(); };
  return (
    <ReviewSheet title={plan.title} provider={plan.cluster?.provider} wide busy={apply.isPending} onCancel={phase === "plan" ? cancel : onClose}
      confirmLabel={phase === "plan" ? plan.apply_label : undefined} disabled={locked} onConfirm={phase === "plan" ? go : undefined}
      error={phase === "plan" && apply.error && !needsReason(apply.error) && failure(apply.error)}
      facts={phase === "plan" ? [
        ...(plan.summary.length > 0 ? [["What changes", <ul className={i.lines}>{plan.summary.map(l => <li key={l}>{l}</li>)}</ul>] as const] : []),
        ...(plan.cluster ? [["Where", plan.cluster.name] as const] : []),
      ] : undefined}>
      {phase === "plan" && <div style={{ display: "grid", gap: 10, marginTop: 12 }}>
        {plan.warnings.map(w => <p key={w} className={i.note}>{w}</p>)}
        {plan.blocked.map(w => <p key={w} className={s.err} role="alert">{w}</p>)}
        {plan.confirm_text && <label style={{ display: "grid", gap: 4 }}>Type {plan.confirm_text} to confirm<input className="okx-input" value={typed} onChange={e => setTyped(e.target.value)} /></label>}
        {askReason && <Reason v={reason} set={setReason} />}
        <Audit />
      </div>}
      {phase === "wait" && <><p className={i.note}>Waiting for approval. Nothing changes until a second person approves.</p><div className={i.foot}><button className="okx-btn" onClick={onClose}>Close</button></div></>}
      {phase === "run" && <><p aria-live="polite">{job?.message || "Working"}</p><progress aria-label="Progress" value={job?.done ?? 0} max={job?.total || 1} style={{ width: "100%" }} /><div className={i.foot}><button className="okx-btn" onClick={onClose}>Close, it keeps running</button></div></>}
      {phase === "failed" && <><p className={s.err} role="alert">{job?.message || "It did not finish."}</p><div className={i.foot}><button className="okx-btn" onClick={onClose}>Close</button></div></>}
      {phase === "done" && <><p aria-live="polite">{done}</p><div className={i.foot}><button className="okx-btn okx-btn--primary" onClick={onClose}>Close</button></div></>}
    </ReviewSheet>
  );
}

// shortcut: approval waits end at Close and are not polled, the Audit log shows the outcome; add polling when second person approvals are common.
/** Agent installs through Cloud: the plan lists who gets what; the server runs it and the status is read until it ends. */
export function AgentPlanDialog({ plan, group, onClose }: { plan: AgentPlan; group: string; onClose: () => void }) {
  const apply = useApplyAgents(), [started, setStarted] = useState(false), [reason, setReason] = useState("");
  const st = useAgentStatus(started ? plan.plan_id : null).data;
  const ask = plan.approval === "second_person", many = plan.machines.length > 1;
  const copy = plan.skipped.map(k => `# ${k.name}\n${k.command}`).join("\n\n");
  return (
    <ReviewSheet title={many ? `Install Wazuh agents on ${plan.machines.length} machines` : "Install Wazuh agent"} wide busy={apply.isPending} onCancel={onClose}
      confirmLabel={started || plan.machines.length === 0 ? undefined : ask ? "Ask for approval" : many ? `Install on ${plan.machines.length} machines` : "Install agent"}
      disabled={ask && !reason.trim()} onConfirm={started || plan.machines.length === 0 ? undefined : () => apply.mutate({ id: plan.plan_id, reason: reason.trim() || undefined }, { onSuccess: () => setStarted(true) })}
      error={!started && apply.error && failure(apply.error)}>
      {!started && <div style={{ display: "grid", gap: 10, marginTop: 12 }}>
        {plan.machines.length > 0 && <table className={s.tbl}><thead><tr><th>Machine</th><th>Will run</th><th>Command</th></tr></thead><tbody>
          {plan.machines.map(m => <tr key={m.id}><td>{m.name}</td><td>{m.method}</td><td><code className={s.mono}>{m.command_masked}</code></td></tr>)}</tbody></table>}
        {plan.skipped.length > 0 && <>
          <p className={s.lbl}>{plan.skipped.length} cannot run from here. Run it yourself:</p>
          <ul className={i.lines}>{plan.skipped.map(k => <li key={k.id}><b>{k.name}</b>: {k.why_not}</li>)}</ul>
          <button className="okx-btn okx-btn--sm" onClick={() => void navigator.clipboard?.writeText(copy).catch(() => undefined)}>Copy install commands for the {plan.skipped.length} that cannot run</button>
        </>}
        <p className={s.tiny} style={{ margin: 0 }}>Agent group: {group}. The agent reports to your Wazuh manager.</p>
        {ask && <Reason v={reason} set={setReason} />}
        <Audit />
        {plan.machines.length === 0 && <div className={i.foot}><button className="okx-btn" onClick={onClose}>Cancel</button></div>}
      </div>}
      {started && <>
        <p aria-live="polite">{st?.status === "approval" ? "Waiting for approval. Nothing is installed until a second person approves." : st?.status === "done" ? (many ? "Agents installed. They show as connected once they report." : "Agent installed. It shows as connected once it reports.") : st?.status === "failed" || st?.status === "rejected" || st?.status === "expired" ? `Not installed (${st.status}).` : "Installing"}</p>
        <ul className={i.lines}>{st?.machines.map(m => <li key={m.id}>{plan.machines.find(x => x.id === m.id)?.name ?? m.id}: {m.status}{m.message ? ` (${m.message})` : ""}</li>)}</ul>
        <div className={i.foot}><button className="okx-btn okx-btn--primary" onClick={onClose}>Close</button></div>
      </>}
    </ReviewSheet>
  );
}
