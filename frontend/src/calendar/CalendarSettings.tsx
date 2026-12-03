import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../api/http";
import { getInviteCalendar, putInviteCalendar, putZone } from "./api/client";
import { browserZone, useStatus } from "./api/hooks";
import { SettingsNote } from "./SettingsNote";
import styles from "./Calendar.module.css";

const NONE = "";

/** Calendar's tab in Settings: which CalDAV calendar receives the invites accepted in Email. */
export function CalendarSettings({ onOpenGeneral }: { onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  const link = (text: string, section: "mail-accounts" | "channels") => <button type="button" className={styles.linkBtn} onClick={() => onOpenGeneral(section)}>{text}</button>;
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["calendar", "invite-calendar"], queryFn: getInviteCalendar, retry: false });
  const [note, setNote] = useState("");
  const status = useStatus();
  const saved = status.data?.zone;
  const browser = browserZone();
  const [zoneNote, setZoneNote] = useState("");
  async function useBrowserZone() {
    try {
      await putZone(browser);
      setZoneNote("Saved");
      await client.invalidateQueries({ queryKey: ["calendar", "status"] });
    } catch (e) { setZoneNote(failure(e)); }
  }
  const value = q.data?.current ? `${q.data.current.account_id}|${q.data.current.calendar_id}` : NONE;

  async function choose(next: string) {
    const [account_id, calendar_id] = next.split("|");
    try {
      await putInviteCalendar(next === NONE ? null : { account_id, calendar_id });
      setNote("Saved");
      await client.invalidateQueries({ queryKey: ["calendar", "invite-calendar"] });
    } catch (e) {
      setNote(failure(e));
    }
  }

  return <SettingsNote title="Calendar">
    <p>Calendar uses the accounts below. {link("Notification channels", "channels")} for reminders are in General.</p>
    {saved && <>
      <h3 style={{ margin: "16px 0 4px", fontSize: 15, fontWeight: 600 }}>Time zone</h3>
      <p>Reminders and checklists use {saved}. It only changes here, never because a browser opened Calendar.</p>
      {saved !== browser && <p>This browser reports {browser}. <button type="button" className={styles.linkBtn} onClick={() => void useBrowserZone()}>Use {browser}</button></p>}
      <span role="status">{zoneNote}</span>
    </>}
    <h3 style={{ margin: "16px 0 4px", fontSize: 15, fontWeight: 600 }}>Calendar for email invites</h3>
    <p>When you accept an invite in Email from an IMAP account, the event is added to this CalDAV calendar. Nothing is added unless you choose one.</p>
    {q.isError ? <p role="alert">The calendars could not be loaded. <button type="button" className={styles.linkBtn} onClick={() => void q.refetch()}>Retry</button></p>
      : !q.data ? <p>Loading calendars...</p>
      : <>
        <div className={styles.field} style={{ maxWidth: 360 }}>
          <label htmlFor="invite-cal">Add accepted invites to</label>
          <select id="invite-cal" value={value} onChange={(e) => void choose(e.target.value)}>
            <option value={NONE}>None</option>
            {q.data.choices.map((c) => <option key={`${c.account_id}|${c.calendar_id}`} value={`${c.account_id}|${c.calendar_id}`}>{c.name} ({c.account})</option>)}
          </select>
        </div>
        {q.data.unavailable.length > 0 && <p role="status">Could not reach {q.data.unavailable.join(", ")}, so its calendars are not listed. <button type="button" className={styles.linkBtn} onClick={() => void q.refetch()}>Retry</button></p>}
        {q.data.choices.length === 0 && q.data.unavailable.length === 0 && (q.data.connected === 0
          ? <p>No CalDAV calendar is connected yet. {link("Connect one in Accounts", "mail-accounts")}.</p>
          : <p>A CalDAV account is connected, but its server has no calendars. Create one there, then <button type="button" className={styles.linkBtn} onClick={() => void q.refetch()}>check again</button>.</p>)}
        <span role="status">{note}</span>
      </>}
  </SettingsNote>;
}
