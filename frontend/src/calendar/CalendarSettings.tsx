import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../api/http";
import { getInviteCalendar, putInviteCalendar, putZone } from "./api/client";
import { browserZone, useStatus } from "./api/hooks";
import { SaveFooter, SettingsCard, SettingsField, SettingsPage, SettingsSection } from "../features/settings/page";
import a from "../features/settings/appPages.module.css";
import { PhoneLink } from "./links/PhoneLink";
import { BoardLinks } from "./links/BoardLinks";

const NONE = "";

/** UTC and the browser's zone first, then every zone the browser knows. shortcut: a browser without the list offers only those two, upgrade if one still ships without it. */
export function zoneChoices(browser: string): string[] {
  const all = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  return [...new Set(["UTC", browser, ...all])];
}

/** Calendar's tab in Settings: which CalDAV calendar receives the invites accepted in Email. */
export function CalendarSettings({ onOpenGeneral }: { onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  const link = (text: string, section: "mail-accounts" | "channels") => <button type="button" className={a.link} onClick={() => onOpenGeneral(section)}>{text}</button>;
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

  const dirty = zones.includes(chosen) && chosen !== saved;
  return <SettingsPage title="Calendar" hint={<>Calendar uses the accounts you connect in {link("Mail and calendars", "mail-accounts")}. Reminders use your {link("notification channels", "channels")}.</>}>
    {saved && <SettingsSection title="Time zone for reminders" hint={`Reminders and checklists use ${saved}. It only changes here, never because a browser opened Calendar.`}>
      <form onSubmit={e => { e.preventDefault(); if (dirty) void saveZone(chosen); }}>
        <SettingsCard footer={<SaveFooter label="Save time zone" dirty={dirty} done={zoneNote === "Saved"} problem={zoneNote && zoneNote !== "Saved" ? zoneNote : null} />}>
          <SettingsField label="Time zone">
            <input id="cal-zone" list="cal-zones" value={chosen} autoComplete="off" onChange={e => { setTyped(e.target.value); setZoneNote(""); }} onFocus={e => e.target.select()} />
          </SettingsField>
          <datalist id="cal-zones">{zones.map(z => <option key={z} value={z} />)}</datalist>
          {chosen !== "" && !zones.includes(chosen) && <p className={a.note} role="status">Pick a zone from the list, such as {browser}.</p>}
          <span className={a.alt}>
            {saved !== "UTC" && <button type="button" className={a.link} onClick={() => void saveZone("UTC")}>Use UTC</button>}
            {saved !== browser && <button type="button" className={a.link} onClick={() => void saveZone(browser)}>Use the browser's zone ({browser})</button>}
          </span>
        </SettingsCard>
      </form>
    </SettingsSection>}
    <SettingsSection title="Calendar for email invites" hint="When you accept an invite in Email from an IMAP account, the event is added to this CalDAV calendar. Nothing is added unless you choose one.">
      <SettingsCard>
        {q.isError ? <p className={a.note} role="alert">The calendars could not be loaded. <button type="button" className={a.link} onClick={() => void q.refetch()}>Retry</button></p>
          : !q.data ? <p className={a.note}>Loading calendars...</p>
          : <>
            <SettingsField label="Add accepted invites to" hint="Saved as soon as you choose.">
              <select id="invite-cal" value={value} onChange={(e) => void choose(e.target.value)}>
                <option value={NONE}>None</option>
                {q.data.choices.map((c) => <option key={`${c.account_id}|${c.calendar_id}`} value={`${c.account_id}|${c.calendar_id}`}>{c.name} ({c.account})</option>)}
              </select>
            </SettingsField>
            {q.data.chosen_elsewhere && <p className={a.note}>Invites now go to a calendar in an account you can't use. Choosing one here replaces it.</p>}
            {q.data.unavailable.length > 0 && <p className={a.note} role="status">Could not reach {q.data.unavailable.join(", ")}, so its calendars are not listed. <button type="button" className={a.link} onClick={() => void q.refetch()}>Retry</button></p>}
            {q.data.choices.length === 0 && q.data.unavailable.length === 0 && (q.data.connected === 0
              ? <p className={a.note}>No CalDAV calendar is connected yet. {link("Connect one in Mail and calendars", "mail-accounts")}.</p>
              : <p className={a.note}>A CalDAV account is connected, but its server has no calendars. Create one there, then <button type="button" className={a.link} onClick={() => void q.refetch()}>check again</button>.</p>)}
            <span className={`${a.note} ${a.live}`} role="status" data-problem={note && note !== "Saved" ? "" : undefined}>{note === "Saved" ? "Saved." : note}</span>
          </>}
      </SettingsCard>
    </SettingsSection>
    <PhoneLink />
    <BoardLinks />
  </SettingsPage>;
}
