// Everything that changed in a window, newest first, with the times OmniKrux was not looking as
// breaks in the same line. It never says nothing changed for a time or a place nobody watched.

import { useState, type ReactNode } from "react";
import { HttpError, failure } from "../../api/http";
import { useChanges, type ChangesAsk } from "./useChanges";
import {
  NAMES_FOR_AUDITORS, NOTHING_WATCHED, NOT_REPORTED, REMOVED, dayWords, fieldWords, firstWords, gapWords, timeWords, told, whoWords,
  type Change, type Watched,
} from "./words";
import s from "./Changes.module.css";

const FIELDS = 3;

type Item = { key: string; at: string } & ({ change: Change } | { gap: string; why: string | null } | { first: string });

function ChangeRow({ c, named }: { c: Change; named: boolean }) {
  const [all, setAll] = useState(false);
  const { sentence, fields } = told(c);
  const shown = all ? fields : fields.slice(0, FIELDS);
  return (
    <>
      <p className={s.sentence}>{sentence}</p>
      {shown.length > 0 && <ul className={s.fields}>{shown.map((f, i) => <li key={i}>{fieldWords(f)}</li>)}</ul>}
      {fields.length > FIELDS && (
        <button type="button" className={s.showAll} aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${fields.length}`}</button>
      )}
      <p className={s.meta}>
        {c.place && <span>{c.place.name}</span>}
        <time dateTime={c.at}>{timeWords(c)}</time>
        <span>{whoWords(c, named)}</span>
      </p>
    </>
  );
}

/** Changes, gaps and first-watched moments in one line, newest first. With more pages to come, only down to the oldest change read. */
function merge(changes: Change[], places: Watched[], since: string, more: boolean): Item[] {
  const extras: Item[] = places.flatMap((p) => [
    ...p.gaps.map((g) => ({ key: `g${p.id}${g.from}`, at: g.to, gap: gapWords(p.name, g), why: g.why })),
    ...(p.why !== NOT_REPORTED && Date.parse(p.first) > Date.parse(since) ? [{ key: `f${p.id}`, at: p.first, first: firstWords(p) }] : []),
  ]);
  const floor = more && changes.length ? Date.parse(changes[changes.length - 1].at) : -Infinity;
  return [...changes.map((c) => ({ key: c.id, at: c.at, change: c })), ...extras.filter((e) => Date.parse(e.at) >= floor)]
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
}

/** What an empty list may claim: "no change" only for places watched the whole window. */
// shortcut: a removed place is never called quiet, even for a range before its removal; fix when the hub sends the removal time.
function emptyWords(places: Watched[], since: string): string {
  const unsure = places.filter((p) => p.why === REMOVED || p.gaps.length > 0 || p.blind.length > 0 || Date.parse(p.first) > Date.parse(since)).map((p) => p.name);
  return unsure.length === 0 ? "No change seen in this time." : `No change seen, but OmniKrux cannot tell for all of this time about ${unsure.join(", ")}.`;
}

export function ChangeTimeline({ since, span, until, place, limit = 50, seeMore, older }: Omit<ChangesAsk, "limit"> & {
  limit?: number;
  /** Where "See more" goes; without it the list reads further pages itself. */
  seeMore?: string;
  /** Shown when this hub is too old to keep a timeline (404). */
  older?: ReactNode;
}) {
  const q = useChanges({ since, span, until, place, limit });
  const data = q.data;
  if (older !== undefined && q.error instanceof HttpError && q.error.status === 404) return <>{older}</>;
  const retry = <button type="button" className="okx-btn okx-btn--sm" onClick={() => void q.refetch()}>Try again</button>;
  if (!data) {
    return q.isError
      ? <p className={s.problem} role="alert">The changes could not be read. {failure(q.error)} {retry}</p>
      : <p className={s.note} role="status">Loading changes…</p>;
  }
  const first = data.pages[0];
  const changes = data.pages.flatMap((p) => p.changes);
  const from = span ? new Date(Date.now() - span).toISOString() : since;
  const items = merge(changes, first.places, from, q.hasNextPage);
  const Day = seeMore ? "h4" : "h2";
  const days: { day: string; items: Item[] }[] = [];
  for (const item of items) {
    const day = dayWords(item.at);
    if (days[days.length - 1]?.day !== day) days.push({ day, items: [] });
    days[days.length - 1].items.push(item);
  }
  return (
    <div className={s.timeline}>
      {q.isError && <p className={s.problem} role="alert">Couldn't read the changes again. {retry}</p>}
      {first.places.length === 0 && <p className={s.note}>{NOTHING_WATCHED}</p>}
      {first.audit === "not_allowed" && <p className={s.note}>{NAMES_FOR_AUDITORS}</p>}
      {first.places.filter((p) => p.blind.length > 0).map((p) => <p key={p.id} className={s.note}>In {p.name}, OmniKrux could not read these for some or all of this time: {p.blind.join(", ")}.</p>)}
      {first.places.filter((p) => p.why === NOT_REPORTED || p.why === REMOVED).map((p) => <p key={p.id} className={s.note}>{p.name}: {p.why}</p>)}
      {changes.length === 0 && first.places.length > 0 && <p className={s.note}>{emptyWords(first.places, from)}</p>}
      {days.map(({ day, items: rows }) => (
        <section key={day} aria-label={day}>
          <Day className={s.day}>{day}</Day>
          <ul className={s.rail}>
            {rows.map((item) => "change" in item
              ? <li key={item.key} className={s.row}><ChangeRow c={item.change} named={first.audit === "included"} /></li>
              : "gap" in item
                ? <li key={item.key} className={s.gap}><p className={s.sentence}>{item.gap}</p>{item.why && <p className={s.meta}>{item.why}</p>}</li>
                : <li key={item.key} className={s.first}><p>{item.first}</p></li>)}
          </ul>
        </section>
      ))}
      {q.hasNextPage && (seeMore
        ? <p className={s.note}><a href={seeMore}>See more</a></p>
        : <button type="button" className="okx-btn" disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>{q.isFetchingNextPage ? "Reading…" : "More"}</button>)}
    </div>
  );
}
