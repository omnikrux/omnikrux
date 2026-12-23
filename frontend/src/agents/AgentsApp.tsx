import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKey, type ReactNode } from "react";
import { HttpError, failure } from "../api/http";
import { useConfirm } from "../features/shell/ReviewSheet";
import { CopyButton } from "../features/inspector/CopyButton";
import { MAKER, isLocked, useActions, useStatus, useTold, type AgentsStatus, type Program } from "./api";
import { useClaudeNotice } from "./ClaudeNotice";
import { Panes } from "./Panes";
import { PROGRAMS, close, fresh, focus, next, panesOf, setRatio, show, split, empty, MAX_PANES, type Layout } from "./layout";
import { Session } from "./Session";
import css from "./Agents.module.css";

export const TURN_ON = "docker compose --profile agents up -d";
const SEEN = "omnikrux.agents.intro";
const LAYOUT = "omnikrux.agents.layout";
export const MAX_SESSIONS = 6; // the server holds the same limit
const UNDO_MS = 5000;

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

/** The exact text the terminal writes for a program when it starts, from the server, and where the person's own text goes. */
function Told({ p }: { p: Program }) {
  const q = useTold(true);
  if (q.isError) return <Err text="The text could not be read. Try again in a moment." />;
  if (!q.data) return <p className={css.hint} role="status">Reading it…</p>;
  const file = q.data.files[p.id];
  return (
    <div className={css.told}>
      <p>When you start {p.title}, the terminal keeps this text up to date in <code>{file}</code>. OmniKrux tools are {p.connected ? "connected" : "not connected yet, so the program cannot use them until you connect it"}.</p>
      <pre tabIndex={0} aria-label={`What ${p.title} is told at the start`}>{q.data.text}</pre>
      <p>Your own instructions go in the same file, outside the two marker lines. Only the text between the marker lines is replaced. The rest of the file is never changed.</p>
    </div>
  );
}

/** Steps 3 to 5 for one program: install, connect to OmniKrux, start. */
function ProgramCard({ p, act, open }: { p: Program; act: ReturnType<typeof useActions>; open: (id: string) => void }) {
  const { busy, error, run } = useDo();
  const maker = MAKER[p.id];
  const [told, setTold] = useState(false);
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
      <button type="button" className={css.link} aria-expanded={told} onClick={() => setTold(!told)}>What it is told at the start</button>
      {told && <Told p={p} />}
      <Err text={error} />
    </article>
  );
}

/** Claude Code stays on the list, but its one button only explains: OmniKrux never installs or starts it. */
function ClaudeCard({ onUse }: { onUse: () => void }) {
  return (
    <article className={css.program}>
      <h3>Claude Code</h3>
      <p>It doesn't run in this terminal. You can use it on your own computer and connect it to OmniKrux.</p>
      <div className={css.row}><button type="button" className="okx-btn okx-btn--primary" onClick={onUse}>Use Claude Code</button></div>
    </article>
  );
}

type Tab = { id: string; agent: string };
const loadLayout = (): Layout => {
  try {
    const o = JSON.parse(sessionStorage.getItem(LAYOUT) ?? "null") as Layout | null;
    if (o?.root && panesOf(o.root).some((p) => p.id === o.cur)) return o;
  } catch { /* no layout kept: one pane */ }
  return fresh();
};
const paneKey = (e: KeyboardEvent | ReactKey): "right" | "down" | "next" | null => {
  if (!e.ctrlKey || !e.shiftKey || e.altKey || e.metaKey) return null;
  return e.code === "Backslash" ? "right" : e.key === "Enter" ? "down" : e.code === "Backquote" ? "next" : null;
};

function Workspace({ st, act, place, onWhere }: { st: AgentsStatus; act: ReturnType<typeof useActions>; place: "page" | "window"; onWhere?: (where: "page" | "window") => void }) {
  const [layout, setLayoutState] = useState<Layout>(loadLayout);
  const setLayout = useCallback((f: (l: Layout) => Layout) => setLayoutState((l) => { const n = f(l); sessionStorage.setItem(LAYOUT, JSON.stringify(n)); return n; }), []);
  const { busy, error, run } = useDo();
  // A session that ended by itself leaves the server's list; its tab stays, with its last output, until it is left.
  const [ended, setEnded] = useState<Tab[]>([]);
  // A session the person just ended: its tab is gone at once, the program stops after UNDO_MS unless Undo is pressed.
  const [undoing, setUndoing] = useState<Tab[]>([]);
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const known = useRef(new Map<string, string>());
  st.sessions.forEach((s) => known.current.set(s.id, s.agent));
  const live = new Set(st.sessions.map((s) => s.id));
  const tabs: Tab[] = [...st.sessions.map((s) => ({ id: s.id, agent: s.agent })), ...ended.filter((e) => !live.has(e.id))].filter((t) => !undoing.some((u) => u.id === t.id));
  const ids = tabs.map((t) => t.id);
  const title = (agent: string) => (agent === "shell" ? "Shell" : agent === "claude-code" ? "Claude Code" : (st.agents.find((a) => a.id === agent)?.title ?? agent));
  const panes = panesOf(layout.root), current = panes.find((p) => p.id === layout.cur)!;
  const root = useRef<HTMLDivElement>(null), tablist = useRef<HTMLDivElement>(null);
  // A session that is gone leaves its pane, which then shows the list.
  useEffect(() => { panes.forEach((p) => { if (p.s && p.s !== PROGRAMS && !ids.includes(p.s)) setLayout((l) => empty(l, p.s!)); }); }, [panes, ids, setLayout]);
  // One pane and nothing in it: the first session is shown (a second pane starts with the list).
  useEffect(() => { const t = tabs.find((x) => !panes.some((p) => p.s === x.id)); if (t && panes.length === 1 && current.s === null) setLayout((l) => show(l, t.id)); }, [tabs, panes, current.s, setLayout]);
  const choose = (id: string) => setLayout((l) => show(l, id));
  // Leaving the screen (to the window, to another page) does not cancel an end the person asked for: its timer still fires.
  const end = (t: Tab) => {
    setLayout((l) => empty(l, t.id));
    if (!live.has(t.id)) { setEnded((e) => e.filter((x) => x.id !== t.id)); return; } // already ended: only close its tab
    setUndoing((u) => [...u, t]);
    timers.current.set(t.id, setTimeout(() => {
      timers.current.delete(t.id);
      void run(() => act.end(t.id)).finally(() => { setUndoing((u) => u.filter((x) => x.id !== t.id)); setEnded((e) => e.filter((x) => x.id !== t.id)); });
    }, UNDO_MS));
  };
  const undo = (t: Tab) => { clearTimeout(timers.current.get(t.id)); timers.current.delete(t.id); setUndoing((u) => u.filter((x) => x.id !== t.id)); choose(t.id); };
  const claude = useClaudeNotice();
  const start = (agent: "shell" | "codex") => void run(() => act.start(agent)).then((id) => id && choose(id));
  const full = st.sessions.length >= MAX_SESSIONS;
  const intoTerminal = () => (root.current?.querySelector<HTMLElement>("[data-current] .xterm-helper-textarea") ?? root.current?.querySelector<HTMLElement>("[data-current] button"))?.focus();
  const toTabs = useCallback(() => tablist.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus(), []);
  const doKey = (k: "right" | "down" | "next") => { if (k === "next") setLayout(next); else setLayout((l) => split(l, l.cur, k === "right" ? "row" : "col")); setTimeout(intoTerminal, 0); };
  const keys = (e: KeyboardEvent) => { const k = paneKey(e); if (k) { doKey(k); return true; } return false; }; // not memoized: Session reads it through a ref, and a stale copy would act on an unmounted Workspace
  const tabKeys = (e: ReactKey) => {
    const tabsNow = [...(tablist.current?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])];
    const at = tabsNow.indexOf(document.activeElement as HTMLElement);
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      if (at < 0) return;
      e.preventDefault();
      const to = tabsNow[(at + (e.key === "ArrowRight" ? 1 : -1) + tabsNow.length) % tabsNow.length];
      to.click(); to.focus();
    } else if (e.key === "Enter" && at >= 0 && current.s && current.s !== PROGRAMS) { e.preventDefault(); intoTerminal(); }
  };
  const view = (id: string, s: string | null, cur: boolean) => {
    const tab = tabs.find((t) => t.id === s);
    return (
      <div className={css.paneIn} onPointerDownCapture={() => setLayout((l) => focus(l, id))} onFocusCapture={() => !cur && setLayout((l) => focus(l, id))}>
        {tab ? (
          <Session key={tab.id} id={tab.id} onPrograms={() => setLayout((l) => show({ ...l, cur: id }, PROGRAMS))} onLeave={toTabs} onKey={keys}
            onEnded={() => setEnded((e) => (e.some((x) => x.id === tab.id) ? e : [...e, { id: tab.id, agent: known.current.get(tab.id) ?? tab.agent }]))}
            onAgain={() => (tab.agent === "claude-code" ? claude.show() : start(tab.agent === "shell" ? "shell" : "codex"))} />
        ) : s === PROGRAMS || (s === null && !tabs.length && panes.length === 1) ? (
          <div className={css.stepsScroll}><div className={css.steps}><ClaudeCard onUse={claude.show} />{st.agents.map((p) => <ProgramCard key={p.id} p={p} act={act} open={choose} />)}</div></div>
        ) : (
          <div className={css.pick}>
            <h3>Show a session here</h3>
            {tabs.filter((t) => !panes.some((p) => p.s === t.id)).map((t) => <button key={t.id} type="button" className="okx-btn okx-btn--sm" onClick={() => setLayout((l) => show({ ...l, cur: id }, t.id))}>{title(t.agent)} {ids.indexOf(t.id) + 1}</button>)}
            <div className={css.row}>
              {st.agents.filter((p) => p.installed).map((p) => <button key={p.id} type="button" className="okx-btn okx-btn--sm okx-btn--primary" disabled={busy || full} onClick={() => start(p.id)}>Start {p.title}</button>)}
              <button type="button" className="okx-btn okx-btn--sm" disabled={busy || full} onClick={() => start("shell")}>Start a shell</button>
              <button type="button" className="okx-btn okx-btn--sm" onClick={() => setLayout((l) => show({ ...l, cur: id }, PROGRAMS))}>Programs</button>
            </div>
          </div>
        )}
      </div>
    );
  };
  const cur = tabs.find((t) => t.id === current.s);
  return (
    <>
    <div className={css.work} ref={root} onKeyDown={(e) => { const k = paneKey(e); if (k) { e.preventDefault(); doKey(k); } }}>
      <div className={css.bar}>
        <div className={css.tabs} role="tablist" aria-label="Open sessions" ref={tablist} onKeyDown={tabKeys}>
          {tabs.map((t, i) => (
            <span key={t.id} className={css.tabWrap}>
              <button type="button" role="tab" aria-selected={t.id === current.s} tabIndex={t.id === current.s ? 0 : -1} className={`okx-btn okx-btn--sm ${css.tab}`} onClick={() => choose(t.id)}
                onMouseDown={(e) => { if (e.button === 1) e.preventDefault(); }} onAuxClick={(e) => { if (e.button === 1) { e.preventDefault(); end(t); } }}>{title(t.agent)} {i + 1}</button>
              <button type="button" className={css.x} aria-label={`End ${title(t.agent)} ${i + 1}`} onClick={() => end(t)}>×</button>
            </span>
          ))}
          <button type="button" role="tab" aria-selected={current.s === PROGRAMS} tabIndex={current.s === PROGRAMS || !cur ? 0 : -1} className={`okx-btn okx-btn--sm ${css.tab}`} onClick={() => setLayout((l) => show(l, PROGRAMS))}>Programs</button>
        </div>
        <span className={css.grow} />
        <button type="button" className="okx-btn okx-btn--sm" disabled={panes.length >= MAX_PANES} onClick={() => doKey("right")}>Split right</button>
        <button type="button" className="okx-btn okx-btn--sm" disabled={panes.length >= MAX_PANES} onClick={() => doKey("down")}>Split down</button>
        {panes.length > 1 && <button type="button" className="okx-btn okx-btn--sm" onClick={() => setLayout((l) => close(l, l.cur))}>Close pane</button>}
        <button type="button" className="okx-btn okx-btn--sm" disabled={busy || full} onClick={() => start("shell")}>New shell</button>
        {cur && <button type="button" className="okx-btn okx-btn--danger okx-btn--sm" onClick={() => end(cur)}>End session</button>}
        {onWhere && <button type="button" className="okx-btn okx-btn--sm" onClick={() => onWhere(place === "page" ? "window" : "page")}>{place === "page" ? "Open as a window" : "Put it back on this page"}</button>}
      </div>
      <Err text={error} />
      {undoing.map((t) => <p key={t.id} className={css.note} role="status">{title(t.agent)} session ended. <button type="button" className="okx-btn okx-btn--sm" onClick={() => undo(t)}>Undo</button></p>)}
      <div className={css.panes} data-multi={panes.length > 1 || undefined}><Panes layout={layout} node={layout.root} pane={view} onRatio={(id, r) => setLayout((l) => setRatio(l, id, r))} /></div>
      <p className={css.hint}>Press Alt and Up Arrow in a terminal to go to the tabs. Ctrl and the backquote key shows or hides the window. Ctrl Shift Backslash splits right, Ctrl Shift Enter splits down, Ctrl Shift backquote goes to the next pane.</p>
    </div>
    {claude.notice}
    </>
  );
}

export interface AgentsProps { place?: "page" | "window"; where?: "page" | "window"; canWindow?: boolean; onWhere?: (where: "page" | "window") => void; onShow?: () => void; idle?: boolean }

export default function AgentsApp({ place = "page", where = "page", canWindow = false, onWhere, onShow, idle = false }: AgentsProps) {
  const q = useStatus(idle);
  const act = useActions();
  const st = q.data;
  let body: ReactNode;
  if (q.isLoading) body = <p className={css.muted}>Looking for the agent terminal.</p>;
  else if (q.isError && !(q.error instanceof HttpError && [404, 502, 503].includes(q.error.status))) body = <Panel title="The agent terminal did not answer"><p>{failure(q.error)}</p></Panel>;
  else if (!st) body = <Down />;
  else if (st.shell === "unreachable") body = <Panel title="The terminal does not answer"><p>The container is there, but its shell is not reachable. Wait a moment, or restart it with <code>docker compose --profile agents restart</code>. This page checks again every few seconds.</p></Panel>;
  else if (!st.owner) body = <Claim onClaim={async (p, c) => { await act.unlock(p, c); await act.claim(); }} />;
  else if (!st.mine) body = <Elsewhere owner={st.owner.name} unlocked={st.unlocked} unlock={act.unlock} takeOver={act.takeOver} />;
  else if (place === "page" && where === "window") body = <Panel title="The terminal is open as a window"><p>It floats over every page and your sessions keep running in it.</p><div className={css.row}><button type="button" className="okx-btn okx-btn--primary" onClick={onShow}>Show the window</button><button type="button" className="okx-btn" onClick={() => onWhere?.("page")}>Put it back on this page</button></div></Panel>;
  else if (!st.unlocked) body = <Panel title="The terminal is locked"><p>It locks after 12 hours. Your sessions keep running while it is locked.</p><Password label="Unlock" onDone={act.unlock} /></Panel>;
  else body = <Workspace st={st} act={act} place={place} onWhere={canWindow ? onWhere : undefined} />;
  return (
    <div className={css.app} data-place={place}>
      {place === "page" && <header className={css.head}>
        <p>Run Codex or a shell on the server. What an agent prepares waits for your review in the assistant window.</p>
      </header>}
      {place === "page" && <p className={css.small}>This page works best on a larger screen.</p>}
      {body}
    </div>
  );
}
