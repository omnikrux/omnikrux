import { useEffect, useRef, useState } from "react";
import { failure, getJson, putJson } from "../../api/http";
import s from "./ChatPage.module.css";

/** The person's own saved instructions: a few lines that go with every chat they start. */
export function Instructions({ onClose }: { onClose(): void }) {
  const [text, setText] = useState<string | null>(null), [bad, setBad] = useState(""), [busy, setBusy] = useState(false), box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { getJson<{ instructions: string }>("/api/assistant/me").then(r => setText(r.instructions), e => { setBad(failure(e)); setText(""); }); }, []);
  useEffect(() => { if (text !== null) box.current?.focus(); }, [text === null]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => { setBusy(true); try { await putJson("/api/assistant/me", { instructions: text ?? "" }); onClose(); } catch (e) { setBad(failure(e)); setBusy(false); } };
  return (
    <div className={s.scrim} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <form className={s.dialog} role="dialog" aria-modal="true" aria-labelledby="as-instr" onSubmit={e => { e.preventDefault(); void save(); }}>
        <h2 id="as-instr">Saved instructions</h2>
        <p className={s.hint}>Your own words, sent with every chat you start. For example how you like answers to look.</p>
        <textarea ref={box} aria-label="Saved instructions" rows={6} maxLength={2000} value={text ?? ""} disabled={text === null} onChange={e => setText(e.target.value)} />
        <p className={s.hint}>{(text ?? "").length} of 2000 characters</p>
        {bad && <p role="alert" className={s.err}>{bad}</p>}
        <div className={s.foot}><button type="button" className={s.btn} onClick={onClose}>Cancel</button><button type="submit" className={`${s.btn} ${s.go}`} disabled={busy || text === null}>Save</button></div>
      </form>
    </div>
  );
}
