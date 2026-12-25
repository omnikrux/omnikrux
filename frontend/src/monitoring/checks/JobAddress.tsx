// The private address of a job, shown once: right after it is made or after "New address". Anyone
// who has it can report for this job, nothing else. It is not kept here after the panel closes.

import { useState } from "react";
import { curlLine } from "./words";
import v from "../alerts/silences/Silences.module.css";

export function JobAddress({ name, address, close }: { name: string; address: string; close(): void }) {
  const [copied, setCopied] = useState(false);
  const copy = (text: string) => { void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => undefined); };
  return (
    <section className={v.note} aria-label="Address of the job">
      <h3 className={v.formTitle}>Address of {name}</h3>
      <p>This address is shown only now. Anyone who has it can report for this job, nothing else.</p>
      <p style={{ overflowWrap: "anywhere" }}><code>{address}</code></p>
      <p>Let the job call it when it has run:</p>
      <pre style={{ overflowX: "auto", margin: 0 }}><code>{curlLine(address)}</code></pre>
      <p>and this one when it failed:</p>
      <pre style={{ overflowX: "auto", margin: 0 }}><code>{curlLine(`${address}/fail`)}</code></pre>
      <div className={v.actions}>
        <button type="button" className={v.secondary} onClick={() => copy(address)}>{copied ? "Copied" : "Copy address"}</button>
        <button type="button" className={v.primary} onClick={close}>I have saved it</button>
      </div>
    </section>
  );
}
