// The key of a server and the two commands that install the program, shown once: right after the
// server is made or after "Make a new key". Closing it keeps nothing; the server page offers a new key.

import { CopyButton } from "../../features/inspector/CopyButton";
import { useServer, type ServerCreated } from "./api";
import { clockTime } from "../alerts/page/words";
import v from "../alerts/silences/Silences.module.css";

export function KeyWindow({ made, close }: { made: ServerCreated; close(): void }) {
  const live = useServer(made.id).data;
  const arrived = live?.last_at != null && (made.last_at == null || Date.parse(live.last_at) > Date.parse(made.last_at));
  return (
    <section className={v.note} aria-label="Key of the server">
      <h3 className={v.formTitle}>Install on {made.name}</h3>
      <p>Run these two commands on the machine. The key is shown only now. Anyone who has it can report for this server, nothing else.</p>
      {made.commands.map((c) => <pre key={c} style={{ overflowX: "auto", margin: 0 }}><code>{c}</code></pre>)}
      <p style={{ overflowWrap: "anywhere" }}>Key: <code>{made.key}</code></p>
      <p role="status">{arrived ? `The first report arrived${live.last_at ? ` at ${clockTime(live.last_at)}` : ""}.` : "Waiting for the first report…"}</p>
      <div className={v.actions}>
        <CopyButton className={v.secondary} text={made.commands.join("\n")} label="Copy the commands" />
        <button type="button" className={v.primary} onClick={close}>I have saved it</button>
      </div>
    </section>
  );
}
