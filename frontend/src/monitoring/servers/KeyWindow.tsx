// The key of a server and the two commands that install the program, shown once: right after the
// server is made or after "Make a new key". Closing it keeps nothing; the server page offers a new key.

import { useState } from "react";
import { useServer, type ServerCreated } from "./api";
import { clockTime } from "../alerts/page/words";
import v from "../alerts/silences/Silences.module.css";

export function KeyWindow({ made, close }: { made: ServerCreated; close(): void }) {
  const [copied, setCopied] = useState(false);
  const live = useServer(made.id).data;
  const copy = (text: string) => { void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => undefined); };
  const arrived = live && live.state !== "waiting";
  return (
    <section className={v.note} aria-label="Key of the server">
      <h3 className={v.formTitle}>Install on {made.name}</h3>
      <p>Run these two commands on the machine. The key is shown only now. Anyone who has it can report for this server, nothing else.</p>
      {made.commands.map((c) => <pre key={c} style={{ overflowX: "auto", margin: 0 }}><code>{c}</code></pre>)}
      <p style={{ overflowWrap: "anywhere" }}>Key: <code>{made.key}</code></p>
      <p role="status">{arrived ? `The first report arrived${live.last_at ? ` at ${clockTime(live.last_at)}` : ""}.` : "Waiting for the first report…"}</p>
      <div className={v.actions}>
        <button type="button" className={v.secondary} onClick={() => copy(made.commands.join("\n"))}>{copied ? "Copied" : "Copy the commands"}</button>
        <button type="button" className={v.primary} onClick={close}>I have saved it</button>
      </div>
    </section>
  );
}
