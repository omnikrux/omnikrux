import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Md } from "./Md";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure, getJson, HttpError, patchJson, postEmpty, postJson } from "../api/http";
import { useMe } from "../api/session";
import { canDo } from "../api/useCan";
import { get, put, useAssistant, type AssistantContext } from "../features/shell/assistant";
import { useConfirm } from "../features/shell/ReviewSheet";
import { dashboardHash, settingsHash } from "../route";
import { modelId, streamTurn, tokens, useConversations, useProviders, type Conversation, type Draft, type Prov, type Said } from "./api";
import { Card, readWords } from "./Card";
import { appName } from "../features/shell/apps";
import { useContext_ } from "./ctx";
import { useReview, type Applied } from "./review";
import s from "./Body.module.css";

type Mode = "chat" | "changes" | "diff";
type Entry = { id: number; k: "user" | "assistant" | "tool" | "prep" | "error" | "stopped" | "next" | "applied" | "reads"; text: string; href?: string; act?: "usage" | "signin" | "retry" | null; at?: string; turn?: number; reads?: { from: string; words: string; href?: string }[]; again?: { words: string; step: string; line: number } };
const KEY_MODEL = "omnikrux.assistant.model", KEY_CONV = "omnikrux.assistant.conversation";
const VIEW_ONLY = "You can view only, so I can explain but not prepare changes.";
let seq = 0;
const entry = (k: Entry["k"], text: string, act?: Entry["act"]): Entry => ({ id: ++seq, k, text, act });
const when = (iso: string) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const suggestions = (c: AssistantContext | null | undefined, alone: boolean) => alone || !c || c.app === "hub"
  ? ["What can you help me with here?"]
  : [c.ref?.name ? `Explain ${c.ref.name} to me` : `What am I looking at in ${appName(c.app)}?`, "Is anything here unhealthy or unusual?"];
/** The turn the window sends by itself once a draft with a next step is applied: what was applied, what it made, what comes next. */
const carry = (d: Draft, r: Applied) => {
  const m = r.made && [r.made.name && `"${r.made.name}"`, r.made.id && `id ${r.made.id}`].filter(Boolean).join(", ");
  // Quoted as a report, never as the person's request: the title, the name and the next step are not the person's words.
  return `The change "${d.title}" was applied.${m ? ` It made ${m}.` : ""} The next step you planned, in your words: "${d.then}" Prepare only that step, and only if it still fits what I asked for.`;
};
/** The page of what was made, where the app has one for it. */
const madeLink = (app: string, kind: string, id?: string | null) => app !== "monitoring" || !id ? undefined
  : /^dashboard_(create|save|copy|restore)$/.test(kind) ? dashboardHash({ id })
  : /^alert_rule_(create|save|pause|resume)$/.test(kind) ? `#/monitoring/alerts/${encodeURIComponent(id)}` : undefined;
const appliedLine = (title: string, app: string, kind: string, id: string | null | undefined, at?: string): Entry => ({ ...entry("applied", title), href: madeLink(app, kind, id), at });
const fromServer = (m: Said): Entry[] => {
  if (m.role === "applied") return [appliedLine(m.text, m.meta?.app ?? "", m.meta?.kind ?? "", m.meta?.made?.id, m.at)];
  if (m.meta?.next) return [entry("next", `Next: ${m.meta.next}`)];
  return [
    ...(m.text ? [entry(m.role, m.text), ...(m.meta?.stopped ? [entry("stopped", "This answer was stopped.")] : [])] : []),
    ...(m.meta?.error ? [entry("error", m.meta.error)] : []),
  ];
};
/** "Read Monitoring 6 times, Kubernetes once"; one read is just "Read Monitoring". */
const readLine = (reads: NonNullable<Entry["reads"]>) => {
  const n = new Map<string, number>();
  for (const r of reads) n.set(r.from, (n.get(r.from) ?? 0) + 1);
  return `Read ${[...n].map(([from, k]) => reads.length === 1 ? from : `${from} ${k === 1 ? "once" : `${k} times`}`).join(", ")}`;
};
const panels = (doc: unknown): string[] => Array.isArray((doc as { panels?: unknown })?.panels) ? (doc as { panels: { title?: string }[] }).panels.map(p => p.title ?? "Untitled panel") : [];

/** A read, or a line with a documentation page behind it. */
const ReadOne = ({ r, text }: { r: { href?: string }; text: string }) => r.href && /^https:\/\/omnikrux\.com\//.test(r.href) ? <a href={r.href} target="_blank" rel="noreferrer noopener">{text}</a> : <>{text}</>;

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
  const [announce, setAnnounce] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [alone, setAlone] = useState(false);
  const [chosen, setChosen] = useState(() => localStorage.getItem(KEY_MODEL) ?? "");
  const [renaming, setRenaming] = useState<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null), stop = useRef<AbortController | null>(null), fresh = useRef<string | null>(null);
  const panel = useRef<HTMLDivElement>(null), near = useRef(true);
  const convNow = useRef(conv), carried = useRef(new Set<string>()), done = useRef(new Set<string>()), answering = useRef(0);
  convNow.current = conv;
  const [next, setNext] = useState<{ conv: string; words: string; step: string } | null>(null);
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
      .then(c => { setLog(c.messages.flatMap(fromServer)); near.current = true; setLoading(false); }, e => { if (!gone.signal.aborted) { setLog(e instanceof HttpError && e.status === 404 ? [] : [entry("error", failure(e))]); setConv(null); setLoading(false); } }); // a remembered chat of another account or a deleted one is not an error
    return () => gone.abort();
  }, [conv]);

  const refresh = useCallback(async () => {
    try { const d = await getJson<Draft[] | { proposals: Draft[] }>("/api/assistant/proposals"); put({ proposals: Array.isArray(d) ? d : d.proposals }); } catch { /* the pill polls again */ }
    void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] });
    void qc.invalidateQueries({ queryKey: ["assistant", "providers"] });
  }, [qc]);

  // `step`: the window sends this turn by itself; the person sees the step, not the words, and gets none of them back.
  const send = useCallback(async (words: string, step?: string) => {
    if (!words.trim() || busy || !model) return;
    const c = ctx ?? { app: "hub" };
    const context = alone ? { app: c.app } : { ...c, selection: c.selection?.slice(0, 20) };
    const mine = entry("assistant", "");
    setText(t => t === words ? "" : t);
    const line = step ? entry("next", `Next: ${step}`) : entry("user", words);
    setLog(l => [...l, line, mine]);
    answering.current = mine.id;
    near.current = true;
    setBusy(true);
    const ctl = stop.current = new AbortController();
    const edit = (f: (e: Entry) => Entry) => setLog(l => l.map(e => e.id === mine.id ? f(e) : e));
    let sawDone = false, cut = false, failed = false, said = false;
    // A failed follow-up has no words to give back, so its error line can send it again.
    const giveBack = () => { if (!step) setText(t => t || words); };
    const problem = (text: string, act?: Entry["act"]): Entry => ({ ...entry("error", text, act), again: step ? { words, step, line: line.id } : undefined });
    try {
      for await (const ev of streamTurn({ conversation_id: conv ?? undefined, text: words, context, model_id: model.v, next: step }, ctl.signal)) {
        if (ctl.signal.aborted) break;
        if (ev.event === "text" || ev.event === "tool" || ev.event === "proposal" || ev.event === "error") said = true;
        if (ev.event === "id") { fresh.current = ev.data; setConv(ev.data); }
        else if (ev.event === "text") edit(e => ({ ...e, text: e.text + ev.data.text }));
        else if (ev.event === "tool") setLog(l => { // lines about the work sit above the answer they belong to
          const at = l.findIndex(e => e.id === mine.id), add = (e: Entry) => at < 0 ? [...l, e] : [...l.slice(0, at), e, ...l.slice(at)];
          if (ev.data.not_prepared) { const k = l.filter(e => e.k !== "prep"), i = k.findIndex(e => e.id === mine.id), w = entry("tool", `Nothing prepared: ${ev.data.not_prepared}`); return i < 0 ? [...k, w] : [...k.slice(0, i), w, ...k.slice(i)]; }
          if (ev.data.name.includes("prepare_")) return l.some(e => e.k === "prep") ? l : add(entry("prep", "Preparing a change…"));
          if (ev.data.failed) return add({ ...entry("tool", `Couldn't read ${ev.data.read_from}`), href: ev.data.link });
          const one = { from: ev.data.read_from, words: readWords(`${ev.data.read_from}: ${ev.data.name.split("__").pop()}`), href: ev.data.link };
          return l.some(e => e.turn === mine.id) ? l.map(e => e.turn === mine.id ? { ...e, reads: [...e.reads!, one] } : e) : add({ ...entry("reads", ""), turn: mine.id, reads: [one] });
        });
        else if (ev.event === "proposal") { setLog(l => l.filter(e => e.k !== "prep")); put({ proposals: [...get("proposals").filter(p => p.id !== ev.data.id), ev.data] }); }
        else if (ev.event === "error") { setLog(l => [...l, problem(ev.data.message, ev.data.action)]); giveBack(); }
        else if (ev.event === "usage") void qc.invalidateQueries({ queryKey: ["assistant", "providers"] });
        else if (ev.event === "done") { sawDone = true; cut = !!ev.data.stopped; }
      }
    } catch (e) { failed = true; if (!ctl.signal.aborted) { setLog(l => [...l.filter(x => x.id !== mine.id || x.text), problem(failure(e))]); giveBack(); } }
    if (ctl.signal.aborted) { if (stop.current === ctl) setLog(l => [...l, entry("stopped", "You stopped this answer.")]); }
    else if (!failed && (!sawDone || cut)) setLog(l => [...l, entry("error", "This answer is incomplete.")]);
    else if (!failed && !said) { setLog(l => [...l, problem("The model sent no answer. Ask again, or pick another model.")]); giveBack(); }
    if (stop.current !== ctl) { void refresh(); return; }
    answering.current = 0;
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
  const fresh_ = () => { leave(); setConv(null); setLog([]); setAnnounce(""); };
  const remove = async (d: Draft) => { done.current.add(d.id); put({ proposals: get("proposals").filter(p => p.id !== d.id) }); try { await deleteEmpty(`/api/assistant/proposals/${encodeURIComponent(d.id)}`); } catch { /* it expires anyway */ } };
  // Applied, not dismissed: the person's own agent reads which, and what was made (change_status).
  const onReview = async (d: Draft) => {
    const r = await review(d);
    if (!r) return;
    // The line goes where the change happened; another conversation's shows when it is opened (the server keeps it).
    if (!d.conversation_id || d.conversation_id === convNow.current) setLog(l => { // above an answer still being written, as the server saves it
      const line = appliedLine(d.title, d.app, d.kind, r.made?.id, r.at), at = l.findIndex(e => e.id === answering.current);
      return at < 0 ? [...l, line] : [...l.slice(0, at), line, ...l.slice(at)];
    });
    setAnnounce(`Applied: ${d.title}`);
    put({ proposals: get("proposals").filter(p => p.id !== d.id) });
    // Kept off the list here even if marking it fails, so a refresh never offers a done change again; one retry.
    done.current.add(d.id);
    const mark = () => postEmpty(`/api/assistant/proposals/${encodeURIComponent(d.id)}/applied`, r.made ?? {});
    const marked = mark().catch(mark).catch(() => { /* it expires anyway */ });
    // Carry on once, and only in the conversation that is open: never without `then`, after a failed apply or a dismiss.
    if (d.then && d.conversation_id && d.conversation_id === convNow.current && !carried.current.has(d.id)) { carried.current.add(d.id); await marked; setNext({ conv: d.conversation_id, words: carry(d, r), step: d.then }); }
  };
  useEffect(() => {
    if (!next) return;
    if (next.conv !== conv) setNext(null);
    else if (!busy && model) { setNext(null); void send(next.words, next.step); }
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
          <select aria-label="Conversation" value={conv ?? ""} onChange={e => { if (!e.target.value) fresh_(); else { leave(); setAnnounce(""); setConv(e.target.value); } }}>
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
            {log.map(e => <li key={e.id} className={s[e.k]} role={e.k === "error" ? "alert" : undefined}>{e.k === "assistant" ? (e.text ? <Md text={e.text} /> : <Waiting />)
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
