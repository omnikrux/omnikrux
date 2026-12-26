// The "What changed" page. The address holds the filters, so a link shows the same list.

import { useEffect, useState, type FormEvent } from "react";
import { ChangeTimeline } from "./ChangeTimeline";
import { useChanges } from "./useChanges";
import { changesHash } from "./words";
import s from "./Changes.module.css";

const HOUR = 3_600_000;
const SPANS = { hour: HOUR, day: 24 * HOUR, week: 7 * 24 * HOUR };
const RANGES = { hour: "Last hour", day: "Last day", week: "Last week", own: "Own range" };
type Range = keyof typeof RANGES;

interface Filters { range: Range; since: string; until?: string; place?: string }

function readHash(): Filters {
  const q = new URLSearchParams(location.hash.split("?")[1] ?? "");
  const place = q.get("place") || undefined;
  const from = Date.parse(q.get("since") ?? ""), to = Date.parse(q.get("until") ?? "");
  if (from < to) return { range: "own", since: new Date(from).toISOString(), until: new Date(to).toISOString(), place };
  const asked = q.get("range");
  const range = asked === "hour" || asked === "week" ? asked : "day";
  return { range, since: new Date(Date.now() - SPANS[range]).toISOString(), place };
}

/** A time in the form a datetime-local box takes. */
const local = (iso: string) => {
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
};

export function ChangesView() {
  const [filters, setFilters] = useState(readHash);
  const [own, setOwn] = useState(false);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    const onAddress = () => { if (location.hash.startsWith("#/changes")) setFilters(readHash()); };
    window.addEventListener("hashchange", onAddress);
    window.addEventListener("popstate", onAddress);
    return () => { window.removeEventListener("hashchange", onAddress); window.removeEventListener("popstate", onAddress); };
  }, []);
  // Read without the place filter, so the list of places does not shrink to the chosen one.
  const span = filters.range === "own" ? undefined : SPANS[filters.range];
  const all = useChanges({ since: filters.since, span, until: filters.until, limit: 1 });
  const places = all.data?.pages[0].places ?? [];
  const go = (hash: string) => {
    history.replaceState(history.state, "", hash);
    setFilters(readHash());
  };
  const pick = (range: Range) => {
    setProblem("");
    setOwn(range === "own");
    if (range !== "own") go(changesHash({ range, place: filters.place }));
  };
  const show = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const from = Date.parse(String(form.get("from"))), to = Date.parse(String(form.get("to")));
    if (!(from < to)) return setProblem("Choose a start that is before the end.");
    if (to - from > 90 * 24 * HOUR) return setProblem("A range can be 90 days at most.");
    setProblem("");
    setOwn(false);
    go(changesHash({ since: new Date(from).toISOString(), until: new Date(to).toISOString(), place: filters.place }));
  };
  const range: Range = own ? "own" : filters.range;
  return (
    <div className={s.page}>
      <div className={s.column}>
        <header className={s.top}>
          <h1>What changed</h1>
          <p>Changes through OmniKrux and outside it, kept for 90 days.</p>
        </header>
        <div className={s.filters}>
          <label>Time
            <select value={range} onChange={(e) => pick(e.target.value as Range)}>
              {Object.entries(RANGES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label>Place
            <select value={filters.place ?? ""} onChange={(e) => go(changesHash({
              place: e.target.value, ...(filters.until ? { since: filters.since, until: filters.until } : { range: filters.range }),
            }))}>
              <option value="">Everywhere</option>
              {places.map((p) => <option key={`${p.kind}:${p.id}`} value={p.id}>{p.name}</option>)}
              {filters.place && !places.some((p) => p.id === filters.place) && <option value={filters.place}>{filters.place}</option>}
            </select>
          </label>
          {range === "own" && (
            <form className={s.own} onSubmit={show} key={`${filters.since}${filters.until}`}>
              <label>From<input type="datetime-local" name="from" required defaultValue={local(filters.since)} /></label>
              <label>To<input type="datetime-local" name="to" required defaultValue={local(filters.until ?? new Date().toISOString())} /></label>
              <button type="submit" className="okx-btn">Show</button>
            </form>
          )}
        </div>
        {problem && <p className={s.problem} role="alert">{problem}</p>}
        <ChangeTimeline since={filters.since} span={span} until={filters.until} place={filters.place} />
      </div>
    </div>
  );
}
