import { useState } from "react";
import type { Conversation, MailAccount } from "./api";
import { accountColour } from "./FolderPane";
import { clock, dayText, whenText } from "./when";
import s from "./EmailApp.module.css";

export const keyOf = (c: Conversation) => `${c.account_id}|${c.thread_id}`;

function dayLabel(d: Date, now: Date, ahead = false): string {
  const same = (a: Date, b: Date) => a.toDateString() === b.toDateString();
  if (same(d, now)) return "Today";
  const y = new Date(now); y.setDate(y.getDate() + (ahead ? 1 : -1));
  return same(d, y) ? (ahead ? "Tomorrow" : "Yesterday") : dayText(d);
}

const initials = (name: string) => name.split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");

export function ConversationList({ rows, accounts, selected, now, onSelect, onMore, moreLoading, moreError, toColumn, onDrag, snoozed, mixed = accounts.length > 1 }: {
  snoozed?: boolean;  // the Snoozed list: rows are grouped by the day they come back, not by the day the mail was sent
  mixed?: boolean;  // mails of more than one account share this list: only then does a row carry its account colour
  onDrag?(c: Conversation | null): void;  // set: a row can be dragged onto a folder
  accounts: MailAccount[]; toColumn?: boolean; rows: Conversation[]; selected: string | null; now: Date; onSelect(c: Conversation): void; onMore?: () => void;
  moreLoading?: boolean; moreError?: string | null;
}) {
  // one row is the tab stop; the arrow keys move it, so a long list is not a long run of Tab presses
  const [roving, setRoving] = useState<string | null>(null);
  const keys = rows.map(keyOf);
  const stop = roving && keys.includes(roving) ? roving : selected && keys.includes(selected) ? selected : keys[0];
  const groups: { label: string; rows: Conversation[] }[] = [];
  for (const c of rows) {
    // a conversation back from snooze sits on top, with no day heading
    const label = snoozed && c.wake_at ? `Back ${dayLabel(new Date(c.wake_at), now, true)}` : c.back_from_snooze ? "" : dayLabel(new Date(c.sent_at), now);
    const last = groups.at(-1);
    if (last?.label === label) last.rows.push(c); else groups.push({ label, rows: [c] });
  }
  const move = (e: React.KeyboardEvent<HTMLUListElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const all = [...e.currentTarget.querySelectorAll<HTMLElement>("button[data-row]")];
    const at = all.indexOf(document.activeElement as HTMLElement);
    const next = all[e.key === "ArrowDown" ? Math.min(all.length - 1, at + 1) : Math.max(0, at - 1)];
    if (next) { e.preventDefault(); next.focus(); }
  };
  return (
    <ul className={s.list} aria-label="Conversations" onKeyDown={move}>
      {groups.map((g) => (
        <li key={g.label || "back"}>
          {g.label && <h2 className={s.day}>{g.label}</h2>}
          <ul className={s.rows}>
            {g.rows.map((c) => (
              <li key={keyOf(c)}>
                <button type="button" data-row={keyOf(c)} tabIndex={keyOf(c) === stop ? 0 : -1} onFocus={() => setRoving(keyOf(c))} className={`${s.rowBtn} ${accountColour(accounts, c.account_id)}`} data-unread={c.unread || undefined} data-one={!mixed || undefined} aria-current={selected === keyOf(c) ? "true" : undefined} disabled={c.sending || c.moving} onClick={() => onSelect(c)}
                  draggable={onDrag && !c.sending && !c.message_ids.some((id) => id.startsWith("omnikrux-sent:")) ? true : undefined} onDragStart={(e) => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", c.subject); onDrag?.(c); }} onDragEnd={() => onDrag?.(null)}>
                  <span className={s.avatar} aria-hidden="true" title={mixed ? accounts.find((a) => a.id === c.account_id)?.address : undefined}>{initials(toColumn ? c.to_name || "?" : c.from_name || c.from_addr)}</span>
                  <span className={s.from}>{c.unread && <span className={s.sr}>Unread, </span>}{toColumn ? (c.to_name ? `To ${c.to_name}` : "(no recipient)") : c.from_name || c.from_addr}{c.count > 1 ? <span className={s.count2} aria-label={`${c.count} messages`}>{c.count}</span> : null}</span>
                  <span className={s.time}>{clock(new Date(snoozed && c.wake_at ? c.wake_at : c.sent_at))}</span>
                  <span className={s.subject}>{c.subject || "(no subject)"}</span>
                  <span className={s.badges}>
                    {c.sending && <span className={s.badge} data-tone="neutral">Sending</span>}
                    {c.moving && <span className={s.badge} data-tone="neutral">Moving</span>}
                    {c.wake_at && <span className={s.badge} data-tone="neutral">Back {whenText(new Date(c.wake_at))}</span>}
                    {c.back_from_snooze && <span className={s.badge} data-tone="neutral">Back from snooze</span>}
                    {c.claim && <span className={s.badge} data-tone={c.claim.mine ? undefined : "neutral"}>{c.claim.mine ? "You have this" : `${c.claim.name} has this`}</span>}
                    {c.flagged && <span className={s.badge} data-tone="warning">Flagged</span>}
                    {c.has_attachment && <span className={s.badge} data-tone="neutral">Attachment</span>}
                    {c.invite && <span className={s.badge}>Invitation</span>}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </li>
      ))}
      {onMore && <li>{moreError && <p className={s.error} role="alert">{moreError}</p>}<button type="button" className={s.ghost} disabled={moreLoading} onClick={onMore}>{moreLoading ? "Loading…" : moreError ? "Try again" : "Load more"}</button></li>}
    </ul>
  );
}
