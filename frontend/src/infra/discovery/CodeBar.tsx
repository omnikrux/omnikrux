import { ago, type CodeCounts } from "../api";
import { CODE_LABEL, num, plural } from "./parts";
import base from "../Infra.module.css";
import styles from "./Split.module.css";

// The statuses and their words are the brief's; every one of them is shown, so they add up to the total.
const STATUSES = [
  ["in_code", CODE_LABEL.in_code], ["exceptions", CODE_LABEL.exceptions], ["needs_you", CODE_LABEL.needs_you],
  ["cloud_made", "Made by the cloud"], ["elsewhere", "Owned elsewhere"], ["not_yet", CODE_LABEL.not_yet], ["left_out", "Left out"],
] as const;

/** The home's account of how much of what was found is in code, and why the rest is not. */
export default function CodeBar({ code, now }: { code: CodeCounts; now: Date }) {
  if (!code.total) return null;
  const { states_to_write: write = 0, states_to_review: review = 0 } = code;
  const [href, label, hint] = write ? ["#/infra/code", "Write the code", `${plural(write, "state")} accepted, ${num(review)} to review`]
    : review ? ["#/infra/split", "Review the split", `${plural(review, "state")} to review`]
    : ["#/infra/split", "Split into states", code.not_yet > 0 ? `${num(code.not_yet)} can be coded` : ""];
  return (
    <section className={`${base.island} ${styles.codeBar}`} aria-label="In code">
      <div className={styles.codeHead}>
        <h2>In code <b>{num(code.in_code + code.exceptions)}</b> of {num(code.total)} AWS resources</h2>
        <span className={base.hint}>{code.planned_at ? <>Last plan <time dateTime={code.planned_at} title={new Date(code.planned_at).toLocaleString()}>{ago(code.planned_at, now)}</time></> : "No plan has run yet"}</span>
        <a className={`${base.btn} ${base.push}`} href={href}>{label}{hint && <span className={base.hint}>{hint}</span>}</a>
      </div>
      <div className={styles.track} aria-hidden="true">
        {STATUSES.map(([k]) => (code[k] ?? 0) > 0 && <i key={k} data-s={k} style={{ flexGrow: code[k] }} />)}
      </div>
      <ul className={styles.keys}>
        {STATUSES.map(([k, label]) => <li key={k}><i data-s={k} aria-hidden="true" />{k === "needs_you" && code.needs_you > 0 ? <a href="#/infra/code">{label}</a> : label} <b>{num(code[k] ?? 0)}</b></li>)}
      </ul>
    </section>
  );
}
