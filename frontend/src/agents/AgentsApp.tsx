import { useState, type FormEvent, type ReactNode } from "react";
import { HttpError, failure } from "../api/http";
import { useConfirm } from "../features/shell/ReviewSheet";
import { CopyButton } from "../features/inspector/CopyButton";
import { useActions, useStatus } from "./api";
import { Err, useDo } from "./common";
import { Workspace, MAX_SESSIONS } from "./Workspace";
import css from "./Agents.module.css";

export { MAX_SESSIONS };
export const TURN_ON = "docker compose --profile agents up -d";
const SEEN = "omnikrux.agents.intro";
// shortcut: the page remembers an earlier unlock only until it is reloaded, then it says nothing about the time.
let unlockedBefore = false;

function Password({ label, onDone }: { label: string; onDone: (password: string, code: string) => Promise<unknown> }) {
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const { busy, error, run } = useDo();
  const submit = (e: FormEvent) => { e.preventDefault(); void run(() => onDone(password, code)).then(() => setPassword("")); };
  return (
    <form className={css.form} onSubmit={submit}>
      <label className={css.field}><span>Your password</span>
        <input className="okx-input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </label>
      <label className={css.field}><span>Two-step code, only if your account uses one</span>
        <input className="okx-input" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
      </label>
      <Err text={error} />
      <div className={css.row}><button type="submit" className="okx-btn okx-btn--primary" disabled={busy || !password}>{label}</button></div>
    </form>
  );
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return <section className={css.panel}><h2>{title}</h2>{children}</section>;
}

function Down() {
  return (
    <Panel title="The agent terminal is not running">
      <p>It runs in its own container, which is off by default. To turn it on, run this next to your OmniKrux install:</p>
      <code className={css.cmd}>{TURN_ON}</code>
      <div className={css.row}><CopyButton text={TURN_ON} /></div>
    </Panel>
  );
}

/** Step 1 and 2: what this is, then the password that claims it. */
function Claim({ onClaim }: { onClaim: (password: string, code: string) => Promise<unknown> }) {
  const [seen, setSeen] = useState(() => sessionStorage.getItem(SEEN) === "1");
  if (!seen) {
    return (
      <Panel title="This terminal is yours">
        <p>It is a command line on the server where OmniKrux runs. Only its owner can use it, and one person owns it per install.</p>
        <p className={css.muted}>Next you enter your password to take it.</p>
        <div className={css.row}><button type="button" className="okx-btn okx-btn--primary" onClick={() => { sessionStorage.setItem(SEEN, "1"); setSeen(true); }}>Continue</button></div>
      </Panel>
    );
  }
  return (
    <Panel title="Enter your password">
      <p>Pressing the button makes you the owner of this terminal.</p>
      <Password label="Take this terminal" onDone={onClaim} />
    </Panel>
  );
}

function Elsewhere({ owner, unlocked, unlock, takeOver }: { owner: string; unlocked: boolean; unlock: (p: string, c: string) => Promise<unknown>; takeOver: (n: string) => Promise<unknown> }) {
  const [name, setName] = useState("");
  const { busy, error, run } = useDo();
  const [ask, sheet] = useConfirm();
  const go = async () => {
    const yes = await ask({ title: `Take over from ${owner}?`, text: "Their sign-ins and files in this terminal are deleted. This cannot be undone.", confirmLabel: "Take over", danger: true });
    if (yes) await run(() => takeOver(name));
  };
  return (
    <Panel title={`This terminal belongs to ${owner}`}>
      <p>One person uses it per install. As an administrator you can take it over. That deletes their sign-ins and files in it.</p>
      {!unlocked ? <Password label="Continue" onDone={unlock} /> : (
        <div className={css.form}>
          <label className={css.field}><span>Type their name, {owner}, to confirm</span>
            <input className="okx-input" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <Err text={error} />
          <div className={css.row}><button type="button" className="okx-btn okx-btn--danger" disabled={busy || name !== owner} onClick={() => void go()}>Take over</button></div>
        </div>
      )}
      {sheet}
    </Panel>
  );
}

export interface AgentsProps { place?: "page" | "window"; where?: "page" | "window"; canWindow?: boolean; onWhere?: (where: "page" | "window") => void; onShow?: () => void; idle?: boolean }

export default function AgentsApp({ place = "page", where = "page", canWindow = false, onWhere, onShow, idle = false }: AgentsProps) {
  const q = useStatus(idle);
  const act = useActions();
  const st = q.data;
  let body: ReactNode;
  if (q.isLoading) body = <p className={css.muted}>Looking for the agent terminal.</p>;
  else if (q.isLoadingError && !(q.error instanceof HttpError && [404, 502, 503].includes(q.error.status))) body = <Panel title="The agent terminal did not answer"><p>{failure(q.error)}</p></Panel>;
  else if (!st) body = <Down />;
  else if (st.shell === "unreachable") body = <Panel title="The terminal does not answer"><p>The container is there, but its shell is not reachable. Wait a moment, or restart it with <code>docker compose --profile agents restart</code>. This page checks again every few seconds.</p></Panel>;
  else if (!st.owner) body = <Claim onClaim={async (p, c) => { await act.unlock(p, c); await act.claim(); }} />;
  else if (!st.mine) body = <Elsewhere owner={st.owner.name} unlocked={st.unlocked} unlock={act.unlock} takeOver={act.takeOver} />;
  else if (place === "page" && where === "window") body = <Panel title="The terminal is open as a window"><p>It floats over every page and your terminals keep running in it.</p><div className={css.row}><button type="button" className="okx-btn okx-btn--primary" onClick={onShow}>Show the window</button><button type="button" className="okx-btn" onClick={() => onWhere?.("page")}>Put it back on this page</button></div></Panel>;
  else if (!st.unlocked) body = <Panel title="The terminal is locked"><p>{unlockedBefore ? "It locked after 12 hours. " : ""}Your terminals keep running while it is locked. Enter your password to open them again.</p><Password label="Unlock" onDone={act.unlock} /></Panel>;
  else { unlockedBefore = true; body = <Workspace st={st} act={act} place={place} onWhere={canWindow ? onWhere : undefined} />; }
  return <div className={css.app} data-place={place}>{body}</div>;
}
