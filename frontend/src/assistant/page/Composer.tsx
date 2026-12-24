import { useRef, useState, type ClipboardEvent, type DragEvent, type KeyboardEvent, type RefObject } from "react";
import { attach, choose, queue, set, setUsesApps, shorten, stopAnswer, useChat } from "../chat";
import type { ModelInfo, Prov, Stored } from "../api";
import { settingsHash } from "../../route";
import { Ic } from "./ic";
import { Instructions } from "./Instructions";
import { arrows, usePop } from "./pop";
import s from "./ChatPage.module.css";

export interface Opt { p: Prov; m: ModelInfo; v: string; name: string }
export interface Editing { mid: number; keep: Stored[]; applied: boolean }
const kb = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;

function Models({ options, model, missing }: { options: Opt[]; model?: Opt; missing: boolean }) {
  const { open, set: setOpen, ref } = usePop(), [q, setQ] = useState("");
  const shown = options.filter(o => `${o.p.name} ${o.name}`.toLowerCase().includes(q.trim().toLowerCase())), groups = [...new Set(shown.map(o => o.p.id))];
  return (
    <div className={s.menuWrap} ref={ref}>
      <button type="button" className={s.quiet} aria-haspopup="menu" aria-expanded={open} onClick={() => { setOpen(!open); setQ(""); }}>{missing || !model ? "Pick a model" : model.name}<Ic n="down" size={14} /></button>
      {open && <div className={`${s.pop} ${s.up} ${s.right}`} role="menu" aria-label="Models" onKeyDown={arrows}>
        <label className={s.find}><Ic n="search" size={15} /><input aria-label="Search models" placeholder="Search models" value={q} onChange={e => setQ(e.target.value)} /></label>
        {groups.map(g => { const l = shown.filter(o => o.p.id === g); return <div key={g} role="group" aria-label={l[0].p.name}><p className={s.gname}>{l[0].p.name}</p>
          {l.map(o => <button key={o.v} type="button" role="menuitemradio" aria-checked={o.v === model?.v} onClick={() => { choose(o.v); setOpen(false); }}>
            <span>{o.name}{o.p.local && <small>Your text stays on this machine</small>}</span>{o.v === model?.v && <Ic n="check" size={16} />}</button>)}</div>; })}
        {!shown.length && <p className={s.hint}>No model matches.</p>}
      </div>}
    </div>
  );
}

function Meter({ model, qc }: { model?: Opt; qc: Parameters<typeof shorten>[1] }) {
  const room = useChat("room"), priv = useChat("priv"), busy = useChat("busy"), shortening = useChat("shortening"), { open, set: setOpen, ref } = usePop(), [bad, setBad] = useState("");
  if (!room) return null;
  const pct = Math.min(100, Math.round(room.percent));
  const go = async () => { setBad(""); const e = await shorten(model!.v, qc); if (e) setBad(e); else setOpen(false); };
  return (
    <div className={s.menuWrap} ref={ref}>
      <button type="button" className={s.ico} aria-label={`Chat is ${pct}% full`} aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}>
        <svg width="20" height="20" viewBox="0 0 20 20" fill="none" strokeWidth="2.6" aria-hidden="true"><circle cx="10" cy="10" r="7.5" stroke="var(--rule)" /><circle cx="10" cy="10" r="7.5" stroke={pct >= 85 ? "var(--okx-danger)" : "var(--okx-accent)"} strokeDasharray={`${(pct / 100) * 47.1} 47.1`} transform="rotate(-90 10 10)" /></svg></button>
      {open && <div className={`${s.pop} ${s.up} ${s.right} ${s.txt}`} role="dialog" aria-label="How full this chat is">
        <b>This chat is {pct}% full</b>
        <div className={s.meter} role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="How full this chat is"><i style={{ width: `${pct}%` }} /></div>
        <p>When it gets full, the oldest messages no longer reach the model. Shorten it and they become a summary. You can still read them here.</p>
        {!priv && <button type="button" className={s.btn} disabled={busy || shortening || !model} onClick={() => void go()}>{shortening ? "Shortening…" : "Shorten this chat"}</button>}
        {bad && <p role="alert" className={s.err}>{bad}</p>}
      </div>}
    </div>
  );
}

export interface ComposerProps {
  options: Opt[]; model?: Opt; missing: boolean; can: boolean; admin: boolean; hasPage: boolean; editing: Editing | null; boxRef: RefObject<HTMLTextAreaElement | null>;
  qc: Parameters<typeof shorten>[1]; onSubmit(): void; onEditLast(): void; onCancelEdit(): void; onDropKept(id: string): void; kept: Stored[];
}
export function Composer({ options, model, missing, can, admin, hasPage, editing, boxRef, qc, onSubmit, onEditLast, onCancelEdit, onDropKept, kept }: ComposerProps) {
  const text = useChat("text"), files = useChat("files"), busy = useChat("busy"), queued = useChat("queued"), usesApps = useChat("usesApps"), priv = useChat("priv"), withPage = useChat("withPage");
  const plus = usePop(), [problem, setProblem] = useState(""), [instr, setInstr] = useState(false), input = useRef<HTMLInputElement>(null), [over, setOver] = useState(false);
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
      <div className={s.col}>
        {queued && <div className={s.queue}><span>Next</span><b>{queued.text}</b><button type="button" className={s.ico} aria-label="Remove the waiting message" onClick={() => { set({ text: chatText(text, queued.text), files: files.length ? files : queued.files }); queue(null); }}><Ic n="x" size={15} /></button></div>}
        {editing && <div className={s.editing} role="status">Editing a message. {editing.applied && <b>The changes you applied stay applied. </b>}<button type="button" className={s.link} onClick={onCancelEdit}>Cancel</button></div>}
        {problem && <p role="alert" className={s.err}>{problem}</p>}
        {pictures && <p className={s.warn} role="status">This model may not be able to look at pictures.</p>}
        {priv && <p className={s.hint}>A private chat cannot prepare changes.</p>}
        {!can && <p className={s.hint} role="status">You can view only, so I can explain but not prepare changes.</p>}
        {!model && !missing && <p className={s.hint} role="status">{admin ? <>No model is connected yet. <a href={settingsHash("assistant")}>Connect a model</a></> : "No model is connected yet. Ask an admin."}</p>}
        <div className={s.comp} data-over={over || undefined} onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
          {(files.length > 0 || kept.length > 0) && <div className={s.chips}>
            {kept.map(f => <span key={f.id} className={s.file}><Ic n="text" size={14} />{f.name}<button type="button" className={s.ico} aria-label={`Remove ${f.name}`} onClick={() => onDropKept(f.id)}><Ic n="x" size={13} /></button></span>)}
            {files.map((f, i) => <span key={i} className={s.file}><Ic n="text" size={14} />{f.name}, {kb(f.size)}<button type="button" className={s.ico} aria-label={`Remove ${f.name}`} onClick={() => set({ files: files.filter((_, j) => j !== i) })}><Ic n="x" size={13} /></button></span>)}</div>}
          <textarea ref={boxRef} className={s.txt} aria-label="Message the OmniKrux assistant" rows={2} maxLength={8000} value={text} placeholder={model ? (priv ? "Ask in private" : "Ask anything") : "No model is ready yet"} disabled={!model} onChange={e => set({ text: e.target.value })} onKeyDown={key} onPaste={paste} />
          <div className={s.crow}>
            <div className={s.menuWrap} ref={plus.ref}>
              <button type="button" className={s.ico} aria-label="Add to the message" aria-haspopup="menu" aria-expanded={plus.open} onClick={() => plus.set(!plus.open)}><Ic n="plus" size={20} /></button>
              {plus.open && <div className={`${s.pop} ${s.up}`} role="menu" onKeyDown={arrows}>
                <button type="button" role="menuitem" onClick={() => { plus.set(false); input.current?.click(); }}><Ic n="clip" size={16} /><span>Add files or pictures<small>You can also drop or paste them</small></span></button>
                <button type="button" role="menuitem" onClick={() => { plus.set(false); setInstr(true); }}><Ic n="text" size={16} /><span>Saved instructions<small>Your own words for every chat</small></span></button>
                {hasPage && !priv && <button type="button" role="menuitemcheckbox" aria-checked={withPage} onClick={() => { set({ withPage: !withPage }); plus.set(false); }}><Ic n="eye" size={16} /><span>The page I came from<small>{withPage ? "On: it can see the page you had open" : "What you had open before the chat"}</small></span>{withPage && <Ic n="check" size={16} />}</button>}
              </div>}
              <input ref={input} type="file" multiple hidden aria-hidden="true" tabIndex={-1} onChange={e => { void add([...(e.target.files ?? [])]); e.target.value = ""; }} />
            </div>
            <button type="button" className={s.quiet} aria-pressed={usesApps} aria-label={usesApps ? "Uses my apps" : "Just chat"} title="On: it reads your apps and can prepare changes. Off: it only talks." onClick={() => setUsesApps(!usesApps)}><Ic n={usesApps ? "apps" : "chat"} size={16} /><span>{usesApps ? "Uses my apps" : "Just chat"}</span></button>
            <span className={s.grow} />
            <Meter model={model} qc={qc} />
            <Models options={options} model={model} missing={missing} />
            {busy ? <button type="button" className={`${s.send} ${s.stop}`} aria-label="Stop" onClick={stopAnswer}><Ic n="stop" size={16} fill /></button>
              : <button type="button" className={s.send} aria-label="Send" disabled={!text.trim() || !model} onClick={onSubmit}><Ic n="up" size={18} /></button>}
          </div>
        </div>
      </div>
      {instr && <Instructions onClose={() => { setInstr(false); boxRef.current?.focus(); }} />}
    </div>
  );
}
const chatText = (box: string, back: string) => box || back;
