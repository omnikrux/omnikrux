import { useState } from "react";
import { settingsHash } from "../../route";
import { Md } from "../Md";
import { ReadOne, Waiting, readLine } from "../Body";
import { summaryAt, useChat, type Entry } from "../chat";
import { Ic, type IcName } from "./ic";
import an from "../Answer.module.css";
import s from "./ChatPage.module.css";

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function Tool({ n, label, onClick, disabled }: { n: IcName; label: string; onClick(): void; disabled?: boolean }) {
  return <button type="button" disabled={disabled} onClick={onClick}><Ic n={n} size={15} />{n === "fork" ? <span className={s.w}>{label}</span> : label}</button>;
}
function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return <button type="button" onClick={() => { void navigator.clipboard?.writeText(text); setDone(true); setTimeout(() => setDone(false), 1500); }}><Ic n={done ? "check" : "copy"} size={15} />{done ? "Copied" : "Copy"}</button>;
}

export interface ThreadActions { model?: string; onEdit(e: Entry): void; onTry(e: Entry): void; onFork(e: Entry): void; onUndo(title: string): void; onAgain(e: Entry): void }

export function Thread({ model, onEdit, onTry, onFork, onUndo, onAgain }: ThreadActions) {
  const log = useChat("log"), busy = useChat("busy"), upto = useChat("upto"), priv = useChat("priv");
  const cut = summaryAt(log, upto), lastAnswer = log.reduce((at, e, i) => e.k === "assistant" ? i : at, -1);
  const filesAbove = log.slice(0, cut + 1).some(e => e.files?.length);
  return (
    <ul className={s.log} aria-busy={busy} aria-label="Conversation">
      {log.map((e, i) => <li key={e.id} className={s[e.k]} role={e.k === "error" ? "alert" : undefined}>
        {e.k === "user" ? <>
          <div className={s.me}>{e.text}{!!(e.files?.length) && <span className={s.files}>{e.files.map(f => <span key={f.id || f.name} className={s.file}><Ic n="text" size={14} />{f.name}</span>)}</span>}</div>
          <div className={`${s.tools} ${s.mine}`}>{!priv && e.mid !== undefined && <Tool n="edit" label="Edit and ask again" disabled={busy} onClick={() => onEdit(e)} />}<Copy text={e.text} /></div></>
        : e.k === "assistant" ? <>
          {e.text ? <div className={an.an}><Md text={e.text} /></div> : <Waiting />}
          {!!e.text && !(busy && i === lastAnswer) && <div className={s.tools}><Copy text={e.text} />
            {!priv && e.mid !== undefined && i === lastAnswer && <Tool n="retry" label="Try again" disabled={busy || !model} onClick={() => onTry(e)} />}
            {!priv && e.mid !== undefined && <Tool n="fork" label="New chat from here" disabled={busy} onClick={() => onFork(e)} />}</div>}</>
        : e.k === "applied" ? <><Ic n="check" size={16} /><span>Applied: {e.href ? <a href={e.href}>{e.text}</a> : e.text}</span>{e.at && <time dateTime={e.at}>{clock(e.at)}</time>}
            {model && !priv && <button type="button" aria-label={`Undo ${e.text}`} disabled={busy} onClick={() => onUndo(e.text)}>Undo</button>}</>
        : e.k === "reads" ? <span className={s.did}><Ic n="check" size={16} />{e.reads!.length === 1 ? <ReadOne r={e.reads![0]} text={readLine(e.reads!)} /> : <details><summary>{readLine(e.reads!)}</summary><ul>{e.reads!.map((r, j) => <li key={j}><ReadOne r={r} text={r.words} /></li>)}</ul></details>}</span>
        : e.act === "usage" ? <><b>Usage limit reached</b> {e.text} <a href="https://chatgpt.com/settings/usage" target="_blank" rel="noreferrer noopener">Manage usage</a></>
        : e.act === "signin" ? <>{e.text} <a href={settingsHash("assistant")}>Sign in again</a></>
        : e.k === "next" ? e.text.replace(/^Next: /, "Planned next: ") : e.href ? <ReadOne r={e} text={e.text} /> : e.text}
        {e.again && model && <button type="button" className={s.link} disabled={busy} onClick={() => onAgain(e)}>Try again</button>}
      </li>).reduce<React.ReactNode[]>((all, li, i) => { all.push(li); if (i === cut && cut >= 0) all.push(<li key="cut" className={s.cutline} role="separator"><span>Messages above this line reach the model as a summary.{filesAbove && " The model cannot see files above it."}</span></li>); return all; }, [])}
    </ul>
  );
}
