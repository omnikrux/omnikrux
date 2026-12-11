import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../api/http";
import { getInviteCalendar, putInviteCalendar, putZone } from "./api/client";
import { browserZone, useStatus } from "./api/hooks";
import { SettingsNote } from "./SettingsNote";
import styles from "./Calendar.module.css";

const NONE = "";

/** UTC and the browser's zone first, then every zone the browser knows. shortcut: a browser without the list offers only those two, upgrade if one still ships without it. */
export function zoneChoices(browser: string): string[] {
  const all = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  return [...new Set(["UTC", browser, ...all])];
}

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
  const zones = useMemo(() => zoneChoices(browser), [browser]);
  const [typed, setTyped] = useState<string | null>(null);
  async function saveZone(zone: string) {
    try {
      await putZone(zone);
      setTyped(null);
      setZoneNote("Saved");
      await client.invalidateQueries({ queryKey: ["calendar", "status"] });
    } catch (e) { setZoneNote(failure(e)); }
  }
  const chosen = typed ?? saved ?? "";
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
    <p>Calendar uses the accounts you connect in the {link("Accounts", "mail-accounts")} tab. {link("Notification channels", "channels")} for reminders are in General.</p>
    {saved && <>
      <h3 style={{ margin: "16px 0 4px", fontSize: 15, fontWeight: 600 }}>Time zone</h3>
      <p>Reminders and checklists use {saved}. It only changes here, never because a browser opened Calendar.</p>
      <div className={styles.field} style={{ maxWidth: 360 }}>
        <label htmlFor="cal-zone">Search time zones</label>
        <input id="cal-zone" list="cal-zones" value={chosen} autoComplete="off" onChange={e => { setTyped(e.target.value); setZoneNote(""); }} onFocus={e => e.target.select()} />
        <datalist id="cal-zones">{zones.map(z => <option key={z} value={z} />)}</datalist>
      </div>
      <p>
        <button type="button" className={styles.btn} disabled={!zones.includes(chosen) || chosen === saved} onClick={() => void saveZone(chosen)}>Save time zone</button>{" "}
        {saved !== "UTC" && <button type="button" className={styles.linkBtn} onClick={() => void saveZone("UTC")}>Use UTC</button>}{" "}
        {saved !== browser && <button type="button" className={styles.linkBtn} onClick={() => void saveZone(browser)}>Use the browser's zone ({browser})</button>}
      </p>
      {chosen !== "" && !zones.includes(chosen) && <p role="status">Pick a zone from the list, such as {browser}.</p>}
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
        {q.data.chosen_elsewhere && <p>Invites now go to a calendar in an account you can't use. Choosing one here replaces it.</p>}
        {q.data.unavailable.length > 0 && <p role="status">Could not reach {q.data.unavailable.join(", ")}, so its calendars are not listed. <button type="button" className={styles.linkBtn} onClick={() => void q.refetch()}>Retry</button></p>}
        {q.data.choices.length === 0 && q.data.unavailable.length === 0 && (q.data.connected === 0
          ? <p>No CalDAV calendar is connected yet. {link("Connect one in Accounts", "mail-accounts")}.</p>
          : <p>A CalDAV account is connected, but its server has no calendars. Create one there, then <button type="button" className={styles.linkBtn} onClick={() => void q.refetch()}>check again</button>.</p>)}
        <span role="status">{note}</span>
      </>}
  </SettingsNote>;
}
