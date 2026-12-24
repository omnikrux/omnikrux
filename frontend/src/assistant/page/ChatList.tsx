import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson } from "../../api/http";
import { useConversations, type Conversation, type Opened } from "../api";
import { change, drop, fromServer, useChat, chat as store } from "../chat";
import { saveText } from "./save";
import { Ic } from "./ic";
import { ContextMenu, menuAnchor, type MenuAnchor, type MenuItem } from "../../features/chrome/ContextMenu";
import s from "./ChatPage.module.css";

type Ask = (q: { title: string; text?: string; confirmLabel: string; danger?: boolean }) => Promise<boolean>;
const day = 86_400_000;
const bucket = (iso: string, now: number) => { const d = new Date(now); d.setHours(0, 0, 0, 0); const age = d.getTime() - new Date(iso).getTime(); return age <= 0 ? "Today" : age <= day ? "Yesterday" : age <= 6 * day ? "Last 7 days" : "Older"; };
export interface Section { title: string; icon?: "star" | "folder"; chats: Conversation[]; closed?: boolean }
/** Favourites, then folders, then by day, then the closed Archived group. */
export function sections(list: Conversation[], now = Date.now()): Section[] {
  const out: Section[] = [], live = list.filter(c => !c.archived);
  const fav = live.filter(c => c.favourite);
  if (fav.length) out.push({ title: "Favourites", icon: "star", chats: fav });
  const rest = live.filter(c => !c.favourite), folders = [...new Set(rest.map(c => c.folder).filter((f): f is string => !!f))].sort((a, b) => a.localeCompare(b));
  for (const f of folders) out.push({ title: f, icon: "folder", chats: rest.filter(c => c.folder === f) });
  for (const t of ["Today", "Yesterday", "Last 7 days", "Older"]) { const l = rest.filter(c => !c.folder && bucket(c.updated_at, now) === t); if (l.length) out.push({ title: t, chats: l }); }
  const arch = list.filter(c => c.archived);
  if (arch.length) out.push({ title: "Archived", chats: arch, closed: true });
  return out;
}

/** The chat's menu: the same in the list and in the header. Opens through the house ContextMenu, so nothing clips it. */
export function ChatMenu({ c, folders, ask, tell, onRename, onDeleted, label }: { c: Conversation; folders: string[]; ask: Ask; tell(text: string): void; onRename(): void; onDeleted?(): void; label?: string }) {
  const qc = useQueryClient(), [menu, setMenu] = useState<MenuAnchor | null>(null), [pick, setPick] = useState<MenuAnchor | null>(null), [naming, setNaming] = useState(false);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["assistant", "conversations"] });
  const said = (e: unknown) => tell(`The chat could not be changed. ${failure(e)}`);
  const patch = async (p: Record<string, unknown>) => { try { await change(c.id, p); refresh(); } catch (e) { said(e); } };
  const save = async () => {
    try { const log = c.id === store().conv ? store().log : (await getJson<Opened>(`/api/assistant/conversations/${encodeURIComponent(c.id)}`)).messages.flatMap(fromServer); saveText(c.title, log); } catch (e) { said(e); }
  };
  const del = async () => {
    if (!await ask({ title: `Delete "${c.title}"?`, text: "The chat is removed for good. Prepared changes stay.", confirmLabel: "Delete", danger: true })) return;
    try { await drop(c.id); refresh(); onDeleted?.(); if (location.hash === `#/assistant/${c.id}`) location.hash = "#/assistant"; } catch (e) { said(e); }
  };
  const trigger = useRef<HTMLButtonElement>(null);
  const folderMenu: MenuItem[] = [
    ...folders.map(f => ({ id: `f-${f}`, label: f, icon: <Ic n="folder" size={16} />, checked: c.folder === f, radio: true, onSelect: () => void patch({ folder: f }) })),
    { id: "new", label: "New folder", icon: <Ic n="plus" size={16} />, divider: folders.length > 0, onSelect: () => setNaming(true) },
    ...(c.folder ? [{ id: "none", label: "No folder", onSelect: () => void patch({ folder: null }) }] : []),
  ];
  const items: MenuItem[] = [
    { id: "rename", label: "Rename", icon: <Ic n="pen" size={16} />, onSelect: onRename },
    { id: "fav", label: c.favourite ? "Remove from favourites" : "Add to favourites", icon: <Ic n="star" size={16} />, onSelect: () => void patch({ favourite: !c.favourite }) },
    { id: "move", label: "Move to a folder", icon: <Ic n="folder" size={16} />, restoreFocus: false, onSelect: () => setPick(menuAnchor(trigger.current!, undefined, { end: true })) },
    { id: "arch", label: c.archived ? "Move out of archive" : "Archive", icon: <Ic n="list" size={16} />, onSelect: () => void patch({ archived: !c.archived }) },
    { id: "save", label: "Save as a file", icon: <Ic n="out" size={16} />, onSelect: () => void save() },
    { id: "del", label: "Delete", icon: <Ic n="bin" size={16} />, danger: true, divider: true, restoreFocus: false, onSelect: () => void del() },
  ];
  return (
    <>
      <button type="button" ref={trigger} className={s.ico} aria-label={label ?? `More for ${c.title}`} aria-haspopup="menu" aria-expanded={!!menu} onClick={e => setMenu(menu ? null : menuAnchor(e.currentTarget, undefined, { end: true }))}><Ic n="more" size={20} /></button>
      {menu && <ContextMenu roomy anchor={menu} label={c.title} items={items} onClose={() => setMenu(null)} />}
      {pick && <ContextMenu roomy anchor={pick} label="Folders" items={folderMenu} onClose={() => setPick(null)} />}
      {naming && <NameFolder onClose={() => { setNaming(false); trigger.current?.focus(); }} onName={n => { setNaming(false); trigger.current?.focus(); void patch({ folder: n }); }} />}
    </>
  );
}

/** A folder needs a name: a small dialog, the same look as the saved instructions. */
function NameFolder({ onName, onClose }: { onName(n: string): void; onClose(): void }) {
  const [name, setName] = useState("");
  return (
    <div className={s.scrim} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <form className={s.dialog} role="dialog" aria-modal="true" aria-labelledby="as-folder" onSubmit={e => { e.preventDefault(); if (name.trim()) onName(name.trim()); }}>
        <h2 id="as-folder">New folder</h2>
        <input autoFocus aria-label="Folder name" maxLength={40} value={name} onChange={e => setName(e.target.value)} />
        <div className={s.foot}><button type="button" className={s.btn} onClick={onClose}>Cancel</button><button type="submit" className={`${s.btn} ${s.go}`} disabled={!name.trim()}>Create</button></div>
      </form>
    </div>
  );
}

export function ChatList({ ask, tell, onPick, onNew }: { ask: Ask; tell(text: string): void; onPick(id: string): void; onNew(): void }) {
  const [q, setQ] = useState(""), [dq, setDq] = useState(""), [renaming, setRenaming] = useState<string | null>(null), [flipped, setFlipped] = useState<string[]>([]), qc = useQueryClient();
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
    <ChatMenu c={c} folders={folders} ask={ask} tell={tell} onRename={() => setRenaming(c.id)} />
  </li>;
  return (
    <div className={s.list}>
      <button type="button" className={s.new} onClick={onNew}><Ic n="plus" size={17} />New chat</button>
      <label className={s.find}><Ic n="search" size={16} /><input type="search" aria-label="Search chats" placeholder="Search chats" value={q} onChange={e => setQ(e.target.value)} /><kbd aria-hidden="true">Alt S</kbd></label>
      <div className={s.scroll}>
        {list.isPending && <p className={s.hint} role="status">Opening your chats…</p>}
        {list.isError && <p className={s.err} role="alert">Your chats could not be read. {failure(list.error)} <button type="button" className={s.link} onClick={() => void list.refetch()}>Try again</button></p>}
        {list.isSuccess && secs.length === 0 && <p className={s.hint}>{dq ? `No chat has "${dq}" in it.` : "You have no chats yet. Ask something to start one."}</p>}
        {secs.map(sec => {
          // Open at the start (Archived shut); a press flips it. A search opens every group so a hit is never hidden.
          const id = (sec.icon === "folder" ? "f:" : "") + sec.title, open = !!dq || (flipped.includes(id) === !!sec.closed);
          return <details key={id} className={s.group} open={open}>
            <summary onClick={e => { e.preventDefault(); if (!dq) setFlipped(f => f.includes(id) ? f.filter(t => t !== id) : [...f, id]); }}>
              <i className={s.caret} aria-hidden="true" />{sec.icon && <Ic n={sec.icon} size={15} />}<h3>{sec.title}</h3><span className={s.count}>{sec.chats.length}</span>
            </summary>
            <ul>{sec.chats.map(row)}</ul>
          </details>;
        })}
      </div>
      {days.data && <p className={s.keep}>{days.data.retention_days === 0 ? "Chats are not kept. This one is gone when you start another." : `Chats are deleted ${days.data.retention_days} days after the last message.`}</p>}
    </div>
  );
}
