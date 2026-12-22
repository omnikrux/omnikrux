import { useEffect, useRef, useState, type ReactNode } from "react";
import { failure } from "../../api/http";
import type { ApplyResult, Plan } from "../../api/types";
import { useActions, useJob } from "../../features/actions/useActions";
import { Swap } from "../../design/Swap";
import s from "../Secops.module.css";
import c from "../clusters/Clusters.module.css";
import d from "./Detections.module.css";
import { planFalco, type SourceRow } from "./api";

/** Focus moves in, Tab stays inside, Escape closes, and focus goes back to the button that opened it. */
function Shell({ title, id, onClose, children }: { title: string; id: string; onClose: () => void; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { const back = document.activeElement as HTMLElement | null; box.current?.querySelector<HTMLElement>("button:not(:disabled), input")?.focus(); return () => back?.focus(); }, []);
  const trap = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") return onClose();
    if (e.key !== "Tab") return;
    const all = [...e.currentTarget.querySelectorAll<HTMLElement>("input, button:not(:disabled)")], at = all.indexOf(document.activeElement as HTMLElement);
    if (e.shiftKey && at <= 0) { e.preventDefault(); all[all.length - 1]?.focus(); } else if (!e.shiftKey && at === all.length - 1) { e.preventDefault(); all[0]?.focus(); }
  };
  return (
    <div className={`okx-scrim ${c.scrim}`} onKeyDown={trap} ref={box}>
      <div className={`${c.dlg} ${d.wide}`} role="dialog" aria-modal="true" aria-labelledby={id}><h3 id={id}>{title}</h3>{children}</div>
    </div>
  );
}

type Step = { phase: "plan" } | { phase: "done"; result: ApplyResult };

/** Install Falco: the server's plan is shown as it is, then applied through the ordinary action apply (audit record, second person in compliance mode). */
export function InstallFalco({ row, k8saudit, onClose }: { row: SourceRow; k8saudit: boolean; onClose: () => void }) {
  const cluster = row.key.slice("falco:".length);
  const self = row.falco?.self_run === true;
  const [audit, setAudit] = useState(k8saudit && self);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [step, setStep] = useState<Step>({ phase: "plan" });
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { apply } = useActions();
  useEffect(() => {
    let live = true;
    setPlan(null); setError(null);
    planFalco(cluster, audit).then(p => live && setPlan(p), e => live && setError(failure(e)));
    return () => { live = false; };
  }, [cluster, audit]);
  const job = useJob(step.phase === "done" ? step.result.job_id : null).data;
  const go = () => {
    if (!plan) return;
    setBusy(true); setError(null);
    apply(plan.plan_id, undefined, reason.trim() || undefined).then(r => setStep({ phase: "done", result: r }), e => setError(failure(e))).finally(() => setBusy(false));
  };
  const blocked = (plan?.blocked.length ?? 0) > 0;
  return (
    <Shell title={`Install Falco on ${row.place}`} id="falco-h" onClose={onClose}>
      {step.phase === "plan" ? (
        <>
          <p className={s.tiny} style={{ margin: 0 }}>Falco watches the kernel of each node and reports odd behaviour such as a shell in a container. It is optional. The Kubernetes app runs the install, and OmniKrux reads Falco's alerts from its pod logs.</p>
          {self && <label style={{ flexDirection: "row", alignItems: "center", gap: 8 }}><input type="checkbox" checked={audit} onChange={e => setAudit(e.target.checked)} />Also read the Kubernetes API audit log</label>}
          {!plan && !error && <p role="status" className={s.tiny}>Working out the plan...</p>}
          {plan && (
            <>
              <ul style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 4 }}>{plan.summary.map(x => <li key={x}>{x}</li>)}</ul>
              {plan.warnings.map(w => <p key={w} className={d.note}>{w}</p>)}
              {plan.blocked.map(w => <p key={w} className={d.note} data-bad="">{w}</p>)}
              {plan.needs_reason && <label>Reason<input className="okx-input" value={reason} onChange={e => setReason(e.target.value)} /></label>}
              <p className={s.tiny} style={{ margin: 0 }}>Recorded in the audit log: who started it, the cluster and the objects above.</p>
            </>
          )}
          {error && <p className={s.err} role="alert">{error}</p>}
          <div className={s.chips}>
            <button className="okx-btn okx-btn--primary" disabled={!plan || blocked || busy || (plan.needs_reason === true && !reason.trim())} onClick={go}>{busy ? "Working..." : plan?.apply_label ?? "Install"}</button>
            <button className="okx-btn" onClick={onClose}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          {step.result.outcome === "pending"
            ? <p className={d.note}><b>Waiting for approval.</b> {step.result.message} Nothing is installed until a second person approves.</p>
            : <p role="status">{job ? `${job.message || job.state}${job.state === "running" ? "..." : ""}` : step.result.message}</p>}
          {step.result.outcome !== "pending" && <p className={s.tiny} style={{ margin: 0 }}>The row changes to "Alerts flowing" when Falco reports its first alert.</p>}
          <div className={s.chips}><button className="okx-btn okx-btn--primary" onClick={onClose}>Close</button></div>
        </>
      )}
    </Shell>
  );
}

/** The API audit log steps: the texts come from Kubernetes with the Falco address filled in. Nothing on the user's API server is changed by OmniKrux. */
export function AuditSetup({ row, onClose, onInstall, onCheck }: { row: SourceRow; onClose: () => void; onInstall: () => void; onCheck: () => void }) {
  const k = row.k8saudit;
  const [copied, setCopied] = useState("");
  const copy = (name: string, text: string) => {
    if (!navigator.clipboard) return setCopied("failed:" + name);
    navigator.clipboard.writeText(text).then(() => setCopied(name), () => setCopied("failed:" + name));
  };
  const steps: [string, string, string, string | null][] = k?.enabled ? [
    ["Save the audit policy", "Save as /etc/kubernetes/audit/policy.yaml on the control plane node.", "policy", k.policy_yaml],
    ["Save the webhook config", "Save as /etc/kubernetes/audit/webhook.yaml. The address is the Falco service.", "webhook", k.webhook_config_yaml],
    ["Add the flags to the API server", "Edit /etc/kubernetes/manifests/kube-apiserver.yaml. Add the flags under command and mount both files as read only volumes. The API server restarts by itself.", "flags", k.apiserver_flags.join("\n")],
  ] : [];
  return (
    <Shell title={`API audit log for ${row.place}`} id="audit-h" onClose={onClose}>
      <p className={s.tiny} style={{ margin: 0 }}>This cluster is self-run, so its API server can send every audit event to Falco. These steps run on the control plane node, so OmniKrux cannot do them for you.</p>
      {!k?.enabled ? <p className={d.note}>Falco on this cluster does not listen for the API audit log yet. Plan the Falco install again with "Also read the Kubernetes API audit log" on.</p>
        : steps.map(([t, p, id, text], n) => (
          <div key={id} className={d.step}><span>{n + 1}</span><div><h4>{t}</h4><p>{p}</p>
            <pre className={d.pre}>{text ?? ""}</pre>
            <div className={d.acts} style={{ marginTop: 6 }}><button className="okx-btn okx-btn--sm" onClick={() => copy(id, text ?? "")}><Swap face={copied === id ? "on" : "off"} faces={{ off: "Copy", on: "Copied" }} /></button>{copied === id && <span role="status" className={s.tiny}>Copied</span>}{copied === "failed:" + id && <span role="status" className={s.tiny}>Could not copy. Select the text and copy it.</span>}</div></div></div>
        ))}
      <div className={d.acts}><span>State</span><Pill row={row} /><span className={d.sub}>{k?.last_event_at ? `Last event ${when(k.last_event_at)}` : "Press Check now after the last step."}</span></div>
      <div className={s.chips}>
        {!k?.enabled ? <button className="okx-btn okx-btn--primary" onClick={onInstall}>Plan Falco with the audit log</button> : <button className="okx-btn okx-btn--primary" onClick={onCheck}>Check now</button>}
        <button className="okx-btn" onClick={onClose}>Close</button>
      </div>
    </Shell>
  );
}

export const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "");
const PILL: Record<string, [string, string]> = {
  ok: ["Reading", "ok"], error: ["Read failed", "bad"], not_read: ["Not read", ""], not_installed: ["Not installed", ""],
  no_alerts: ["Installed, no alert yet", "info"], alerts_flowing: ["Alerts flowing", "ok"],
  receiving: ["Receiving", "ok"], waiting: ["Waiting for events", "info"], not_set_up: ["Not set up", ""],
};
export function Pill({ row }: { row: SourceRow }) {
  const [t, tone] = row.error ? PILL.error : PILL[row.state] ?? [row.state, ""];
  return <span className={d.pill} data-t={tone}>{t}</span>;
}
