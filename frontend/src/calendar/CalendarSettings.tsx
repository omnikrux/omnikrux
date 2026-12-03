import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getInviteCalendar, putInviteCalendar } from "./api/client";
import { SettingsNote } from "./SettingsNote";

const NONE = "";

/** Calendar's tab in Settings: which CalDAV calendar receives the invites accepted in Email. */
export function CalendarSettings({ onOpenGeneral }: { onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  const link = (text: string, section: "mail-accounts" | "channels") => <button type="button" onClick={() => onOpenGeneral(section)}>{text}</button>;
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["calendar", "invite-calendar"], queryFn: getInviteCalendar, retry: false });
  const [note, setNote] = useState("");
  const value = q.data?.current ? `${q.data.current.account_id}|${q.data.current.calendar_id}` : NONE;

  async function choose(next: string) {
    const [account_id, calendar_id] = next.split("|");
    try {
      await putInviteCalendar(next === NONE ? null : { account_id, calendar_id });
      setNote("Saved");
      await client.invalidateQueries({ queryKey: ["calendar", "invite-calendar"] });
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Could not save.");
    }
  }

  return <SettingsNote title="Calendar">
    <p>Calendar uses the accounts below. {link("Notification channels", "channels")} for reminders are in General.</p>
    <h3 style={{ margin: "16px 0 4px", fontSize: 15, fontWeight: 600 }}>Calendar for email invites</h3>
    <p>When you accept an invite in Email from an IMAP account, the event is added to this CalDAV calendar. Nothing is added unless you choose one.</p>
    {q.isError ? <p role="alert">The calendars could not be loaded.</p>
      : !q.data ? <p>Loading…</p>
      : <>
        <label>Calendar for email invites{" "}
          <select value={value} onChange={(e) => void choose(e.target.value)}>
            <option value={NONE}>None</option>
            {q.data.choices.map((c) => <option key={`${c.account_id}|${c.calendar_id}`} value={`${c.account_id}|${c.calendar_id}`}>{c.name} ({c.account})</option>)}
          </select>
        </label>
        {q.data.unavailable.length > 0 && <p role="status">Could not reach {q.data.unavailable.join(", ")}, so its calendars are not listed.</p>}
        {q.data.choices.length === 0 && <p>No CalDAV calendar is connected yet. {link("Connect one in Mail accounts", "mail-accounts")}.</p>}
        <span role="status">{note}</span>
      </>}
  </SettingsNote>;
}
