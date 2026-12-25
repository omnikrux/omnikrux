import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useMe } from "../../api/session";
import { canDo } from "../../api/useCan";
import { useConfirm } from "../../features/shell/ReviewSheet";
import { useInstalled } from "../../features/shell/installedApps";
import { settingsHash } from "../../route";
import { modelId, useConversations, useProviders, type Stored } from "../api";
import { Card } from "../Card";
import { branchFrom, chat, entry, newChat, openChat, remembered, send, set, submit as submitBox, useChat, type Entry } from "../chat";
import { useChanges } from "../useChanges";
import { ChatList, ChatMenu } from "./ChatList";
import { Composer, type Editing, type Opt } from "./Composer";
import { Thread } from "./Thread";
import { Ic, type IcName } from "./ic";
import s from "./ChatPage.module.css";

const idOf = () => { const m = /^#\/assistant\/([^/?#]+)/.exec(location.hash); try { return m ? decodeURIComponent(m[1]) : null; } catch { return null; } };
const addressOf = (id: string) => `#/assistant/${encodeURIComponent(id)}`;
// The ones that read an app only show while the chat uses the apps.
const STARTS: { q: string; n: IcName; apps?: boolean; kube?: boolean }[] = [
  { q: "What can you help me with?", n: "chat" },
  { q: "What needs my attention right now?", n: "pulse", apps: true },
  { q: "What is running in my clusters?", n: "cube", apps: true, kube: true },
  { q: "How do I set up OmniKrux?", n: "gear" },
  { q: "How do I connect a cluster?", n: "cube", kube: true },
];

export default function ChatPage() {
  const kube = useInstalled().has("kubernetes");
  const me = useMe().data, qc = useQueryClient(), providers = useProviders(), convs = useConversations();
  const can = canDo(me?.grants ?? [], "assistant", "operator"), admin = canDo(me?.grants ?? [], "omnikrux", "admin");
  const conv = useChat("conv"), log = useChat("log"), loading = useChat("loading"), busy = useChat("busy"), gone = useChat("gone"), priv = useChat("priv"), chosen = useChat("chosen"), last = useChat("last"), announce = useChat("announce"), usesApps = useChat("usesApps");
  const [ask, confirm] = useConfirm(), [note, setNote] = useState(""), [drawer, setDrawer] = useState(false), [pane, setPane] = useState(false), [editing, setEditing] = useState<Editing | null>(null), [kept, setKept] = useState<Stored[]>([]);
  const [renaming, setRenaming] = useState(false), [near, setNear] = useState(true), box = useRef<HTMLTextAreaElement>(null), thread = useRef<HTMLDivElement>(null), nearRef = useRef(true);

  const options: Opt[] = (providers.data?.providers ?? []).filter(p => p.enabled).flatMap(p => p.models.map(m => ({ p, m, v: modelId(p, m), name: m.id })));
  // Only a person who never chose gets the first model: a model that went away is never swapped for another provider's.
  const found = options.find(o => o.v === chosen), model = found ?? (chosen ? undefined : options[0]), missing = !!chosen && !found;
  const { mine, onReview, remove, sheet } = useChanges(model?.v, qc);
  const current = convs.data?.find(c => c.id === conv), folders = [...new Set((convs.data ?? []).map(c => c.folder).filter((f): f is string => !!f))];

  // The address and the chat agree: an address opens its chat, a bare one is a new chat, and a chat a turn just made gets its address.
  useEffect(() => {
    const here = idOf();
    if (here) openChat(here);
    else if (chat().conv) history.replaceState(null, "", addressOf(chat().conv!));
    else { const r = remembered(); if (r && !chat().busy) { openChat(r); history.replaceState(null, "", addressOf(r)); } }
    const on = () => { const id = idOf(); if (id) openChat(id); else if (chat().conv || chat().log.length) newChat(); setDrawer(false); };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => { if (conv && idOf() !== conv) history.replaceState(null, "", addressOf(conv)); }, [conv]);
  // Alt+A on the page puts the cursor in the box.
  useEffect(() => { const on = () => box.current?.focus(); window.addEventListener("omnikrux:assistant", on); return () => window.removeEventListener("omnikrux:assistant", on); }, []);
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.code === "KeyS") { e.preventDefault(); setDrawer(true); setTimeout(() => document.querySelector<HTMLInputElement>('aside[aria-label="Your chats"] input[type="search"]')?.focus(), 0); }
      if (e.code === "KeyN") { e.preventDefault(); fresh(); }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  });
  useEffect(() => { if (model) box.current?.focus({ preventScroll: true }); }, [!!model, conv]); // eslint-disable-line react-hooks/exhaustive-deps
  // A private chat lives in this tab only: leaving asks first.
  useEffect(() => {
    if (!priv || !log.length) return;
    const on = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener("beforeunload", on);
    return () => window.removeEventListener("beforeunload", on);
  }, [priv, log.length > 0]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setEditing(null); setKept([]); }, [conv]);
  // Follow the end only while the person is at the end.
  useEffect(() => { const t = thread.current; if (t && nearRef.current) t.scrollTop = t.scrollHeight; }, [log, mine.length]);
  useEffect(() => { if (!pane && !sheet) return; if (!sheet && mine.length === 0) setPane(false); }, [pane, sheet, mine.length]);

  const go = (id: string) => { setDrawer(false); setNote(""); if (location.hash === addressOf(id)) openChat(id); else location.hash = addressOf(id); };
  const fresh = () => { setDrawer(false); setNote(""); newChat(); if (location.hash !== "#/assistant") location.hash = "#/assistant"; box.current?.focus(); };
  const submit = async () => {
    if (!model || !chat().text.trim()) return;
    nearRef.current = true;
    const e = editing; setEditing(null); setKept([]);
    const k = kept;
    // Refused before the server's first word: the log stays whole and the box keeps editing the same message.
    if (await submitBox(model.v, qc, e ? { replaceFrom: e.mid, keepFiles: k.map(f => f.id) } : {}) && e) { setEditing(e); setKept(k); }
  };
  const edit = (e: Entry) => {
    if (e.mid === undefined) return;
    const i = log.indexOf(e);
    const draft = editing?.draft ?? { text: chat().text, files: chat().files };
    set({ text: e.text, files: [] });
    setEditing({ mid: e.mid, keep: e.files ?? [], applied: log.slice(i + 1).some(x => x.k === "applied"), draft }); setKept(e.files ?? []);
    box.current?.focus();
  };
  // Only ever the last question: one without an id yet (just stopped) is not swapped for an older one.
  const editLast = () => { const e = [...log].reverse().find(x => x.k === "user"); if (e && !priv && !busy) edit(e); };
  const tryAgain = (a: Entry) => {
    const u = [...log.slice(0, log.indexOf(a))].reverse().find(x => x.k === "user" && x.mid !== undefined);
    if (u && model) void send(u.text, { model: model.v, qc, replaceFrom: u.mid, retry: true, keepFiles: (u.files ?? []).map(f => f.id) });
  };
  const fork = async (a: Entry) => {
    try { const id = await branchFrom(a.mid!); if (id) { void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] }); go(id); } }
    catch (e) { set({ log: [...chat().log, entry("error", failure(e))] }); }
  };
  const again = (e: Entry) => { const a = e.again!; set({ log: chat().log.filter(x => x.id !== e.id && x.id !== a.line) }); if (model) void send(a.words, { step: a.step, model: model.v, qc }); };
  const onScroll = useCallback(() => { const t = thread.current; if (!t) return; nearRef.current = t.scrollHeight - t.scrollTop - t.clientHeight < 48; setNear(nearRef.current); }, []);
  const empty = log.length === 0 && !loading && !gone;
  const showPane = !!sheet || pane;

  return (
    <div className={s.page} data-drawer={drawer || undefined} data-pane={showPane || undefined}>
      <aside className={s.listcol} aria-label="Your chats" onKeyDown={e => { if (e.key === "Escape" && drawer) { setDrawer(false); } }}>
        <ChatList ask={ask} tell={setNote} onPick={go} onNew={fresh} />
      </aside>
      {drawer && <button type="button" className={s.scrim2} aria-label="Close the list of chats" onClick={() => setDrawer(false)} />}
      <section className={s.chat} aria-label="Chat" data-empty={empty || undefined}>
        <header className={s.head}>
          <button type="button" className={`${s.ico} ${s.listbtn}`} aria-label="Your chats" aria-expanded={drawer} onClick={() => setDrawer(!drawer)}><Ic n="list" size={20} /></button>
          {renaming && current ? <input autoFocus className={s.rename} aria-label="Chat name" defaultValue={current.title} maxLength={80} onBlur={async e => { setRenaming(false); const t = e.target.value.trim(); if (t && t !== current.title) { try { await (await import("../chat")).change(current.id, { title: t }); } catch { /* the old name stays */ } void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] }); } }} onKeyDown={e => { if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") { e.stopPropagation(); setRenaming(false); } }} />
            : <h1 className={s.title}>{current?.title ?? (priv ? "Private chat" : "New chat")}</h1>}
          <div className={s.r}>
            {!conv && log.length === 0 && !busy && <button type="button" className={s.quiet} aria-pressed={priv} onClick={() => set({ priv: !priv })}><Ic n="eye" size={16} />Private</button>}
            {current && <>
              <button type="button" className={s.ico} aria-label={current.favourite ? "Remove from favourites" : "Add to favourites"} aria-pressed={!!current.favourite} onClick={async () => { try { await (await import("../chat")).change(current.id, { favourite: !current.favourite }); void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] }); } catch { /* unchanged */ } }}><Ic n="star" fill={!!current.favourite} /></button>
              <ChatMenu c={current} folders={folders} ask={ask} tell={setNote} onRename={() => setRenaming(true)} label="More: rename, move, archive, save as text, delete" /></>}
            {priv && log.length > 0 && <SavePrivate />}
          </div>
        </header>
        {note && <div className={s.banner} role="alert"><span>{note}</span><button type="button" className={s.link} onClick={() => setNote("")}>Dismiss</button></div>}
        {mine.length > 0 && <div className={s.banner} role="status"><span>{mine.length === 1 ? "1 change waits for your review" : `${mine.length} changes wait for your review`}</span><button type="button" className={`${s.btn} ${s.go}`} onClick={() => mine.length === 1 ? void onReview(mine[0]) : setPane(true)}>Review</button></div>}
        <div className={s.threadwrap}>
          <div className={s.thread} ref={thread} tabIndex={0} aria-label="Messages" onScroll={onScroll}>
            <div className={s.col}>
              {loading && <p className={s.hint} role="status">Opening the chat…</p>}
              {gone && <p className={s.hint} role="status">This chat no longer exists. <button type="button" className={s.link} onClick={fresh}>New chat</button></p>}
              {empty && <div className={s.hello}>
                <p className={s.hey}>{priv ? "This chat is private. It is gone when you close it." : "What do you need?"}</p>
                {model && <div className={s.sug} role="group" aria-label="Suggestions">{STARTS.filter(x => (usesApps || !x.apps) && (kube || !x.kube)).slice(0, 3).map(x => <button key={x.q} type="button" onClick={() => void send(x.q, { model: model.v, qc })}><Ic n={x.n} size={18} />{x.q}</button>)}</div>}
              </div>}
              <Thread model={model?.v} onEdit={edit} onTry={tryAgain} onFork={a => void fork(a)} onAgain={again} onUndo={e => model && void send(`Prepare the reverse of the applied change: ${e.text}.`, { model: model.v, undo: e.undo, qc })} />
              <p className={s.sr} role="status">{announce}</p>
              {mine.map(d => <Card key={d.id} draft={d} canApply={can} onReview={onReview} onDismiss={d2 => void remove(d2)} />)}
            </div>
          </div>
          {!near && <button type="button" className={s.toend} onClick={() => { nearRef.current = true; thread.current?.scrollTo({ top: thread.current.scrollHeight }); setNear(true); }}><Ic n="end" size={15} />Go to the end</button>}
        </div>
        {providers.isError && <p role="alert" className={s.err}>The models could not be read. {failure(providers.error)}</p>}
        {!providers.isPending && options.length === 0 && !providers.isError && <p className={`${s.hint} ${s.under}`}>{admin ? <>No model is connected yet. <a href={settingsHash("assistant")}>Connect a model</a></> : "No model is connected yet. Ask an admin."}</p>}
        <Composer options={options} model={model} missing={missing} can={can} hasPage={!!last} editing={editing} boxRef={box} qc={qc} kept={kept}
          onSubmit={() => void submit()} onEditLast={editLast} onCancelEdit={() => { setEditing(null); setKept([]); set({ text: editing?.draft?.text ?? "", files: editing?.draft?.files ?? [] }); }} onDropKept={id => setKept(k => k.filter(f => f.id !== id))} />
      </section>
      {showPane && <aside className={s.side} aria-label="Change to review">
        <header className={s.head}><b>{sheet ? "Review the change" : "Changes waiting"}</b>{!sheet && <div className={s.r}><button type="button" className={s.ico} aria-label="Close" onClick={() => setPane(false)}><Ic n="x" size={18} /></button></div>}</header>
        <div className={s.sidebody}>{sheet || <ol className={s.seq}>{mine.map(d => <li key={d.id}><Card draft={d} canApply={can} onReview={onReview} onDismiss={d2 => void remove(d2)} /></li>)}</ol>}</div>
      </aside>}
      {confirm}
    </div>
  );
}

/** A private chat has no menu: only Save as text. */
function SavePrivate() {
  return <button type="button" className={s.quiet} onClick={async () => (await import("./save")).saveText("Private chat", chat().log)}><Ic n="text" size={16} />Save as text</button>;
}
