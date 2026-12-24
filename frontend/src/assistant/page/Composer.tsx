import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent, type ReactNode, type DragEvent, type KeyboardEvent, type RefObject } from "react";
import { attach, choose, queue, set, setUsesApps, shorten, stopAnswer, useChat } from "../chat";
import type { Att, ModelInfo, Prov, Stored } from "../api";
import { Ic } from "./ic";
import { Instructions } from "./Instructions";
import { createPortal } from "react-dom";
import { ContextMenu, menuAnchor, type MenuAnchor, type MenuItem } from "../../features/chrome/ContextMenu";
import s from "./ChatPage.module.css";

export interface Opt { p: Prov; m: ModelInfo; v: string; name: string }
/** `draft`: what the box held before Edit, given back on Cancel. */
export interface Editing { mid: number; keep: Stored[]; applied: boolean; draft?: { text: string; files: Att[] } }
const kb = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;

/** A panel in a portal, placed above its button like a menu so nothing clips it: Escape or a press outside closes it and the focus goes back to the button. */
function Panel({ btn, label, onClose, children }: { btn: RefObject<HTMLButtonElement | null>; label: string; onClose(): void; children: ReactNode }) {
  const panel = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const p = panel.current!, r = btn.current!.getBoundingClientRect();
    p.style.left = `${Math.max(8, Math.min(r.right - p.offsetWidth, window.innerWidth - p.offsetWidth - 8))}px`;
    p.style.top = `${Math.max(8, r.top - 8 - p.offsetHeight)}px`;
    p.querySelector<HTMLElement>("input, button")?.focus({ preventScroll: true });
  }, [btn]);
  useEffect(() => {
    const down = (e: PointerEvent) => { if (e.target instanceof Node && !panel.current?.contains(e.target) && !btn.current?.contains(e.target)) onClose(); };
    const key = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); btn.current?.focus(); } };
    window.addEventListener("pointerdown", down, true); document.addEventListener("keydown", key, true);
    return () => { window.removeEventListener("pointerdown", down, true); document.removeEventListener("keydown", key, true); };
  }, [btn, onClose]);
  useEffect(() => () => btn.current?.focus(), [btn]); // every way out, a pick too, returns the focus to the button
  return createPortal(<div ref={panel} className={s.panel} role="dialog" aria-label={label}>{children}</div>, document.body);
}

const MANY = 8;
/** Over 8 models the list gets a search box, so it is a panel (an input does not belong inside a menu); a short list stays a menu. */
function ModelSearch({ options, model, onClose }: { options: Opt[]; model?: Opt; onClose(): void }) {
  const [q, setQ] = useState("");
  const shown = options.filter(o => `${o.name} ${o.p.name}`.toLowerCase().includes(q.trim().toLowerCase()));
  const pick = (o: Opt) => { choose(o.v); onClose(); };
  return (
    <>
      <input className={s.psearch} type="search" aria-label="Search models" placeholder="Search models" value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && shown.length) { e.preventDefault(); pick(shown[0]); } }} />
      <div className={s.plist} role="group" aria-label="Models">
        {shown.map(o => <button key={o.v} type="button" aria-pressed={o.v === model?.v} className={s.popt} onClick={() => pick(o)}><span>{o.name}</span><small>{o.p.name}{o.p.local ? ", stays on this machine" : ""}</small>{o.v === model?.v && <Ic n="check" size={16} />}</button>)}
        {!shown.length && <p className={s.hint}>No model has "{q}" in its name.</p>}
      </div>
    </>
  );
}

function Models({ options, model, missing }: { options: Opt[]; model?: Opt; missing: boolean }) {
  const [at, setAt] = useState<MenuAnchor | null>(null), [open, setOpen] = useState(false), btn = useRef<HTMLButtonElement>(null);
  const name = missing || !model ? "Pick a model" : model.name, many = options.length > MANY;
  const items: MenuItem[] = options.map((o, i) => ({
    id: o.v, label: o.name, checked: o.v === model?.v, radio: true, heading: i === 0 || options[i - 1].p.id !== o.p.id ? o.p.name : undefined, divider: i > 0 && options[i - 1].p.id !== o.p.id,
    detail: o.p.local ? "Your text stays on this machine" : undefined, onSelect: () => choose(o.v),
  }));
  const close = useCallback(() => setOpen(false), []);
  return (
    <>
      <button type="button" ref={btn} className={s.cb} data-model aria-label={`Model: ${name}`} aria-haspopup={many ? "dialog" : "menu"} aria-expanded={many ? open : !!at}
        onClick={e => many ? setOpen(!open) : setAt(at ? null : menuAnchor(e.currentTarget, undefined, { above: true, end: true }))}><span className={s.mname}>{name}</span><Ic n="down" size={15} /></button>
      {at && !many && <ContextMenu roomy anchor={at} label="Models" items={items.length ? items : [{ id: "none", label: "No model is connected", onSelect: () => {} }]} onClose={() => setAt(null)} />}
      {open && many && <Panel btn={btn} label="Models" onClose={close}><ModelSearch options={options} model={model} onClose={close} /></Panel>}
    </>
  );
}

/** How full the chat is: a small bar with the number; its panel opens above, placed like a menu, so nothing clips it. */
function Meter({ model, qc }: { model?: Opt; qc: Parameters<typeof shorten>[1] }) {
  const room = useChat("room"), priv = useChat("priv"), busy = useChat("busy"), shortening = useChat("shortening"), [open, setOpen] = useState(false), [bad, setBad] = useState("");
  const btn = useRef<HTMLButtonElement>(null), close = useCallback(() => setOpen(false), []);
  if (!room) return null;
  const pct = Math.min(100, Math.round(room.percent));
  const go = async () => { setBad(""); const e = await shorten(model!.v, qc); if (e) setBad(e); else setOpen(false); };
  return (
    <>
      <button type="button" ref={btn} className={s.cb} aria-label={`Chat is ${pct}% full`} aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className={s.mbar} data-hot={pct >= 85 || undefined}><i style={{ width: `${pct}%` }} /></span><span className={s.pct} data-hot={pct >= 85 || undefined}>{pct}%</span></button>
      {open && <Panel btn={btn} label="How full this chat is" onClose={close}>
        <b>This chat is {pct}% full</b>
        <div className={`${s.mbar} ${s.wide}`} role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="How full this chat is"><i style={{ width: `${pct}%` }} /></div>
        <p>When it gets full, the oldest messages no longer reach the model. Shorten it and they become a summary. You can still read them here.</p>
        {!priv && <button type="button" className={s.shorten} disabled={busy || shortening || !model} onClick={() => void go()}>{shortening ? "Shortening…" : "Shorten this chat"}</button>}
        {bad && <p role="alert" className={s.err}>{bad}</p>}
      </Panel>}
    </>
  );
}

export interface ComposerProps {
  options: Opt[]; model?: Opt; missing: boolean; can: boolean; hasPage: boolean; editing: Editing | null; boxRef: RefObject<HTMLTextAreaElement | null>;
  qc: Parameters<typeof shorten>[1]; onSubmit(): void; onEditLast(): void; onCancelEdit(): void; onDropKept(id: string): void; kept: Stored[]; extra?: MenuItem[];
}
export function Composer({ options, model, missing, can, hasPage, editing, boxRef, qc, onSubmit, onEditLast, onCancelEdit, onDropKept, kept, extra = [] }: ComposerProps) {
  const text = useChat("text"), files = useChat("files"), busy = useChat("busy"), queued = useChat("queued"), usesApps = useChat("usesApps"), priv = useChat("priv"), withPage = useChat("withPage");
  const [plus, setPlus] = useState<MenuAnchor | null>(null), [problem, setProblem] = useState(""), [instr, setInstr] = useState(false), input = useRef<HTMLInputElement>(null), [over, setOver] = useState(false);
  const add = async (list: File[]) => {
    const pdf = list.find(f => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
    const ok = list.filter(f => f !== pdf);
    const r = await attach(ok, files);
    set({ files: r.files });
    setProblem(pdf ? "PDF files cannot be read yet. Copy the text and paste it." : r.problem ?? "");
  };
  const pictures = files.some(f => f.type.startsWith("image/")) && !model?.m.pictures;
  const key = (e: KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); onSubmit(); }
    else if (e.key === "Escape" && busy) { e.preventDefault(); stopAnswer(); }
    else if (e.key === "ArrowUp" && !text && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey) { e.preventDefault(); onEditLast(); }
  };
  const paste = (e: ClipboardEvent) => { const l = [...e.clipboardData.files]; if (l.length) { e.preventDefault(); void add(l); } };
  const drop = (e: DragEvent) => { e.preventDefault(); setOver(false); void add([...e.dataTransfer.files]); };
    return (
    <div className={s.compw}>
      <div className={s.colin}>
        {queued && <div className={s.queue}><span>Next</span><b title={queued.text}>{queued.text}</b><button type="button" className={s.ico} aria-label="Remove the waiting message" onClick={() => { set({ text: chatText(text, queued.text), files: files.length ? files : queued.files }); queue(null); }}><Ic n="x" size={15} /></button></div>}
        {editing && <div className={s.editing} role="status">Editing a message. {editing.applied && <b>The changes you applied stay applied. </b>}<button type="button" className={s.link} onClick={onCancelEdit}>Cancel</button></div>}
        {problem && <p role="alert" className={s.err}>{problem}</p>}
        {pictures && <p className={s.warn} role="status">This model may not be able to look at pictures.</p>}
        {priv && <p className={s.hint}>A private chat cannot prepare changes.</p>}
        {!can && <p className={s.hint} role="status">You can view only, so I can explain but not prepare changes.</p>}
        <div className={s.comp} data-over={over || undefined} onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
          {(files.length > 0 || kept.length > 0) && <div className={s.chips}>
            {kept.map(f => <span key={f.id} className={s.file}><Ic n="text" size={14} />{f.name}<button type="button" className={s.ico} aria-label={`Remove ${f.name}`} onClick={() => onDropKept(f.id)}><Ic n="x" size={13} /></button></span>)}
            {files.map((f, i) => <span key={i} className={s.file}><Ic n="text" size={14} />{f.name}, {kb(f.size)}<button type="button" className={s.ico} aria-label={`Remove ${f.name}`} onClick={() => set({ files: files.filter((_, j) => j !== i) })}><Ic n="x" size={13} /></button></span>)}</div>}
          <textarea ref={boxRef} className={s.txt} aria-label="Message the OmniKrux assistant" rows={2} maxLength={8000} value={text} placeholder={model ? (priv ? "Ask in private" : "Ask anything") : "No model is ready yet"} disabled={!model} onChange={e => set({ text: e.target.value })} onKeyDown={key} onPaste={paste} />
          <div className={s.crow}>
            <button type="button" className={`${s.cb} ${s.icon}`} aria-label="Add to the message" aria-haspopup="menu" aria-expanded={!!plus} onClick={e => setPlus(plus ? null : menuAnchor(e.currentTarget, undefined, { above: true }))}><Ic n="plus" size={20} /></button>
            {plus && <ContextMenu roomy anchor={plus} label="Add to the message" onClose={() => setPlus(null)} items={[
              { id: "files", label: "Add files or pictures", detail: "You can also drop or paste them", icon: <Ic n="clip" size={16} />, onSelect: () => input.current?.click() },
              { id: "instr", label: "Saved instructions", detail: "Your own words for every chat", icon: <Ic n="text" size={16} />, restoreFocus: false, onSelect: () => setInstr(true) },
              ...extra,
              ...(hasPage && !priv ? [{ id: "page", label: "The page I came from", detail: withPage ? "On: it can see the page you had open" : "What you had open before the chat", icon: <Ic n="eye" size={16} />, checked: withPage, onSelect: () => set({ withPage: !withPage }) }] : []),
            ]} />}
            <input ref={input} type="file" multiple hidden aria-hidden="true" tabIndex={-1} onChange={e => { void add([...(e.target.files ?? [])]); e.target.value = ""; }} />
            <button type="button" className={`${s.cb} ${usesApps ? s.sel : ""}`} aria-pressed={usesApps} aria-label={usesApps ? "Uses my apps" : "Just chat"} title="On: it reads your apps and can prepare changes. Off: it only talks." onClick={() => setUsesApps(!usesApps)}><Ic n={usesApps ? "apps" : "chat"} size={16} /><span>{usesApps ? "Uses my apps" : "Just chat"}</span></button>
            <span className={s.grow} />
            <Meter model={model} qc={qc} />
            <Models options={options} model={model} missing={missing} />
            {busy ? <button type="button" className={`${s.cb} ${s.send} ${s.stop}`} aria-label="Stop" onClick={stopAnswer}><Ic n="stop" size={16} fill /></button>
              : <button type="button" className={`${s.cb} ${s.send}`} aria-label="Send" disabled={!text.trim() || !model} onClick={onSubmit}><Ic n="up" size={18} /></button>}
          </div>
        </div>
      </div>
      {instr && <Instructions onClose={() => { setInstr(false); boxRef.current?.focus(); }} />}
    </div>
  );
}
const chatText = (box: string, back: string) => box || back;
