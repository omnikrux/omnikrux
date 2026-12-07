import { useQuery } from "@tanstack/react-query";
import { useState, type ClipboardEvent, type KeyboardEvent } from "react";
import { suggestGuests } from "../api/client";
import type { Answer, Guest } from "../api/types";
import styles from "../Calendar.module.css";
import { invalidProps, type FormError } from "../Panel";

// The same shape the server accepts.
const ADDRESS = /^[^@\s,;:<>"()[\]\\]+@[^@\s,;:<>"()[\]\\]+\.[^@\s,;:<>"()[\]\\.]+$/;
export const NO_INVITES = "This calendar's server does not send invites, so guests cannot be added here";

/** The list with the typed addresses added, or why one of them cannot be. */
export function addGuests(list: string[], text: string, own: string | null | undefined): string[] | string {
  const next = [...list];
  for (const raw of text.split(/[,;\s]+/).filter(Boolean)) {
    const address = raw.toLowerCase();
    if (address.length > 254 || !ADDRESS.test(address)) return `"${raw}" is not an email address.`;
    if (address === own?.toLowerCase()) return "That is your own address. You are already on the event.";
    if (!next.includes(address)) next.push(address);
  }
  return next.length > 100 ? "An event can have 100 guests at most." : next;
}

interface FieldProps {
  guests: string[]; draft: string; own: string | null | undefined; hint: string; error: FormError | null; available: boolean;
  onGuests(list: string[]): void; onDraft(text: string): void; onProblem(text: string): void;
}

export function GuestField({ guests, draft, own, hint, error, available, onGuests, onDraft, onProblem }: FieldProps) {
  const [active, setActive] = useState(-1);
  const [shut, setShut] = useState(false);
  const query = draft.trim().toLowerCase();
  const found = useQuery({ queryKey: ["calendar", "guest-suggest", query], queryFn: () => suggestGuests(query), enabled: available && query.length >= 2 }).data;
  const options = query.length >= 2 && !shut ? (found?.guests ?? []).filter(g => !guests.includes(g.address) && g.address !== own?.toLowerCase()) : [];

  if (!available) {
    return (
      <div className={styles.field}>
        <label htmlFor="ev-guests">Guests</label>
        <input id="ev-guests" disabled placeholder="Not available on this calendar" aria-describedby="ev-guests-why" />
        <p id="ev-guests-why" className={styles.note} style={{ margin: 0 }}>{NO_INVITES}</p>
      </div>
    );
  }

  const add = (text: string) => {
    const next = addGuests(guests, text, own);
    if (typeof next === "string") return onProblem(next);
    onGuests(next);
    onDraft("");
    setActive(-1);
  };
  const keys = (e: KeyboardEvent<HTMLInputElement>) => {
    if (options.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      setActive(a => (e.key === "ArrowDown" ? (a + 1) % options.length : (a <= 0 ? options.length : a) - 1));
    } else if ((e.key === "Enter" && (draft.trim() || active >= 0)) || e.key === ",") {
      e.preventDefault();
      add(options[active]?.address ?? draft);
    } else if (e.key === "Backspace" && !draft && guests.length) {
      e.preventDefault();
      onGuests(guests.slice(0, -1));
    } else if (e.key === "Escape" && options.length) {
      // Closes the suggestions only, not the panel.
      e.stopPropagation();
      setShut(true);
    }
  };
  const paste = (e: ClipboardEvent) => {
    const text = e.clipboardData.getData("text");
    if (!/[,;\n]/.test(text)) return;
    e.preventDefault();
    add(`${draft} ${text}`);
  };

  return (
    <div className={styles.field}>
      <label htmlFor="ev-guests">Guests</label>
      <div className={styles.guestBox}>
        {guests.map(address => (
          <span key={address} className={styles.guestChip}>
            {address}
            <button type="button" aria-label={`Remove ${address}`} onClick={() => onGuests(guests.filter(g => g !== address))}>×</button>
          </span>
        ))}
        <input id="ev-guests" role="combobox" aria-label="Add a guest by email" aria-expanded={options.length > 0} aria-controls="ev-guest-list" aria-autocomplete="list"
          aria-activedescendant={active >= 0 && options[active] ? `ev-guest-${active}` : undefined} autoComplete="off" inputMode="email" placeholder={guests.length ? "" : "name@example.com"}
          {...invalidProps(error, "ev-guests")} value={draft} onKeyDown={keys} onPaste={paste} onChange={e => { onDraft(e.target.value); setActive(-1); setShut(false); }} />
      </div>
      {options.length > 0 && (
        <ul id="ev-guest-list" className={styles.suggest} role="listbox" aria-label="Addresses from your calendar">
          {options.map((g, i) => (
            <li key={g.address} id={`ev-guest-${i}`} role="option" aria-selected={i === active} onMouseDown={e => e.preventDefault()} onClick={() => add(g.address)}>
              <span>{g.address}</span><small>in {g.events} {g.events === 1 ? "event" : "events"}</small>
            </li>
          ))}
        </ul>
      )}
      <span className={styles.hint}>{hint}</span>
    </div>
  );
}

type Shown = Answer | "none";
const WORD: Record<Shown, string> = { accepted: "accepted", maybe: "maybe", declined: "declined", none: "no answer" };
const mark = (answer: Shown) => <span className={styles.mark} data-answer={answer} aria-hidden="true" />;
const initials = (g: Guest) => (g.name || g.address).split(/[\s.@_-]+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join("");

export function GuestList({ guests }: { guests: Guest[] }) {
  const counted = guests.filter(g => !g.organizer || g.answer);
  const summary = (Object.keys(WORD) as Shown[]).map(a => [a, counted.filter(g => (g.answer ?? "none") === a).length] as const).filter(([, n]) => n);
  return (
    <section className={styles.field} aria-label="Guest list">
      <span>Guests, {guests.length}</span>
      <p className={styles.summary}>{summary.map(([a, n]) => <span key={a}>{mark(a)}{n} {WORD[a]}</span>)}</p>
      <ul className={styles.guests}>
        {guests.map(g => (
          <li key={g.address}>
            <span className={styles.avatar} aria-hidden="true">{initials(g)}</span>
            <span className={styles.who}><b>{g.me ? "You" : g.name || g.address}</b>{(g.me || g.name) && <small>{g.address}</small>}</span>
            {g.organizer ? <span className={styles.pill}>Organizer</span> : <span className={styles.said}>{mark(g.answer ?? "none")}{g.answer ? WORD[g.answer] : "no answer yet"}</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}

const CHOICES: [Answer, string][] = [["accepted", "Accept"], ["maybe", "Maybe"], ["declined", "Decline"]];
export const ANSWER_LABEL: Record<Answer, string> = { accepted: "Accepted", maybe: "Maybe", declined: "Declined" };

interface BarProps { organizer: string; mine: Shown | null | undefined; sent: boolean; blocked: string | null; busy: boolean; onAnswer(answer: Answer): void }

export function AnswerBar({ organizer, mine, sent, blocked, busy, onAnswer }: BarProps) {
  return (
    <div className={styles.answer} data-focus tabIndex={-1}>
      <span>Invited by <b>{organizer}</b></span>
      {mine && (
        <>
          <div className={styles.seg} role="group" aria-label="Your answer">
            {CHOICES.map(([value, text]) => (
              <button key={value} type="button" data-keep data-answer={value} aria-pressed={mine === value} disabled={busy || !!blocked} onClick={() => onAnswer(value)}>{text}</button>
            ))}
          </div>
          <span className={styles.hint} role="status">{blocked ?? (mine === "none" ? "You have not answered yet." : `Your answer: ${ANSWER_LABEL[mine]}${sent ? `, sent to ${organizer}` : ""}`)}</span>
        </>
      )}
    </div>
  );
}
