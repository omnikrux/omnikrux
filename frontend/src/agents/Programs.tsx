import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { HttpError } from "../api/http";
import { MAKER, useTold, type AgentsStatus, type CustomProgram, type Program, type useActions } from "./api";
import { Err, useDo } from "./common";
import { Dots } from "./icons";
import { Menu } from "./Menu";
import css from "./Agents.module.css";

type Act = ReturnType<typeof useActions>;
export const MAX_PROGRAMS = 20; // the server holds the same limit
const version = (p: Program) => p.version?.match(/\d+(\.\d+)+\S*/)?.[0] ?? "";

/** The exact text the terminal writes for a program when it starts, from the server. */
function Told({ p }: { p: Program }) {
  const q = useTold(true);
  if (q.isError) return <Err text="The text could not be read. Try again in a moment." />;
  if (!q.data) return <p className={css.hint} role="status">Reading it…</p>;
  return (
    <div className={css.told}>
      <p>When you start {p.title}, the terminal keeps this text up to date in <code>{q.data.files[p.id]}</code>. OmniKrux tools are {p.connected ? "connected" : "not connected yet, so the program cannot use them until you connect it"}.</p>
      <pre tabIndex={0} aria-label={`What ${p.title} is told at the start`}>{q.data.text}</pre>
      <p>Your own instructions go in the same file, outside the two marker lines. Only the text between the marker lines is replaced.</p>
    </div>
  );
}

/** One program of the list: its name, its state, one main button, everything else in the menu. */
function Line({ name, state, main, menu, children }: { name: string; state: string; main: ReactNode; menu?: ReactNode; children?: ReactNode }) {
  return (
    <li className={css.prog}>
      <div className={css.progHead}>
        <span className={css.progName}>{name}</span><span className={css.progState}>{state}</span>
        <span className={css.grow} />{main}{menu}
      </div>
      {children}
    </li>
  );
}

function ProgramLine({ p, act, onStart, onOpenSession }: { p: Program; act: Act; onStart: (agent: string) => void; onOpenSession: (id: string) => void }) {
  const { busy, error, run } = useDo();
  const [told, setTold] = useState(false);
  const go = (fn: () => Promise<string | void>) => void run(fn).then((id) => { if (id) onOpenSession(id); });
  const title = `${p.title}${version(p) ? " " + version(p) : ""}`;
  const maker = MAKER[p.id];
  const main = !p.installed
    ? <button type="button" className="okx-btn okx-btn--primary okx-btn--sm" disabled={busy} onClick={() => go(() => act.install(p.id))}>Install</button>
    : !p.connected
      ? <button type="button" className="okx-btn okx-btn--primary okx-btn--sm" disabled={busy} onClick={() => go(() => act.connect(p))}>Connect</button>
      : <button type="button" className="okx-btn okx-btn--primary okx-btn--sm" disabled={busy} onClick={() => onStart(p.id)}>Start</button>;
  return (
    <Line name={title} state={!p.installed ? "Not installed" : p.connected ? "Connected to OmniKrux" : "Not connected to OmniKrux"} main={main}
      menu={
        <Menu label={`More for ${p.title}`} trigger={<Dots />} align="right">{(close) => (<>
          {p.installed && <button type="button" role="menuitem" onClick={() => { close(); go(() => act.install(p.id)); }}>Update</button>}
          {p.installed && <button type="button" role="menuitem" onClick={() => { close(); go(() => act.connect(p)); }}>{p.connected ? "Connect again" : "Connect"}</button>}
          {p.installed && <button type="button" role="menuitem" onClick={() => { close(); onStart(p.id); }}>Start without connecting</button>}
          <button type="button" role="menuitem" onClick={() => { close(); setTold(!told); }}>What it is told at the start</button>
          <a role="menuitem" href={maker.page} target="_blank" rel="noreferrer" onClick={close}>About it, from {maker.name}</a>
        </>)}</Menu>
      }>
      {!p.installed && <p className={css.hint}>Downloads the program from its maker. You sign in with your own account and their terms apply.</p>}
      {told && <Told p={p} />}
      <Err text={error} />
    </Line>
  );
}

function CustomLine({ c, act, onStart, onEdit, onOpenSession }: { c: CustomProgram; act: Act; onStart: (agent: string) => void; onEdit: () => void; onOpenSession: (id: string) => void }) {
  const { busy, error, run } = useDo();
  return (
    <Line name={c.name} state="Your own program" main={<button type="button" className="okx-btn okx-btn--primary okx-btn--sm" disabled={busy} onClick={() => onStart(`custom:${c.id}`)}>Start</button>}
      menu={
        <Menu label={`More for ${c.name}`} trigger={<Dots />} align="right">{(close) => (<>
          {c.install && <button type="button" role="menuitem" onClick={() => { close(); void run(() => act.install(`custom:${c.id}`)).then((id) => id && onOpenSession(id)); }}>Install or update</button>}
          <button type="button" role="menuitem" onClick={() => { close(); onEdit(); }}>Edit</button>
          <button type="button" role="menuitem" onClick={() => { close(); void run(() => act.removeProgram(c.id)); }}>Remove</button>
        </>)}</Menu>
      }>
      <Err text={error} />
    </Line>
  );
}

/** Add or change a program of your own: a name and the command that starts it. */
function ProgramForm({ edit, act, onDone, onClaude }: { edit: CustomProgram | null; act: Act; onDone: () => void; onClaude: () => void }) {
  const [name, setName] = useState(edit?.name ?? ""), [command, setCommand] = useState(edit?.command ?? ""), [install, setInstall] = useState(edit?.install ?? "");
  const { busy, error, run } = useDo();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const input = { name: name.trim(), command: command.trim(), install: install.trim() };
    void run(async () => {
      try { await (edit ? act.changeProgram(edit.id, input) : act.addProgram(input)); onDone(); }
      catch (err) { if (err instanceof HttpError && err.code === "claude_code_not_offered") { onClaude(); return; } throw err; }
    });
  };
  return (
    <form className={css.progForm} onSubmit={submit} aria-label={edit ? `Change ${edit.name}` : "Add a program"}>
      <label className={css.field}><span>Name</span><input className="okx-input" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} required autoFocus /></label>
      <label className={css.field}><span>Command that starts it</span><input className="okx-input" value={command} maxLength={500} onChange={(e) => setCommand(e.target.value)} required placeholder="top" /></label>
      <label className={css.field}><span>Command that installs it, if it needs one</span><input className="okx-input" value={install} maxLength={500} onChange={(e) => setInstall(e.target.value)} /></label>
      <Err text={error} />
      <div className={css.row}>
        <button type="submit" className="okx-btn okx-btn--primary okx-btn--sm" disabled={busy || !name.trim() || !command.trim()}>{edit ? "Save" : "Add program"}</button>
        <button type="button" className="okx-btn okx-btn--sm" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

/**
 * The programs you can start next to a plain terminal. A sheet over the terminals, not a tab: installed first, then the
 * ones on offer, then your own, and Claude Code last, where its one button only explains.
 */
export function Programs({ st, act, onStart, onOpenSession, onClose, onClaude }: { st: AgentsStatus; act: Act; onStart: (agent: string) => void; onOpenSession: (id: string) => void; onClose: () => void; onClaude: () => void }) {
  const [form, setForm] = useState<CustomProgram | "new" | null>(null);
  useEffect(() => { const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); }; document.addEventListener("keydown", k); return () => document.removeEventListener("keydown", k); }, [onClose]);
  const ours = st.programs ?? [];
  const installed = st.agents.filter((p) => p.installed), offered = st.agents.filter((p) => !p.installed);
  return (
    <div className={css.sheet} role="dialog" aria-label="Programs">
      <div className={css.sheetHead}><h2>Programs</h2><span className={css.grow} /><button type="button" className="okx-btn okx-btn--sm" onClick={onClose} autoFocus>Close</button></div>
      <ul className={css.progList}>
        {installed.map((p) => <ProgramLine key={p.id} p={p} act={act} onStart={onStart} onOpenSession={onOpenSession} />)}
        {ours.map((c) => (typeof form === "object" && form?.id === c.id
          ? <li key={c.id} className={css.prog}><ProgramForm edit={c} act={act} onDone={() => setForm(null)} onClaude={onClaude} /></li>
          : <CustomLine key={c.id} c={c} act={act} onStart={onStart} onEdit={() => setForm(c)} onOpenSession={onOpenSession} />))}
        {offered.map((p) => <ProgramLine key={p.id} p={p} act={act} onStart={onStart} onOpenSession={onOpenSession} />)}
        <li className={css.prog}>
          {form === "new" ? <ProgramForm edit={null} act={act} onDone={() => setForm(null)} onClaude={onClaude} /> : (
            <div className={css.progHead}>
              <span className={css.progName}>Add a program</span><span className={css.progState}>{ours.length >= MAX_PROGRAMS ? `You have ${MAX_PROGRAMS}. Remove one first.` : "Any command you use often"}</span>
              <span className={css.grow} />
              <button type="button" className="okx-btn okx-btn--sm" disabled={ours.length >= MAX_PROGRAMS} onClick={() => setForm("new")}>Add</button>
            </div>
          )}
        </li>
        <li className={css.prog}>
          <div className={css.progHead}>
            <span className={css.progName}>Claude Code</span><span className={css.progState}>Does not run here</span><span className={css.grow} />
            <button type="button" className={css.quiet} onClick={onClaude}>Use Claude Code</button>
          </div>
        </li>
      </ul>
    </div>
  );
}
