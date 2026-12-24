import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { failure, getJson } from "../../api/http";

export interface Person { id: string; name: string }
/** The people an owner can be: the hub's team list, names only. */
export const usePeople = () => useQuery({ queryKey: ["hub", "team"], staleTime: 60_000, queryFn: () => getJson<{ people: Person[] }>("/api/hub/team") });

const SEARCH_FROM = 11; // with more people than this, a search box narrows the list

/**
 * A dropdown of the people that exist. The form reads the picked person's id from the select named `name`
 * (empty means Nobody). A text owner kept from before is shown as `current` until someone is picked.
 */
export function OwnerPicker({ name, label = "Owner", optional = false, id, current, onPick, className, selectClass }: {
  name: string; label?: string; optional?: boolean; id?: string | null; current?: string | null; onPick?: (id: string | null) => void; className?: string; selectClass?: string;
}) {
  const q = usePeople();
  const [find, setFind] = useState("");
  const [pick, setPick] = useState<string | null>(null); // only what the person picked: a changed owner on the page shows through
  useEffect(() => setPick(null), [id]); // the owner on the page changed (a save, a colleague): what shows follows it
  const val = pick ?? id ?? "";
  const people = q.data?.people;
  const shown = useMemo(() => {
    const t = find.trim().toLowerCase();
    const list = people ?? [];
    return t ? list.filter(p => p.name.toLowerCase().includes(t) || p.id === val) : list;
  }, [people, find, val]);
  if (q.isError) return <p className={className} role="alert">{label}: the people could not be read ({failure(q.error)}). {current ? `The owner stays ${current}.` : "Try again in a moment."}</p>;
  if (!people) return <p className={className} role="status">{label}: loading the people…</p>;
  const legacy = !id && !!current;
  const gone = !!id && !people.some(p => p.id === id); // a person removed from OmniKrux stays until someone is picked
  return (
    <label className={className}>{label}
      {people.length >= SEARCH_FROM && <input type="search" aria-label={`Search ${label.toLowerCase()}`} placeholder="Search people" value={find} onChange={e => setFind(e.target.value)} />}
      <select name={name} className={selectClass} value={val} required={!optional && !legacy} onChange={e => { setPick(e.target.value); onPick?.(e.target.value || null); }}>
        <option value="">{optional ? "Nobody" : "Pick a person"}</option>
        {gone && <option value={id}>{current ?? "A person"} (no longer in OmniKrux, pick one)</option>}
        {shown.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
      {legacy && <small role="note">{current} is not a person in OmniKrux, pick one.</small>}
    </label>
  );
}

/**
 * What a form says about the owner: nothing (left out, so the server keeps it) unless the picker is on screen and the
 * person differs from `initial`. An unreadable list, a text owner or a removed person is never cleared by a save.
 */
export function ownerChange(form: HTMLFormElement, name: string, initial?: string | null): { owner_id?: string | null } {
  const sel = form.elements.namedItem(name);
  if (!(sel instanceof HTMLSelectElement) || sel.value === (initial ?? "")) return {};
  return { owner_id: sel.value || null };
}

/** Who made something, in words: what OmniKrux does by itself says so, never "local" or "system" (X158). A person stays as recorded. */
export function madeBy(actor: string | null | undefined): string {
  if (!actor) return "OmniKrux itself";
  if (actor === "system" || actor === "OmniKrux") return "OmniKrux itself";
  if (actor === "local") return "the local user";
  const name = actor.replace(/ \((password|break-glass)\)$/, "");
  return name.includes("@") ? name.split("@")[0] : name; // an address is never a name
}
