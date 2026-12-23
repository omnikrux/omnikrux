import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { HttpError, failure } from "../api/http";
import { useConfirm } from "../features/shell/ReviewSheet";
import { CopyButton } from "../features/inspector/CopyButton";
import { MAKER, isLocked, useActions, useStatus, type AgentsStatus, type Program } from "./api";
import { Session } from "./Session";
import css from "./Agents.module.css";

export const TURN_ON = "docker compose --profile agents up -d";
const SEEN = "omnikrux.agents.intro";
const CHOSEN = "omnikrux.agents.session";

/** Runs an action and says in words if it fails; a locked terminal asks for the password again through the status. */
function useDo() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true); setError(null);
    try { return await fn(); } catch (e) { setError(isLocked(e) ? "The terminal is locked. Enter your password." : failure(e)); } finally { setBusy(false); }
  };
  return { busy, error, run };
}

const Err = ({ text }: { text: string | null }) => (text ? <p className={css.error} role="alert">{text}</p> : null);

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

/** Steps 3 to 5 for one program: install, connect to OmniKrux, start. */
function ProgramCard({ p, act, open }: { p: Program; act: ReturnType<typeof useActions>; open: (id: string) => void }) {
  const { busy, error, run } = useDo();
  const maker = MAKER[p.id];
  const go = (fn: () => Promise<string | void>) => void run(fn).then((id) => { if (id) open(id); });
  return (
    <article className={css.program}>
      <h3>{p.title}{p.installed && p.version ? ` ${p.version.split(" ")[0]}` : ""}</h3>
      {!p.installed ? (
        <>
          <p>This downloads the program from its maker. You sign in with your own account, and their terms apply. <a href={maker.page} target="_blank" rel="noreferrer">About it, from {maker.name}</a></p>
          <div className={css.row}><button type="button" className="okx-btn okx-btn--primary" disabled={busy} onClick={() => go(() => act.install(p.id))}>Install</button></div>
        </>
      ) : !p.connected ? (
        <>
          <p>Next, connect it to OmniKrux. One press makes a personal token that lasts 90 days, named after the program, and hands it to the terminal. You never see it.</p>
          <div className={css.row}>
            <button type="button" className="okx-btn okx-btn--primary" disabled={busy} onClick={() => go(() => act.connect(p))}>Connect to OmniKrux</button>
            <button type="button" className="okx-btn" disabled={busy} onClick={() => go(() => act.start(p.id))}>Start without it</button>
          </div>
        </>
      ) : (
        <>
          <p>Installed and connected. Start it, then sign in with your own account if it asks.</p>
          <div className={css.row}>
            <button type="button" className="okx-btn okx-btn--primary" disabled={busy} onClick={() => go(() => act.start(p.id))}>Start</button>
            <button type="button" className="okx-btn" disabled={busy} onClick={() => go(() => act.install(p.id))}>Update</button>
            <button type="button" className="okx-btn" disabled={busy} onClick={() => go(() => act.connect(p))}>Connect again</button>
          </div>
          <p className={css.hint}>The token lasts 90 days. If it ran out, connect again: the old one is replaced.</p>
        </>
      )}
      <Err text={error} />
    </article>
  );
}

function Workspace({ st, act }: { st: AgentsStatus; act: ReturnType<typeof useActions> }) {
  const [picked, setPicked] = useState<string | null>(() => sessionStorage.getItem(CHOSEN));
  const { busy, error, run } = useDo();
  const [ask, sheet] = useConfirm();
  // A session that ended by itself leaves the server's list; its tab stays, with its last output, until it is left.
  const [ended, setEnded] = useState<{ id: string; agent: string }[]>([]);
  const known = useRef(new Map<string, string>());
  st.sessions.forEach((s) => known.current.set(s.id, s.agent));
  const live = new Set(st.sessions.map((s) => s.id));
  const tabs = [...st.sessions.map((s) => ({ id: s.id, agent: s.agent })), ...ended.filter((e) => !live.has(e.id))];
  const ids = tabs.map((t) => t.id);
  const current = picked === "" ? null : picked && ids.includes(picked) ? picked : (ids[0] ?? null); // "" is the Programs tab
  const choose = (id: string | null) => { setPicked(id ?? ""); sessionStorage.setItem(CHOSEN, id ?? ""); };
  const title = (agent: string) => (agent === "shell" ? "Shell" : (st.agents.find((a) => a.id === agent)?.title ?? agent));
  const end = async (id: string) => {
    if (!live.has(id)) { setEnded((e) => e.filter((x) => x.id !== id)); choose(null); return; } // already ended: only close its tab
    if (await ask({ title: "End this session?", text: "The program stops. Anything unsaved in it is lost.", confirmLabel: "End session", danger: true })) { await run(() => act.end(id)); setEnded((e) => e.filter((x) => x.id !== id)); choose(null); }
  };
  const cur = tabs.find((s) => s.id === current);
  return (
    <div className={css.work}>
      <div className={css.bar}>
        <div className={css.tabs} role="tablist" aria-label="Open sessions">
          {tabs.map((s, i) => (
            <button key={s.id} type="button" role="tab" aria-selected={s.id === current} className={`okx-btn okx-btn--sm ${css.tab}`} onClick={() => choose(s.id)}>{title(s.agent)} {i + 1}</button>
          ))}
          <button type="button" role="tab" aria-selected={current === null} className={`okx-btn okx-btn--sm ${css.tab}`} onClick={() => choose(null)}>Programs</button>
        </div>
        <span className={css.grow} />
        <button type="button" className="okx-btn okx-btn--sm" disabled={busy || st.sessions.length >= 3} onClick={() => void run(() => act.start("shell")).then((id) => id && choose(id))}>New shell</button>
        {cur && <button type="button" className="okx-btn okx-btn--danger okx-btn--sm" disabled={busy} onClick={() => void end(cur.id)}>End session</button>}
      </div>
      <Err text={error} />
      {current && cur ? (
        <Session key={current} id={current} onPrograms={() => choose(null)} onEnded={() => setEnded((e) => (e.some((x) => x.id === current) ? e : [...e, { id: current, agent: known.current.get(current) ?? cur.agent }]))} onAgain={() => void run(() => act.start(cur.agent === "shell" ? "shell" : (cur.agent as "claude-code" | "codex"))).then((id) => id && choose(id))} />
      ) : (
        <div className={css.steps}>{st.agents.map((p) => <ProgramCard key={p.id} p={p} act={act} open={choose} />)}</div>
      )}
      {sheet}
    </div>
  );
}

export default function AgentsApp() {
  const q = useStatus();
  const act = useActions();
  const st = q.data;
  let body: ReactNode;
  if (q.isLoading) body = <p className={css.muted}>Looking for the agent terminal.</p>;
  else if (q.isError && !(q.error instanceof HttpError && [404, 502, 503].includes(q.error.status))) body = <Panel title="The agent terminal did not answer"><p>{failure(q.error)}</p></Panel>;
  else if (!st) body = <Down />;
  else if (st.shell === "unreachable") body = <Panel title="The terminal does not answer"><p>The container is there, but its shell is not reachable. Wait a moment, or restart it with <code>docker compose --profile agents restart</code>. This page checks again every few seconds.</p></Panel>;
  else if (!st.owner) body = <Claim onClaim={async (p, c) => { await act.unlock(p, c); await act.claim(); }} />;
  else if (!st.mine) body = <Elsewhere owner={st.owner.name} unlocked={st.unlocked} unlock={act.unlock} takeOver={act.takeOver} />;
  else if (!st.unlocked) body = <Panel title="The terminal is locked"><p>It locks after 12 hours. Your sessions keep running while it is locked.</p><Password label="Unlock" onDone={act.unlock} /></Panel>;
  else body = <Workspace st={st} act={act} />;
  return (
    <div className={css.app}>
      <header className={css.head}>
        <p>Run Claude Code or Codex on the server. What an agent prepares waits for your review in the assistant window.</p>
      </header>
      <p className={css.small}>This page works best on a larger screen.</p>
      {body}
    </div>
  );
}
