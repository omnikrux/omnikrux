import { useState } from "react";
import { failure } from "../../api/http";
import { decide, type Decision } from "../drift/api";
import { headline, value } from "../drift/Drift";
import shared from "../Infra.module.css";
import { openPlan } from "./api";
import styles from "./Code.module.css";

// the third argument names the resource's other changes an accept takes along
const send: (id: string, choice: "accept" | "put_back", together?: string[]) => ReturnType<typeof decide> = decide;

/** One pending drift decision where it happens in the file: what the code says, what the cloud has. */
export default function Conflict({ d, siblings, blocked, can, onDone }: { d: Decision; siblings: Decision[]; blocked: boolean; can: boolean; onDone(): void }) {
  const [confirming, setConfirming] = useState(false);
  const others = siblings.filter(o => !o.missing && !o.extra && !o.sensitive);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canAccept = d.can_accept && !d.missing && !d.extra && !d.sensitive;
  const choose = (choice: "accept" | "put_back") => {
    setBusy(true);
    setError(null);
    const together = choice === "accept" && others.length ? others.map(o => o.id) : undefined;
    send(d.id, choice, together).then(r => { onDone(); if (r.plan) openPlan(d.environment_id, r.plan.id); }, err => { setConfirming(false); setError(failure(err)); }).finally(() => setBusy(false));
  };
  const button = (choice: "accept" | "put_back", label: string) =>
    <button type="button" className={`${shared.btn} ${shared.btnSm} ${d.suggestion === choice ? shared.btnPrimary : ""}`} disabled={busy || blocked} onClick={() => (choice === "accept" && others.length ? setConfirming(true) : choose(choice))}>{label}</button>;
  return (
    <section className={styles.conflict} aria-label={`Drift: ${headline(d)}`}>
      <p><b>{headline(d)}</b> {d.field && <code>{d.field}</code>}</p>
      <dl>
        <div><dt>In your code</dt><dd>{value(d, "code")}</dd></div>
        <div data-now><dt>In the cloud</dt><dd>{value(d, "cloud")}</dd></div>
      </dl>
      {can && confirming && <div className={styles.row} role="group" aria-label="Accept all changes">
        <span><b>Accepting takes all {others.length + 1} changes of this resource into the code:</b> {[d, ...others].map(o => o.field ?? headline(o)).join(", ")}</span>
        <button type="button" autoFocus className={`${shared.btn} ${shared.btnSm} ${shared.btnPrimary}`} disabled={busy || blocked} onClick={() => choose("accept")}>Accept all {others.length + 1}</button>
        <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={busy} onClick={() => setConfirming(false)}>Cancel</button>
      </div>}
      {can && !confirming && <div className={styles.row}>
        {canAccept && button("accept", "Accept")}
        {button("put_back", "Put it back")}
        {blocked && <span className={shared.hint}>Make or discard your edits first.</span>}
      </div>}
      {error && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
    </section>
  );
}
