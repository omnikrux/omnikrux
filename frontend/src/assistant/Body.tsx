import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Md } from "./Md";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure, getJson, HttpError, patchJson, postEmpty, postJson } from "../api/http";
import { useMe } from "../api/session";
import { canDo } from "../api/useCan";
import { get, put, useAssistant, type AssistantContext } from "../features/shell/assistant";
import { useConfirm } from "../features/shell/ReviewSheet";
import { settingsHash } from "../route";
import { modelId, streamTurn, tokens, useConversations, useProviders, type Conversation, type Draft, type Prov, type Said } from "./api";
import { Card, Done } from "./Card";
import { appName } from "../features/shell/apps";
import { useContext_ } from "./ctx";
import { useReview, type Applied } from "./review";
import s from "./Body.module.css";

type Mode = "chat" | "changes" | "diff";
type Entry = { id: number; k: "user" | "assistant" | "tool" | "prep" | "error" | "stopped"; text: string; href?: string; act?: "usage" | "signin" | "retry" | null };
const KEY_MODEL = "omnikrux.assistant.model", KEY_CONV = "omnikrux.assistant.conversation";
const VIEW_ONLY = "You can view only, so I can explain but not prepare changes.";
let seq = 0;
const entry = (k: Entry["k"], text: string, act?: Entry["act"]): Entry => ({ id: ++seq, k, text, act });
const when = (iso: string) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const suggestions = (c: AssistantContext | null | undefined, alone: boolean) => alone || !c || c.app === "hub"
  ? ["What can you help me with here?"]
  : [c.ref?.name ? `Explain ${c.ref.name} to me` : `What am I looking at in ${appName(c.app)}?`, "Is anything here unhealthy or unusual?"];
/** The turn the window sends by itself once a draft with a next step is applied: what was applied, what it made, what comes next. */
const carry = (d: Draft, r: Applied) => {
  const m = r.made && [r.made.name && `"${r.made.name}"`, r.made.id && `id ${r.made.id}`].filter(Boolean).join(", ");
  // Quoted as a report, never as the person's request: the title, the name and the next step are not the person's words.
  return `The change "${d.title}" was applied.${m ? ` It made ${m}.` : ""} The next step you planned, in your words: "${d.then}" Prepare only that step, and only if it still fits what I asked for.`;
};
const panels = (doc: unknown): string[] => Array.isArray((doc as { panels?: unknown })?.panels) ? (doc as { panels: { title?: string }[] }).panels.map(p => p.title ?? "Untitled panel") : [];

/** Why there is no model: nothing added, all off, or one that failed its check (with a button to check again). */
function Empty({ list, qc }: { list: Prov[]; qc: QueryClient }) {
  const bad = list.find(p => p.enabled && p.check_error), [busy, setBusy] = useState(false), [again, setAgain] = useState<string | null>(null);
  if (!bad) return <p className={s.note}>{list.length ? "Every provider is turned off." : "No model is set up yet."} <a href={settingsHash("assistant")}>Open the OmniKrux assistant settings.</a></p>;
  const check = async () => { setBusy(true); setAgain(null); try { await postJson(`/api/assistant/providers/${encodeURIComponent(bad.id)}/check`); await qc.invalidateQueries({ queryKey: ["assistant"] }); } catch (e) { setAgain(failure(e)); } setBusy(false); };
  return <div className={s.note} role="status"><p>Provider {bad.name} is not reachable: {bad.check_error}</p>
    <button type="button" className={s.again} disabled={busy} onClick={() => void check()}>{busy ? "Checking…" : "Check again"}</button>{again && <p role="alert" className={s.err}>{again}</p>}</div>;
}

/** A long wait is shown as time passed, so it does not look hung. */
function Waiting() {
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
  const [conv, setConv] = useState<string | null>(() => localStorage.getItem(KEY_CONV));
  const [log, setLog] = useState<Entry[]>([]);
  const [loading, setLoading] = useState(false);
  const [applied, setApplied] = useState<{ d: Draft; r: Applied; conv: string | null }[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [alone, setAlone] = useState(false);
  const [chosen, setChosen] = useState(() => localStorage.getItem(KEY_MODEL) ?? "");
  const [renaming, setRenaming] = useState<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null), stop = useRef<AbortController | null>(null), fresh = useRef<string | null>(null);
  const panel = useRef<HTMLDivElement>(null), near = useRef(true);
  const convNow = useRef(conv), carried = useRef(new Set<string>()), done = useRef(new Set<string>());
  convNow.current = conv;
  const [next, setNext] = useState<{ conv: string; words: string } | null>(null);
  const { review, sheet } = useReview();
  const [ask, confirm] = useConfirm();

  const options = (providers.data?.providers ?? []).filter(p => p.enabled).flatMap(p => p.models.map(m => ({ p, v: modelId(p, m) })));
  const model = options.find(o => o.v === chosen) ?? options[0];
  // The box is disabled until a model is known, so focus waits for it.
  const open = useAssistant("win").mode !== "min"; // the window stays mounted while minimized
  useEffect(() => { if (model && open) box.current?.focus({ preventScroll: true }); }, [!!model, open]);
  useEffect(() => () => stop.current?.abort(), []);
  // Follow the newest text, but never pull the page down when the person has scrolled up to read.
  const hold = useAssistant("hold"); // a hidden window cannot scroll, so follow again once it shows
  useEffect(() => { const p = panel.current; if (p && near.current) p.scrollTop = p.scrollHeight; }, [log, proposals.length, open, hold]);
  // A fresh look at the models each time the window opens, so a provider added a moment ago shows at once.
  useEffect(() => { if (open) void qc.invalidateQueries({ queryKey: ["assistant", "providers"] }); }, [qc, open]);
  useEffect(() => { if (conv) localStorage.setItem(KEY_CONV, conv); else localStorage.removeItem(KEY_CONV); }, [conv]);

  // The conversation comes from the server; a turn that just made its id already holds the log.
  useEffect(() => {
    if (!conv || fresh.current === conv) { setLoading(false); return; }
    const gone = new AbortController();
    setLoading(true);
    getJson<{ messages: Said[] }>(`/api/assistant/conversations/${encodeURIComponent(conv)}`, gone.signal)
      .then(c => { setLog(c.messages.flatMap(m => [
        ...(m.text ? [entry(m.role, m.text), ...(m.meta?.stopped ? [entry("stopped", "This answer was stopped.")] : [])] : []),
        ...(m.meta?.error ? [entry("error", m.meta.error)] : []),
      ])); near.current = true; setLoading(false); }, e => { if (!gone.signal.aborted) { setLog(e instanceof HttpError && e.status === 404 ? [] : [entry("error", failure(e))]); setConv(null); setLoading(false); } }); // a remembered chat of another account or a deleted one is not an error
    return () => gone.abort();
  }, [conv]);

  const refresh = useCallback(async () => {
    try { const d = await getJson<Draft[] | { proposals: Draft[] }>("/api/assistant/proposals"); put({ proposals: Array.isArray(d) ? d : d.proposals }); } catch { /* the pill polls again */ }
    void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] });
    void qc.invalidateQueries({ queryKey: ["assistant", "providers"] });
  }, [qc]);

  const send = useCallback(async (words: string, own?: Entry[]) => {
    if (!words.trim() || busy || !model) return;
    const c = ctx ?? { app: "hub" };
    const context = alone ? { app: c.app } : { ...c, selection: c.selection?.slice(0, 20) };
    const mine = entry("assistant", "");
    setText(t => t === words ? "" : t);
    setLog(l => [...l, ...(own ?? [entry("user", words)]), mine]);
    near.current = true;
    setBusy(true);
    const ctl = stop.current = new AbortController();
    const edit = (f: (e: Entry) => Entry) => setLog(l => l.map(e => e.id === mine.id ? f(e) : e));
    let sawDone = false, cut = false, failed = false, said = false;
    try {
      for await (const ev of streamTurn({ conversation_id: conv ?? undefined, text: words, context, model_id: model.v }, ctl.signal)) {
        if (ctl.signal.aborted) break;
        if (ev.event === "text" || ev.event === "tool" || ev.event === "proposal" || ev.event === "error") said = true;
        if (ev.event === "id") { fresh.current = ev.data; setConv(ev.data); }
        else if (ev.event === "text") edit(e => ({ ...e, text: e.text + ev.data.text }));
        else if (ev.event === "tool") setLog(l => { // lines about the work sit above the answer they belong to
          const at = l.findIndex(e => e.id === mine.id), add = (e: Entry) => at < 0 ? [...l, e] : [...l.slice(0, at), e, ...l.slice(at)];
          if (ev.data.not_prepared) { const k = l.filter(e => e.k !== "prep"), i = k.findIndex(e => e.id === mine.id), w = entry("tool", `Nothing prepared: ${ev.data.not_prepared}`); return i < 0 ? [...k, w] : [...k.slice(0, i), w, ...k.slice(i)]; }
          return ev.data.name.includes("prepare_") ? (l.some(e => e.k === "prep") ? l : add(entry("prep", "Preparing a change…"))) : add({ ...entry("tool", `${ev.data.failed ? "Couldn't read" : "Read"} ${ev.data.read_from}`), href: ev.data.link });
        });
        else if (ev.event === "proposal") { setLog(l => l.filter(e => e.k !== "prep")); put({ proposals: [...get("proposals").filter(p => p.id !== ev.data.id), ev.data] }); }
        else if (ev.event === "error") { setLog(l => [...l, entry("error", ev.data.message, ev.data.action)]); setText(t => t || words); }
        else if (ev.event === "usage") void qc.invalidateQueries({ queryKey: ["assistant", "providers"] });
        else if (ev.event === "done") { sawDone = true; cut = !!ev.data.stopped; }
      }
    } catch (e) { failed = true; if (!ctl.signal.aborted) { setLog(l => [...l.filter(x => x.id !== mine.id || x.text), entry("error", failure(e))]); setText(t => t || words); } }
    if (ctl.signal.aborted) { if (stop.current === ctl) setLog(l => [...l, entry("stopped", "You stopped this answer.")]); }
    else if (!failed && (!sawDone || cut)) setLog(l => [...l, entry("error", "This answer is incomplete.")]);
    else if (!failed && !said) { setLog(l => [...l, entry("error", "The model sent no answer. Ask again, or pick another model.")]); setText(t => t || words); }
    if (stop.current !== ctl) { void refresh(); return; }
    setLog(l => l.filter(e => e.k !== "prep" && (e.id !== mine.id || e.text)));
    setBusy(false);
    void refresh();
    // Focus returns to the box only when nothing else (a sheet, settings) holds it.
    const at = document.activeElement;
    if (!at || at === document.body || at === box.current) box.current?.focus({ preventScroll: true });
  }, [alone, busy, conv, ctx, model, qc, refresh]);

  const submit = () => { if (busy || !model || !text.trim()) return; void send(text); };
  const key = (e: KeyboardEvent) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } };
  // The running turn is let go, so what it still has to say cannot land in the conversation opened next.
  const leave = () => { stop.current?.abort(); stop.current = null; fresh.current = null; setBusy(false); };
  const fresh_ = () => { leave(); setConv(null); setLog([]); };
  const remove = async (d: Draft) => { put({ proposals: get("proposals").filter(p => p.id !== d.id) }); try { await deleteEmpty(`/api/assistant/proposals/${encodeURIComponent(d.id)}`); } catch { /* it expires anyway */ } };
  // Applied, not dismissed: the person's own agent reads which, and what was made (change_status).
  const onReview = async (d: Draft) => {
    const r = await review(d);
    if (!r) return;
    setApplied(a => [...a, { d, r, conv }]);
    put({ proposals: get("proposals").filter(p => p.id !== d.id) });
    // Kept off the list here even if marking it fails, so a refresh never offers a done change again; one retry.
    done.current.add(d.id);
    const mark = () => postEmpty(`/api/assistant/proposals/${encodeURIComponent(d.id)}/applied`, r.made ?? {});
    void mark().catch(mark).catch(() => { /* it expires anyway */ });
    // Carry on once, and only in the conversation that is open: never without `then`, after a failed apply or a dismiss.
    if (d.then && d.conversation_id && d.conversation_id === convNow.current && !carried.current.has(d.id)) { carried.current.add(d.id); setNext({ conv: d.conversation_id, words: carry(d, r) }); }
  };
  useEffect(() => {
    if (!next) return;
    if (next.conv !== conv) setNext(null);
    else if (!busy && model) { setNext(null); void send(next.words); }
  }, [next, conv, busy, model, send]);

  // A change from the person's own agent (MCP) has no conversation and waits here too.
  const ordered = proposals.filter(p => !done.current.has(p.id)).sort((a, b) => String(a.created_at).localeCompare(String(b.created_at))) as Draft[];
  const mine = ordered.filter(p => !p.conversation_id || p.conversation_id === conv);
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
    if (c.id === conv) fresh_();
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
          <select aria-label="Conversation" value={conv ?? ""} onChange={e => { if (!e.target.value) fresh_(); else { leave(); setConv(e.target.value); } }}>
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
            {log.map(e => <li key={e.id} className={s[e.k]} role={e.k === "error" ? "alert" : undefined}>{e.k === "assistant" ? (e.text ? <Md text={e.text} /> : <Waiting />) : e.act === "usage" ? <><b>Usage limit reached</b> {e.text} <a href="https://chatgpt.com/settings/usage" target="_blank" rel="noreferrer noopener">Manage usage</a></> : e.act === "signin" ? <>{e.text} <a href={settingsHash("assistant")}>Sign in again</a></> : e.href && /^https:\/\/omnikrux\.com\//.test(e.href) ? <a href={e.href} target="_blank" rel="noreferrer noopener">{e.text}</a> : e.text}</li>)}
          </ul>
          <p className={s.sr} role="status">{busy ? "" : [...log].reverse().find(e => e.k === "assistant")?.text}</p>
          {mine.map(d => <Card key={d.id} draft={d} canApply={can} onReview={onReview} onDismiss={d2 => void remove(d2)} />)}
          {applied.filter(a => a.conv === conv).map(a => <Done key={a.d.id} title={a.d.title} result={a.r} onReverse={model ? () => void send(`Prepare the reverse of the change you prepared: ${a.d.title}.`) : undefined} />)}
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
        <textarea ref={box} aria-label="Message the OmniKrux assistant" rows={2} value={text} maxLength={8000} placeholder={model ? "Ask the OmniKrux assistant" : "No model is ready yet"} disabled={!model} onChange={e => setText(e.target.value)} onKeyDown={key} />
        <div className={s.row}>
          <select aria-label="Model" value={model?.v ?? ""} onChange={e => { setChosen(e.target.value); localStorage.setItem(KEY_MODEL, e.target.value); }} disabled={options.length < 2}>
            {options.map(o => <option key={o.v} value={o.v}>{o.p.name}: {o.v.slice(o.p.id.length + 1)}</option>)}
          </select>
          <label className={s.chk}><input type="checkbox" checked={alone} onChange={e => setAlone(e.target.checked)} />Ask without this page</label>
          <span className={s.grow} />
          {busy ? <button type="button" onClick={() => stop.current?.abort()}>Stop</button> : <button type="submit" className={s.go} disabled={!text.trim() || !model}>Send</button>}
        </div>
        {model && <p className={s.sub}>{model.p.kind === "chatgpt" && <b>Using ChatGPT plan. </b>}Sent to {model.p.name} ({model.p.local || model.p.on_network ? "on your network" : "remote"}){model.p.usage ? `. ${tokens(model.p.usage.used)} tokens used this month${model.p.usage.cap ? ` of ${tokens(model.p.usage.cap)}` : ""}.` : "."}</p>}
      </form>
      {sheet}{confirm}
    </div>
  );
}
