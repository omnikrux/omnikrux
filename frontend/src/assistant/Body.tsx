import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Md } from "./Md";
import an from "./Answer.module.css";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure, patchJson, postJson } from "../api/http";
import { useMe } from "../api/session";
import { canDo } from "../api/useCan";
import { useAssistant, type AssistantContext } from "../features/shell/assistant";
import { useConfirm } from "../features/shell/ReviewSheet";
import { settingsHash } from "../route";
import { modelId, tokens, useConversations, useProviders, type Conversation, type Draft, type Prov } from "./api";
import { Card } from "./Card";
import { appName } from "../features/shell/apps";
import { useContext_ } from "./ctx";
import { useChanges } from "./useChanges";
import { chat, choose, remembered, entry, newChat, openChat, send as sendTurn, set as setChat, stopAnswer, useChat, type Entry } from "./chat";
import s from "./Body.module.css";

type Mode = "chat" | "changes" | "diff";
const VIEW_ONLY = "You can view only, so I can explain but not prepare changes.";

const when = (iso: string) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const suggestions = (c: AssistantContext | null | undefined, alone: boolean) => alone || !c || c.app === "hub"
  ? ["What can you help me with here?"]
  : [c.ref?.name ? `Explain ${c.ref.name} to me` : `What am I looking at in ${appName(c.app)}?`, "Is anything here unhealthy or unusual?"];
/** "Read Monitoring 6 times, Kubernetes once"; one read is just "Read Monitoring". */
export const readLine = (reads: NonNullable<Entry["reads"]>) => {
  const n = new Map<string, number>();
  for (const r of reads) n.set(r.from, (n.get(r.from) ?? 0) + 1);
  return `Read ${[...n].map(([from, k]) => reads.length === 1 ? from : `${from} ${k === 1 ? "once" : `${k} times`}`).join(", ")}`;
};
const panels = (doc: unknown): string[] => Array.isArray((doc as { panels?: unknown })?.panels) ? (doc as { panels: { title?: string }[] }).panels.map(p => p.title ?? "Untitled panel") : [];

/** A read, or a line with a documentation page behind it. */
export const ReadOne = ({ r, text }: { r: { href?: string }; text: string }) => r.href && /^https:\/\/omnikrux\.com\//.test(r.href) ? <a href={r.href} target="_blank" rel="noreferrer noopener">{text}</a> : <>{text}</>;

/** Why there is no model: nothing added, all off, or one that failed its check (with a button to check again). */
function Empty({ list, qc }: { list: Prov[]; qc: QueryClient }) {
  const bad = list.find(p => p.enabled && p.check_error), [busy, setBusy] = useState(false), [again, setAgain] = useState<string | null>(null);
  if (!bad) return <p className={s.note}>{list.length ? "Every provider is turned off." : "No model is set up yet."} <a href={settingsHash("assistant")}>Open the OmniKrux assistant settings.</a></p>;
  const check = async () => { setBusy(true); setAgain(null); try { await postJson(`/api/assistant/providers/${encodeURIComponent(bad.id)}/check`); await qc.invalidateQueries({ queryKey: ["assistant"] }); } catch (e) { setAgain(failure(e)); } setBusy(false); };
  return <div className={s.note} role="status"><p>Provider {bad.name} is not reachable: {bad.check_error}</p>
    <button type="button" className={s.again} disabled={busy} onClick={() => void check()}>{busy ? "Checking…" : "Check again"}</button>{again && <p role="alert" className={s.err}>{again}</p>}</div>;
}

/** A long wait is shown as time passed, so it does not look hung. */
export function Waiting() {
  const [sec, setSec] = useState(0);
  useEffect(() => { const t = setInterval(() => setSec(n => n + 1), 1000); return () => clearInterval(t); }, []);
  return <span className={s.dots}><span role="status">Thinking…</span><span aria-hidden="true"> {sec}s</span>{sec >= 20 && " A large model on your own machine can take several minutes. Stop works at any time."}</span>;
}

export default function Body() {
  const me = useMe().data, ctx = useContext_(), qc = useQueryClient();
  const can = canDo(me?.grants ?? [], "assistant", "operator");
  const providers = useProviders(), convs = useConversations();
  const proposals = useAssistant("proposals") as Draft[];
  const [mode, setMode] = useState<Mode>("chat");
  // The chat itself lives in the store, so the page and this window show one chat and one running answer.
  const conv = useChat("conv"), log = useChat("log"), loading = useChat("loading"), announce = useChat("announce"), text = useChat("text"), busy = useChat("busy"), alone = useChat("alone"), chosen = useChat("chosen");
  const lastAnswer = log.reduce<Entry | undefined>((at, e) => e.k === "assistant" ? e : at, undefined);
  const [renaming, setRenaming] = useState<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const panel = useRef<HTMLDivElement>(null), near = useRef(true);
  const [ask, confirm] = useConfirm();
  const setLog = (f: (l: Entry[]) => Entry[]) => setChat({ log: f(chat().log) });

  const options = (providers.data?.providers ?? []).filter(p => p.enabled).flatMap(p => p.models.map(m => ({ p, v: modelId(p, m) })));
  const model = options.find(o => o.v === chosen) ?? options[0];
  const { ordered, mine, onReview, remove, sheet } = useChanges(model?.v, qc);
  // The box is disabled until a model is known, so focus waits for it.
  const open = useAssistant("win").mode !== "min"; // the window stays mounted while minimized
  useEffect(() => { if (model && open) box.current?.focus({ preventScroll: true }); }, [!!model, open]);
  // Follow the newest text, but never pull the page down when the person has scrolled up to read.
  const hold = useAssistant("hold"); // a hidden window cannot scroll, so follow again once it shows
  useEffect(() => { const p = panel.current; if (p && near.current) p.scrollTop = p.scrollHeight; }, [log, proposals.length, open, hold]);
  // A fresh look at the models each time the window opens, so a provider added a moment ago shows at once.
  useEffect(() => { if (open) void qc.invalidateQueries({ queryKey: ["assistant", "providers"] }); }, [qc, open]);
  // The chat left open last time comes back once, unless a chat is already open (the page or the window opened it).
  useEffect(() => { const c = remembered(); if (c && !chat().conv && !chat().busy) openChat(c); }, []);

  // `step`: the window sends this turn by itself; the person sees the step, not the words, and gets none of them back.
  const send = useCallback(async (words: string, step?: string) => {
    if (!model) return;
    near.current = true;
    await sendTurn(words, { step, model: model.v, qc });
    // Focus returns to the box only when nothing else (a sheet, settings) holds it.
    const at = document.activeElement;
    if (!at || at === document.body || at === box.current) box.current?.focus({ preventScroll: true });
  }, [model, qc]);

  const submit = () => { if (busy || !model || !text.trim()) return; void send(text); };
  const key = (e: KeyboardEvent) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } };
  const diffs = ordered.filter(p => p.kind.startsWith("dashboard") && p.after != null);
  const tabs: [Mode, string][] = [["chat", "Chat"], ...(ordered.length >= 2 ? [["changes", `Changes (${ordered.length})`] as [Mode, string]] : []), ...(diffs.length ? [["diff", "Before and after"] as [Mode, string]] : [])];
  const shown = tabs.some(t => t[0] === mode) ? mode : "chat";

  async function rename(c: Conversation, title: string) {
    setRenaming(null);
    if (!title.trim() || title === c.title) return;
    try { await patchJson(`/api/assistant/conversations/${encodeURIComponent(c.id)}`, { title: title.trim() }); } catch (e) { setLog(l => [...l, entry("error", failure(e))]); }
    void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] });
  }
  async function drop(c: Conversation) {
    if (!await ask({ title: `Delete "${c.title}"?`, text: "The conversation is removed for good. Prepared changes stay.", confirmLabel: "Delete", danger: true })) return;
    try { await deleteEmpty(`/api/assistant/conversations/${encodeURIComponent(c.id)}`); } catch (e) { setLog(l => [...l, entry("error", failure(e))]); return; }
    if (c.id === conv) newChat();
    void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] });
    box.current?.focus({ preventScroll: true }); // the Delete button is gone, so focus would fall to the page
  }
  const current = convs.data?.find(c => c.id === conv);

  return (
    <div className={s.body}>
      <div className={s.top}>
        {tabs.length > 1 && <div role="tablist" aria-label="Window mode" className={s.tabs}>{tabs.map(([m, label]) =>
          <button key={m} type="button" role="tab" id={`as-tab-${m}`} aria-selected={shown === m} aria-controls="as-panel" onClick={() => setMode(m)}>{label}</button>)}</div>}
        <div className={s.conv}>
          <select aria-label="Conversation" value={conv ?? ""} onChange={e => { if (!e.target.value) newChat(); else openChat(e.target.value); }}>
            <option value="">New conversation</option>
            {(convs.data ?? []).map(c => <option key={c.id} value={c.id}>{c.title} ({when(c.updated_at)}{c.answered === false ? ", no answer" : ""})</option>)}
          </select>
          {current && (renaming === current.id
            ? <input autoFocus aria-label="Conversation name" defaultValue={current.title} maxLength={80} onBlur={e => void rename(current, e.target.value)} onKeyDown={e => { if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") { e.stopPropagation(); setRenaming(null); } }} />
            : <><button type="button" onClick={() => setRenaming(current.id)}>Rename</button><button type="button" onClick={() => void drop(current)}>Delete</button></>)}
        </div>
      </div>
      <div id="as-panel" role="tabpanel" aria-labelledby={`as-tab-${shown}`} className={s.panel} tabIndex={-1} ref={panel} onScroll={e => { const p = e.currentTarget; near.current = p.scrollHeight - p.scrollTop - p.clientHeight < 48; }}>
        {shown === "chat" && <>
          {!providers.isPending && !model && <Empty list={providers.data?.providers ?? []} qc={qc} />}
          {providers.isError && <p role="alert" className={s.err}>The models could not be read. {failure(providers.error)}</p>}
          {loading && log.length === 0 && <p className={s.note} role="status">Opening the conversation…</p>}
          {log.length === 0 && model && !loading && <>
            <p className={s.note}>Ask about what you are looking at. I read first, and I only prepare a change for you to review.</p>
            <div className={s.start} role="group" aria-label="Suggestions">{suggestions(ctx, alone).map(q => <button key={q} type="button" onClick={() => void send(q)}>{q}</button>)}</div></>}
          <ul className={s.log} aria-busy={busy} aria-label="Conversation">
            {log.map(e => <li key={e.id} className={s[e.k]} role={e.k === "error" ? "alert" : undefined}>{e.k === "assistant" ? (e.text ? <div className={an.an}><Md text={e.text} live={busy && e === lastAnswer} /></div> : <Waiting />)
              : e.k === "applied" ? <><span aria-hidden="true">✓</span><span data-line>Applied: {e.href ? <a href={e.href}>{e.text}</a> : e.text}</span>{e.at && <time dateTime={e.at}>{clock(e.at)}</time>}
                {model && <button type="button" aria-label={`Undo ${e.text}`} disabled={busy} onClick={() => void send(`Prepare the reverse of the applied change: ${e.text}.`)}>Undo</button>}</>
              : e.k === "reads" ? (e.reads!.length === 1 ? <ReadOne r={e.reads![0]} text={readLine(e.reads!)} /> : <details><summary>{readLine(e.reads!)}</summary><ul>{e.reads!.map((r, i) => <li key={i}><ReadOne r={r} text={r.words} /></li>)}</ul></details>)
              : e.act === "usage" ? <><b>Usage limit reached</b> {e.text} <a href="https://chatgpt.com/settings/usage" target="_blank" rel="noreferrer noopener">Manage usage</a></> : e.act === "signin" ? <>{e.text} <a href={settingsHash("assistant")}>Sign in again</a></> : e.href ? <ReadOne r={e} text={e.text} /> : e.text}
              {e.again && model && <button type="button" className={s.again} disabled={busy} onClick={() => { const a = e.again!; setLog(l => l.filter(x => x.id !== e.id && x.id !== a.line)); void send(a.words, a.step); }}>Try again</button>}</li>)}
          </ul>
          <p className={s.sr} role="status">{busy ? "" : [...log].reverse().find(e => e.k === "assistant")?.text}</p>
          <p className={s.sr} role="status">{announce}</p>
          {mine.map(d => <Card key={d.id} draft={d} canApply={can} onReview={onReview} onDismiss={d2 => void remove(d2)} />)}
        </>}
        {shown === "changes" && <ol className={s.seq} aria-label="Prepared changes, in order">{ordered.map(d => <li key={d.id}><Card draft={d} canApply={can} onReview={onReview} onDismiss={d2 => void remove(d2)} /></li>)}</ol>}
        {shown === "diff" && diffs.map(d => {
          const a = panels(d.before), b = panels(d.after);
          return <section key={d.id} className={s.ba} aria-label={d.title}><h3>{d.title}</h3>
            <div><h4>Before</h4><ul>{a.map((t, i) => <li key={i} data-gone={!b.includes(t) || undefined}>{t}</li>)}</ul></div>
            <div><h4>After</h4><ul>{b.map((t, i) => <li key={i} data-new={!a.includes(t) || undefined}>{t}</li>)}</ul></div>
          </section>;
        })}
      </div>
      <form className={s.composer} onSubmit={e => { e.preventDefault(); submit(); }}>
        {!can && <p className={s.note} role="status">{VIEW_ONLY}</p>}
        <textarea ref={box} aria-label="Message the OmniKrux assistant" rows={2} value={text} maxLength={8000} placeholder={model ? "Ask the OmniKrux assistant" : "No model is ready yet"} disabled={!model} onChange={e => setChat({ text: e.target.value })} onKeyDown={key} />
        <div className={s.row}>
          <select aria-label="Model" value={model?.v ?? ""} onChange={e => choose(e.target.value)} disabled={options.length < 2}>
            {options.map(o => <option key={o.v} value={o.v}>{o.p.name}: {o.v.slice(o.p.id.length + 1)}</option>)}
          </select>
          <label className={s.chk}><input type="checkbox" checked={alone} onChange={e => setChat({ alone: e.target.checked })} />Ask without this page</label>
          <span className={s.grow} />
          {busy ? <button type="button" onClick={stopAnswer}>Stop</button> : <button type="submit" className={s.go} disabled={!text.trim() || !model}>Send</button>}
        </div>
        {model && <p className={s.sub}>{model.p.kind === "chatgpt" && <b>Using ChatGPT plan. </b>}Sent to {model.p.name} ({model.p.local || model.p.on_network ? "on your network" : "remote"}){model.p.usage ? `. ${tokens(model.p.usage.used)} tokens used this month${model.p.usage.cap ? ` of ${tokens(model.p.usage.cap)}` : ""}.` : "."}</p>}
      </form>
      {sheet}{confirm}
    </div>
  );
}
