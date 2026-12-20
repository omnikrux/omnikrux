import { useEffect, useState } from "react";
import type { Conversation, MailAccount, MailFolder } from "./api";
import { FolderDialog, type FolderJob } from "./FolderDialogs";
import { isExpired } from "./AccountAlerts";
import { updatedText } from "./AccountAlerts";
import { useNow } from "../hooks/useNow";
import s from "./EmailApp.module.css";

export interface View { kind: "inbox" | "flagged" | "snoozed" | "scheduled" | "drafts" | "folder"; account?: string; folder?: string }
/** One colour per account, in the order the accounts are listed (the same five as the calendar colours). */
export const accountColour = (accounts: MailAccount[], id: string) => `okx-c${(Math.max(0, accounts.findIndex((a) => a.id === id)) % 5) + 1}`;
export const sameView = (a: View, b: View) => a.kind === b.kind && a.account === b.account && a.folder === b.folder;

const isUserFolder = (f: MailFolder) => f.role === "other" || f.role === "label";
const SYSTEM_ORDER = ["archive", "sent", "junk", "trash"];
const systemFolders = (a: MailAccount) => a.folders.filter((f) => f.role !== "label" && f.role !== "inbox" && f.role !== "snoozed" && f.role !== "drafts" && f.role !== "other")
  .sort((x, y) => (SYSTEM_ORDER.indexOf(x.role) + 1 || 99) - (SYSTEM_ORDER.indexOf(y.role) + 1 || 99));
const userFolders = (a: MailAccount) => a.folders.filter((f) => f.role === "other").sort((x, y) => x.name.localeCompare(y.name, undefined, { sensitivity: "base" }));

export function FolderPane({ accounts, view, templates, dragging, onDrop, onFolderChanged, onView, onCompose, onTemplates, onSettings }: {
  accounts: MailAccount[]; view: View; templates?: number;  // templates: undefined while they could not be loaded
  dragging?: Conversation | null; onDrop?(c: Conversation, folder: MailFolder): void;
  onFolderChanged?(account: string, oldId: string | null, newId: string | null, message?: string): void;
  onView(v: View): void; onCompose(): void; onTemplates(): void; onSettings(): void;
}) {
  const now = useNow(1000);  // "Updated N s ago" ticks here only, so the list and the reader do not re-render each second
  const unread = accounts.reduce((n, a) => n + (a.folders.find((f) => f.role === "inbox")?.unread ?? 0), 0);
  const [job, setJob] = useState<FolderJob | null>(null);
  const [menu, setMenu] = useState<string | null>(null);  // "account|folder" of the open folder menu
  const [over, setOver] = useState<string | null>(null);  // the folder a drag is over
  useEffect(() => {
    if (!menu) return;
    const close = (e: Event) => { if (!(e.target as Element).closest?.("[data-folder-menu]")) setMenu(null); };
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setMenu(null);
      // focus goes back to the row the menu belonged to
      (document.activeElement as Element | null)?.closest?.("[data-folder-menu]")?.querySelector<HTMLElement>("button")?.focus();
    };
    document.addEventListener("mousedown", close); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [menu]);
  // a drop is only taken on a folder of the account the mail is in; elsewhere the pointer shows "not allowed"
  const target = (a: MailAccount, f: MailFolder | undefined) => {
    const key = f ? `${a.id}|${f.folder_id}` : "";
    const ok = !!(dragging && f && dragging.account_id === a.id && onDrop);
    return !f ? {} : {
      "data-drop": over === key ? "ok" : undefined,
      "data-eligible": dragging && ok ? "" : undefined,
      "data-refused": dragging && !ok ? "" : undefined,
      onDragOver: (e: React.DragEvent) => { if (ok) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; setOver(key); } },
      onDragLeave: () => setOver((o) => (o === key ? null : o)),
      onDrop: (e: React.DragEvent) => { e.preventDefault(); setOver(null); if (ok) onDrop!(dragging!, f); },
    };
  };
  const folderRow = (a: MailAccount, f: MailFolder, cls: string) => {
    const key = `${a.id}|${f.folder_id}`;
    const v: View = { kind: "folder", account: a.id, folder: f.folder_id };
    return (
      <div key={key} className={s.folderRow} data-folder-menu onContextMenu={isUserFolder(f) ? (e) => { e.preventDefault(); setMenu(key); } : undefined}>
        <button type="button" className={`${s.nav} ${cls}`} aria-current={sameView(view, v) ? "page" : undefined} onClick={() => onView(v)} {...target(a, f)}>
          <span>{f.name}</span>{f.unread ? <span className={s.count}>{f.unread}</span> : null}
        </button>
        {isUserFolder(f) && <button type="button" className={s.more} data-opts={key} aria-label={`Folder options for ${f.name}`} aria-haspopup="menu" aria-expanded={menu === key} onClick={() => setMenu(menu === key ? null : key)}>⋯</button>}
        {menu === key && (
          <div className={s.menu} role="menu" aria-label={`${f.name} options`} onBlur={(e) => { if (!e.currentTarget.closest("[data-folder-menu]")?.contains(e.relatedTarget as Node | null)) setMenu(null); }} onKeyDown={(e) => {
            if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
            e.preventDefault();
            const all = [...e.currentTarget.querySelectorAll<HTMLElement>("button")];
            all[(all.indexOf(document.activeElement as HTMLElement) + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length]?.focus();
          }}>
            <button type="button" role="menuitem" autoFocus onClick={() => { setMenu(null); setJob({ kind: "rename", account: a.id, folder: f }); }}>Rename</button>
            <button type="button" role="menuitem" className={s.danger} onClick={() => { setMenu(null); setJob({ kind: "delete", account: a.id, folder: f }); }}>Delete</button>
          </div>
        )}
      </div>
    );
  };
  const item = (label: string, v: View, count?: number) => (
    <button type="button" className={s.nav} aria-current={sameView(view, v) ? "page" : undefined} data-refused={dragging ? "" : undefined} onClick={() => onView(v)}>
      <span>{label}</span>{count ? <span className={s.count}>{count}</span> : null}
    </button>
  );
  const labels = accounts.filter((a) => a.provider === "google").flatMap((a) => a.folders.filter((f) => f.role === "label").map((f) => ({ a, f })));
  return (
    <nav className={s.folders} aria-label="Folders">
            <button type="button" className={s.primary} onClick={onCompose} disabled={accounts.length === 0} title={accounts.length === 0 ? "Connect an account first" : undefined}>Write</button>
      {item("All inboxes", { kind: "inbox" }, unread)}
      {item("Flagged", { kind: "flagged" })}
      {item("Snoozed", { kind: "snoozed" })}
      {item("Scheduled", { kind: "scheduled" })}
      {item("Drafts", { kind: "drafts" })}
      {accounts.length > 0 && <h2 className={s.section}>Accounts</h2>}
      {accounts.map((a) => (
        <div key={a.id} className={s.account}>
          <button type="button" className={`${s.nav} ${accountColour(accounts, a.id)}`} aria-current={sameView(view, { kind: "inbox", account: a.id }) ? "page" : undefined} onClick={() => onView({ kind: "inbox", account: a.id })} {...target(a, a.folders.find((f) => f.role === "inbox"))}>
            <span className={s.acct}><i className={s.dot} aria-hidden="true" /><span>{a.address}</span></span>{isExpired(a) && <span className={s.badge} data-tone="warning">Expired</span>}{!isExpired(a) && a.missing.includes("mail.send") && <span className={s.badge} data-tone="neutral">Read only</span>}
          </button>
          <span className={s.dim}>{updatedText(a, now) ?? ""}</span>
          {!isExpired(a) && systemFolders(a).map((f) => folderRow(a, f, s.sub))}
          {!isExpired(a) && (
            <div className={s.foldersHead}>
              <h3 className={s.section}>Folders</h3>
              <button type="button" className={s.plus} aria-label="New folder" title="New folder" onClick={() => setJob({ kind: "new", account: a.id })}>+</button>
            </div>
          )}
          {!isExpired(a) && userFolders(a).map((f) => folderRow(a, f, s.sub))}
        </div>
      ))}
      {labels.length > 0 && <h2 className={s.section}>Gmail labels</h2>}
      {labels.map(({ a, f }) => folderRow(a, f, ""))}
      <h2 className={s.section}>Reply templates</h2>
      <button type="button" className={s.nav} onClick={onTemplates}><span>{templates === undefined ? "Templates" : `${templates} ${templates === 1 ? "template" : "templates"}`}</span></button>
      {accounts.length > 0 && <button type="button" className={s.link} onClick={onSettings}>Manage accounts in Settings</button>}
      {job && <FolderDialog job={job} onClose={() => {
        const opts = job.kind === "new" ? null : `${job.account}|${job.folder.folder_id}`;
        setJob(null);
        // focus goes back to the options button of the folder the dialog was about
        window.setTimeout(() => [...document.querySelectorAll<HTMLElement>("[data-opts]")].find((b) => b.dataset.opts === opts)?.focus(), 0);
      }} done={(o, n, m) => onFolderChanged?.(job.account, o, n, m)} />}
    </nav>
  );
}
