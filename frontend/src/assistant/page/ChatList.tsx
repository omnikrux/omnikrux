import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson } from "../../api/http";
import { useConversations, type Conversation, type Opened } from "../api";
import { change, drop, fromServer, useChat, chat as store } from "../chat";
import { saveText } from "./save";
import { Ic } from "./ic";
import { arrows, usePop } from "./pop";
import s from "./ChatPage.module.css";

type Ask = (q: { title: string; text?: string; confirmLabel: string; danger?: boolean }) => Promise<boolean>;
const day = 86_400_000;
const bucket = (iso: string, now: number) => { const d = new Date(now); d.setHours(0, 0, 0, 0); const age = d.getTime() - new Date(iso).getTime(); return age <= 0 ? "Today" : age <= day ? "Yesterday" : age <= 6 * day ? "Last 7 days" : "Older"; };
export interface Section { title: string; icon?: "star"; chats: Conversation[]; closed?: boolean }
/** Favourites, then folders, then by day, then the closed Archived group. */
export function sections(list: Conversation[], now = Date.now()): Section[] {
  const out: Section[] = [], live = list.filter(c => !c.archived);
  const fav = live.filter(c => c.favourite);
  if (fav.length) out.push({ title: "Favourites", icon: "star", chats: fav });
  const rest = live.filter(c => !c.favourite), folders = [...new Set(rest.map(c => c.folder).filter((f): f is string => !!f))].sort((a, b) => a.localeCompare(b));
  for (const f of folders) out.push({ title: f, chats: rest.filter(c => c.folder === f) });
  for (const t of ["Today", "Yesterday", "Last 7 days", "Older"]) { const l = rest.filter(c => !c.folder && bucket(c.updated_at, now) === t); if (l.length) out.push({ title: t, chats: l }); }
  const arch = list.filter(c => c.archived);
  if (arch.length) out.push({ title: "Archived", chats: arch, closed: true });
  return out;
}

/** The chat's menu: the same in the list and in the header. */
export function ChatMenu({ c, folders, ask, onRename, label }: { c: Conversation; folders: string[]; ask: Ask; onRename(): void; label?: string }) {
  const qc = useQueryClient(), { open, set, ref } = usePop(), [sub, setSub] = useState(false), [name, setName] = useState<string | null>(null), [bad, setBad] = useState("");
  const done = () => { set(false); setSub(false); setName(null); void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] }); };
  const patch = async (p: Record<string, unknown>) => { try { await change(c.id, p); done(); } catch (e) { setBad(failure(e)); } };
  const save = async () => {
    try { const log = c.id === store().conv ? store().log : (await getJson<Opened>(`/api/assistant/conversations/${encodeURIComponent(c.id)}`)).messages.flatMap(fromServer); saveText(c.title, log); set(false); } catch (e) { setBad(failure(e)); }
  };
  const del = async () => {
    set(false);
    if (!await ask({ title: `Delete "${c.title}"?`, text: "The chat is removed for good. Prepared changes stay.", confirmLabel: "Delete", danger: true })) return;
    try { await drop(c.id); void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] }); if (location.hash === `#/assistant/${c.id}`) location.hash = "#/assistant"; } catch (e) { setBad(failure(e)); set(true); }
  };
  return (
    <div className={s.menuWrap} ref={ref}>
      <button type="button" className={s.ico} aria-label={label ?? `More for ${c.title}`} aria-haspopup="menu" aria-expanded={open} onClick={() => { set(!open); setSub(false); setBad(""); }}><Ic n="more" size={20} /></button>
      {open && <div className={s.pop} role="menu" aria-label={c.title} onKeyDown={arrows}>
        <button type="button" role="menuitem" onClick={() => { set(false); onRename(); }}>Rename</button>
        <button type="button" role="menuitem" onClick={() => void patch({ favourite: !c.favourite })}>{c.favourite ? "Remove from favourites" : "Add to favourites"}</button>
        <button type="button" role="menuitem" aria-expanded={sub} onClick={() => setSub(!sub)}>Move to folder</button>
        {sub && <div className={s.sub} role="group" aria-label="Folders">
          {folders.map(f => <button key={f} type="button" role="menuitem" onClick={() => void patch({ folder: f })}>{f}{c.folder === f && <Ic n="check" size={14} />}</button>)}
          {name === null ? <button type="button" role="menuitem" onClick={() => setName("")}>New folder</button>
            : <input autoFocus aria-label="Folder name" maxLength={40} value={name} onChange={e => setName(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && name.trim()) { e.preventDefault(); void patch({ folder: name.trim() }); } }} />}
          {c.folder && <button type="button" role="menuitem" onClick={() => void patch({ folder: null })}>No folder</button>}
        </div>}
        <button type="button" role="menuitem" onClick={() => void patch({ archived: !c.archived })}>{c.archived ? "Move out of archive" : "Archive"}</button>
        <button type="button" role="menuitem" onClick={() => void save()}>Save as text</button>
        <button type="button" role="menuitem" className={s.danger} onClick={() => void del()}>Delete</button>
        {bad && <p role="alert" className={s.err}>{bad}</p>}
      </div>}
    </div>
  );
}

export function ChatList({ ask, onPick, onNew }: { ask: Ask; onPick(id: string): void; onNew(): void }) {
  const [q, setQ] = useState(""), [dq, setDq] = useState(""), [renaming, setRenaming] = useState<string | null>(null), qc = useQueryClient();
  useEffect(() => { const t = setTimeout(() => setDq(q.trim()), 250); return () => clearTimeout(t); }, [q]);
  const list = useConversations(dq), conv = useChat("conv"), now = Date.now();
  const days = useQuery({ queryKey: ["assistant", "retention"], queryFn: ({ signal }) => getJson<{ retention_days: number }>("/api/assistant/settings", signal), retry: false, staleTime: 300_000 });
  const secs = useMemo(() => sections(list.data ?? [], now), [list.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const folders = useMemo(() => [...new Set((list.data ?? []).map(c => c.folder).filter((f): f is string => !!f))].sort(), [list.data]);
  const rename = async (c: Conversation, title: string) => {
    setRenaming(null);
    if (!title.trim() || title === c.title) return;
    try { await change(c.id, { title: title.trim() }); } catch { /* the list shows the old name */ }
    void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] });
  };
  const row = (c: Conversation) => <li key={c.id} className={s.row} data-on={c.id === conv || undefined}>
    {renaming === c.id
      ? <input autoFocus className={s.rename} aria-label="Chat name" defaultValue={c.title} maxLength={80} onBlur={e => void rename(c, e.target.value)} onKeyDown={e => { if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") { e.stopPropagation(); setRenaming(null); } }} />
      : <button type="button" className={s.pick} aria-current={c.id === conv ? "true" : undefined} onClick={() => onPick(c.id)}><span>{c.title}</span></button>}
    <ChatMenu c={c} folders={folders} ask={ask} onRename={() => setRenaming(c.id)} />
  </li>;
  return (
    <div className={s.list}>
      <button type="button" className={s.new} onClick={onNew}><Ic n="plus" size={16} />New chat</button>
      <label className={s.find}><Ic n="search" size={15} /><input type="search" aria-label="Search chats" placeholder="Search chats" value={q} onChange={e => setQ(e.target.value)} /></label>
      <div className={s.scroll}>
        {list.isPending && <p className={s.hint} role="status">Opening your chats…</p>}
        {list.isError && <p className={s.err} role="alert">Your chats could not be read. {failure(list.error)} <button type="button" className={s.link} onClick={() => void list.refetch()}>Try again</button></p>}
        {list.isSuccess && secs.length === 0 && <p className={s.hint}>{dq ? "No chat matches your search." : "You have no chats yet. Ask something to start one."}</p>}
        {secs.map(sec => sec.closed
          ? <details key={sec.title} className={s.group}><summary>{sec.title}</summary><ul>{sec.chats.map(row)}</ul></details>
          : <section key={sec.title} className={s.group} aria-label={sec.title}><h3>{sec.icon && <Ic n={sec.icon} size={14} />}{sec.title}</h3><ul>{sec.chats.map(row)}</ul></section>)}
      </div>
      {days.data && <p className={s.keep}>{days.data.retention_days === 0 ? "Chats are not kept. This one is gone when you start another." : `Chats are deleted ${days.data.retention_days} days after the last message.`}</p>}
    </div>
  );
}
