import type { MailAccount } from "./api";
import type { View } from "./FolderPane";

// The address of a view: #/email/<view>, #/email/inbox/<account>, #/email/folder/<folder>[/<account>],
// each with ?open=<conversation key> while a mail is open in the reader.
const decode = (s?: string) => { try { return s === undefined ? undefined : decodeURIComponent(s); } catch { return undefined; } };

export function viewHash(v: View, accounts: MailAccount[], open?: string | null): string {
  return viewPath(v, accounts) + (open ? `?open=${encodeURIComponent(open)}` : "");
}

function viewPath(v: View, accounts: MailAccount[]): string {
  const e = encodeURIComponent;
  if (v.kind === "folder") return `#/email/folder/${e(v.folder ?? "")}${accounts.length > 1 && v.account ? `/${e(v.account)}` : ""}`;
  if (v.kind === "inbox") return v.account ? `#/email/inbox/${e(v.account)}` : "#/email/inbox";
  return `#/email/${v.kind}`;
}

/** The view an address names. Without `accounts` a folder stays unresolved (no account yet); with them an
 * unknown folder falls back to All inboxes and `missing` says so. A folder matches by its id or its name. */
export function hashView(hash: string, accounts?: MailAccount[]): { view: View; missing: boolean; open: string | null } {
  const [path, query] = hash.split("?");
  return { ...pathView(path, accounts), open: new URLSearchParams(query).get("open") };
}

function pathView(hash: string, accounts?: MailAccount[]): { view: View; missing: boolean } {
  const [, , kind, a, b] = hash.split("/");
  if (kind === "scheduled" || kind === "snoozed" || kind === "drafts" || kind === "flagged") return { view: { kind }, missing: false };
  if (kind === "folder" && a) {
    const id = decode(a), account = decode(b);
    if (id === undefined) return { view: { kind: "inbox" }, missing: true };
    if (!accounts) return { view: { kind: "folder", folder: id }, missing: false };
    const mine = accounts.filter((x) => !account || x.id === account);
    // an exact id in any account wins over a name in an earlier one
    for (const by of [(f: MailAccount["folders"][number]) => f.folder_id === id, (f: MailAccount["folders"][number]) => f.name.toLowerCase() === id.toLowerCase()]) {
      for (const x of mine) {
        const f = x.folders.find(by);
        if (f) return { view: { kind: "folder", account: x.id, folder: f.folder_id }, missing: false };
      }
    }
    return { view: { kind: "inbox" }, missing: true };
  }
  const account = kind === "inbox" ? decode(a) : undefined;
  return { view: account && (!accounts || accounts.some((x) => x.id === account)) ? { kind: "inbox", account } : { kind: "inbox" }, missing: false };
}
