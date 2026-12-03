import { useState } from "react";
import type { CalendarSaid, Invite } from "./api";
import { EmailError } from "./api";
import { clock, whenText } from "./when";
import s from "./EmailApp.module.css";

type Answer = "accept" | "tentative" | "decline";
const SAID = { accepted: "Accepted", tentative: "Tentative", declined: "Declined" } as const;
const DONE = { accept: "accepted", tentative: "tentative", decline: "declined" } as const;

function range(invite: Invite): string {
  const a = new Date(invite.start), b = new Date(invite.end);
  if (Number.isNaN(a.getTime())) return invite.start;
  return Number.isNaN(b.getTime()) || b.getTime() === a.getTime() ? whenText(a) : `${whenText(a)} to ${clock(b)}`;
}

function calendarLine(c: CalendarSaid, said: Invite["answer"]) {
  const word = said ? SAID[said] : "Answered";
  if (c.state === "added") return c.name ? `Added to Calendar: ${c.name}` : "Added to Calendar";
  if (c.state === "choose") return <>{word}. Choose a calendar for email invites in <a href="#/settings/calendar">Calendar's settings</a> to add it there.</>;
  if (c.state === "down") return `${word}. Calendar did not answer, so the event was not added.`;
  return `${word}. The event could not be added to Calendar.`;
}

/** The meeting invitation of a message: answered through the account that received it. */
export function InviteCard({ invite, readOnly, onAnswer, onRemove }: { invite: Invite; readOnly?: string; onAnswer(answer: Answer): Promise<{ calendar?: CalendarSaid | null } | void>; onRemove(): Promise<unknown> }) {
  const [said, setSaid] = useState<Invite["answer"]>(invite.answer);
  const [calendar, setCalendar] = useState<CalendarSaid | null>(null);
  const [removed, setRemoved] = useState(false);
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const answer = async (a: Answer) => {
    setBusy(true); setError(null);
    try { const got = await onAnswer(a); setSaid(DONE[a]); setChanging(false); setCalendar(got?.calendar ?? null); }
    catch (e) { setError(e instanceof EmailError ? e.message : "The answer could not be sent. Try again."); }
    finally { setBusy(false); }
  };
  const remove = async () => {
    setBusy(true); setError(null);
    try { await onRemove(); setRemoved(true); }
    catch (e) { setError(e instanceof EmailError ? e.message : "The event could not be removed. Try again."); }
    finally { setBusy(false); }
  };
  return (
    <section className={s.invite} aria-label="Invitation">
      <h3 className={s.inviteTitle}>{invite.title}</h3>
      <dl className={s.facts}>
        <dt>When</dt><dd>{range(invite)}{invite.tz && invite.tz !== "UTC" ? ` (${invite.tz})` : " (UTC)"}</dd>
        {invite.location && <><dt>Where</dt><dd>{invite.location}</dd></>}
        <dt>Organizer</dt><dd>{invite.organizer_name || invite.organizer_addr}</dd>
        {invite.guests > 0 && <><dt>Guests</dt><dd>{invite.guests}</dd></>}
      </dl>
      {invite.cancelled ? (
        <p className={s.answered}>This meeting was cancelled.{" "}
          {removed ? "Removed from Calendar." : invite.calendar && <button type="button" className={s.link} disabled={busy} onClick={() => void remove()}>Remove from Calendar</button>}
        </p>
      ) : said && !changing ? (
        <p className={s.answered}>You: {SAID[said]} <button type="button" className={s.link} disabled={Boolean(readOnly)} title={readOnly} onClick={() => setChanging(true)}>Change answer</button></p>
      ) : (
        <div className={s.row}>
          <button type="button" className={s.primary} disabled={busy || Boolean(readOnly)} title={readOnly} onClick={() => void answer("accept")}>Accept</button>
          <button type="button" className={s.ghost} disabled={busy || Boolean(readOnly)} title={readOnly} onClick={() => void answer("tentative")}>Tentative</button>
          <button type="button" className={s.ghost} disabled={busy || Boolean(readOnly)} title={readOnly} onClick={() => void answer("decline")}>Decline</button>
        </div>
      )}
      {busy && <p className={s.dim} role="status">Sending your answer…</p>}
      {readOnly && !said && <p className={s.dim}>{readOnly}</p>}
      {calendar && !changing && <p className={s.answered} role="status">{calendarLine(calendar, said)}</p>}
      {error && <p className={s.error} role="alert">{error}</p>}
    </section>
  );
}
