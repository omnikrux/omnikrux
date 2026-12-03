import type { MailAccount } from "./api";
import { isExpired } from "./AccountAlerts";
import { updatedText } from "./AccountAlerts";
import { useNow } from "../hooks/useNow";
import s from "./EmailApp.module.css";

export interface View { kind: "inbox" | "flagged" | "snoozed" | "scheduled" | "drafts" | "folder"; account?: string; folder?: string }
/** One colour per account, in the order the accounts are listed (the same five as the calendar colours). */
export const accountColour = (accounts: MailAccount[], id: string) => `okx-c${(Math.max(0, accounts.findIndex((a) => a.id === id)) % 5) + 1}`;
export const sameView = (a: View, b: View) => a.kind === b.kind && a.account === b.account && a.folder === b.folder;

export function FolderPane({ accounts, view, templates, onView, onCompose, onTemplates, onSettings }: {
  accounts: MailAccount[]; view: View; templates: number;
  onView(v: View): void; onCompose(): void; onTemplates(): void; onSettings(): void;
}) {
  const now = useNow(1000);  // "Updated N s ago" ticks here only, so the list and the reader do not re-render each second
  const unread = accounts.reduce((n, a) => n + (a.folders.find((f) => f.role === "inbox")?.unread ?? 0), 0);
  const item = (label: string, v: View, count?: number) => (
    <button type="button" className={s.nav} aria-current={sameView(view, v) ? "page" : undefined} onClick={() => onView(v)}>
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
          <button type="button" className={`${s.nav} ${accountColour(accounts, a.id)}`} aria-current={sameView(view, { kind: "inbox", account: a.id }) ? "page" : undefined} onClick={() => onView({ kind: "inbox", account: a.id })}>
            <span className={s.acct}><i className={s.dot} aria-hidden="true" /><span>{a.address}</span></span>{isExpired(a) && <span className={s.badge} data-tone="warning">Expired</span>}{!isExpired(a) && a.missing.includes("mail.send") && <span className={s.badge} data-tone="neutral">Read only</span>}
          </button>
          <span className={s.dim}>{updatedText(a, now) ?? ""}</span>
          {!isExpired(a) && a.folders.filter((f) => f.role !== "label" && f.role !== "inbox" && f.role !== "snoozed" && f.role !== "drafts").map((f) => (
            <button key={f.folder_id} type="button" className={`${s.nav} ${s.sub}`} aria-current={sameView(view, { kind: "folder", account: a.id, folder: f.folder_id }) ? "page" : undefined}
              onClick={() => onView({ kind: "folder", account: a.id, folder: f.folder_id })}>
              <span>{f.name}</span>{f.unread ? <span className={s.count}>{f.unread}</span> : null}
            </button>
          ))}
        </div>
      ))}
      {labels.length > 0 && <h2 className={s.section}>Gmail labels</h2>}
      {labels.map(({ a, f }) => (
        <button key={`${a.id}${f.folder_id}`} type="button" className={s.nav} aria-current={sameView(view, { kind: "folder", account: a.id, folder: f.folder_id }) ? "page" : undefined}
          onClick={() => onView({ kind: "folder", account: a.id, folder: f.folder_id })}><span>{f.name}</span></button>
      ))}
      <h2 className={s.section}>Reply templates</h2>
      <button type="button" className={s.nav} onClick={onTemplates}><span>{templates} {templates === 1 ? "template" : "templates"}</span></button>
      <button type="button" className={s.link} onClick={onSettings}>Manage accounts in Settings</button>
    </nav>
  );
}
