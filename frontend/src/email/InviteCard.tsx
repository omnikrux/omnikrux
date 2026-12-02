import { useState } from "react";
import type { Invite } from "./api";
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

/** The meeting invitation of a message: answered through the account that received it. */
export function InviteCard({ invite, onAnswer }: { invite: Invite; onAnswer(answer: Answer): Promise<unknown> }) {
  const [said, setSaid] = useState<Invite["answer"]>(invite.answer);
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const answer = async (a: Answer) => {
    setBusy(true); setError(null);
    try { await onAnswer(a); setSaid(DONE[a]); setChanging(false); }
    catch (e) { setError(e instanceof EmailError ? e.message : "The answer could not be sent. Try again."); }
    finally { setBusy(false); }
  };
  return (
    <section className={s.invite} aria-label="Invitation">
      <h3 className={s.inviteTitle}>{invite.title}</h3>
      <dl className={s.facts}>
        <dt>When</dt><dd>{range(invite)}</dd>
        {invite.location && <><dt>Where</dt><dd>{invite.location}</dd></>}
        <dt>Organizer</dt><dd>{invite.organizer_name || invite.organizer_addr}</dd>
        {invite.guests > 0 && <><dt>Guests</dt><dd>{invite.guests}</dd></>}
      </dl>
      {said && !changing ? (
        <p className={s.answered}>You: {SAID[said]} <button type="button" className={s.link} onClick={() => setChanging(true)}>Change answer</button></p>
      ) : (
        <div className={s.row}>
          <button type="button" className={s.primary} disabled={busy} onClick={() => void answer("accept")}>Accept</button>
          <button type="button" className={s.ghost} disabled={busy} onClick={() => void answer("tentative")}>Tentative</button>
          <button type="button" className={s.ghost} disabled={busy} onClick={() => void answer("decline")}>Decline</button>
        </div>
      )}
      {error && <p className={s.error} role="alert">{error}</p>}
    </section>
  );
}
