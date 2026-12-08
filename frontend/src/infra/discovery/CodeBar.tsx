import { ago, type CodeCounts } from "../api";
import { num } from "./parts";
import base from "../Infra.module.css";
import styles from "./Split.module.css";

// The statuses and their words are the brief's; every one of them is shown, so they add up to the total.
const STATUSES = [
  ["in_code", "In code"], ["exceptions", "In code with exceptions"], ["needs_you", "Needs you"],
  ["cloud_made", "Made by the cloud"], ["elsewhere", "Owned elsewhere"], ["not_yet", "Not in code yet"],
] as const;

/** The home's account of how much of what was found is in code, and why the rest is not. */
export default function CodeBar({ code, now }: { code: CodeCounts; now: Date }) {
  if (!code.total) return null;
  return (
    <section className={`${base.island} ${styles.codeBar}`} aria-label="In code">
      <div className={styles.codeHead}>
        <h2>In code <b>{num(code.in_code + code.exceptions)}</b> of {num(code.total)} AWS resources</h2>
        <span className={base.hint}>{code.planned_at ? <>Last plan <time dateTime={code.planned_at} title={new Date(code.planned_at).toLocaleString()}>{ago(code.planned_at, now)}</time></> : "No plan has run yet"}</span>
        <a className={`${base.btn} ${base.push}`} href="#/infra/split">Split into states{code.not_yet > 0 && <span className={base.hint}>{num(code.not_yet)} can be coded</span>}</a>
      </div>
      <div className={styles.track} aria-hidden="true">
        {STATUSES.map(([k]) => code[k] > 0 && <i key={k} data-s={k} style={{ flexGrow: code[k] }} />)}
      </div>
      <ul className={styles.keys}>
        {STATUSES.map(([k, label]) => <li key={k}><i data-s={k} aria-hidden="true" />{label} <b>{num(code[k])}</b></li>)}
      </ul>
    </section>
  );
}
