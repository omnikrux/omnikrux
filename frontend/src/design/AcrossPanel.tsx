// "Across OmniKrux": what the other apps know about the object a panel shows (the hub's `related` topic).
// Only what an app answered is listed; an app that did not answer is named, never read as "nothing".
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getJson } from "../api/http";
import s from "./Across.module.css";

export type Related =
  | { kind: "cluster"; cluster: string }
  | { kind: "namespace"; cluster: string; namespace: string }
  | { kind: "workload"; cluster: string; namespace?: string; name: string; workload_kind: string }
  | { kind: "cloud_resource"; account: string; resource: string }
  | { kind: "repository"; url: string };

interface Item { id: string; title: string; detail: string | null; link: string; severity: "critical" | "warning" | "info" | null; group: string }
interface Answer { id: string; title: string; state: "answered" | "not_answered" | "failed"; items: Item[]; partial: { name: string }[] }

/** `from` is the app showing the panel: the hub leaves it out, it already shows its own. */
export function useRelated(from: string, object: Related | null) {
  const q = new URLSearchParams({ from, ...(object as Record<string, string>) });
  return useQuery({
    queryKey: ["hub", "across", "related", q.toString()], enabled: object !== null, retry: false, staleTime: 30_000,
    queryFn: ({ signal }) => getJson<{ apps: Answer[] }>(`/api/hub/across/related?${q}`, signal),
  });
}

export function Across({ from, object }: { from: string; object: Related | null }) {
  const { data, isError, isPending } = useRelated(from, object);
  const [open, setOpen] = useState<string[]>([]);
  if (object === null || isPending) return null;
  if (isError || !Array.isArray(data.apps)) return <section className={s.box} aria-label="Across OmniKrux"><h3>Across OmniKrux</h3><p className={s.quiet}>The other apps could not be asked just now.</p></section>;
  const found = data.apps.flatMap((a) => a.state === "answered" ? a.items.map((i) => ({ ...i, app: a.title })) : []);
  const missed = data.apps.filter((a) => a.state !== "answered").map((a) => a.title);
  const partly = data.apps.filter((a) => a.state === "answered" && a.partial.length).map((a) => a.title);
  if (!found.length && !missed.length && !partly.length) return null;
  const groups = [...new Set(found.map((i) => i.group))];
  return (
    <section className={s.box} aria-label="Across OmniKrux">
      <h3>Across OmniKrux</h3>
      {groups.map((g) => (
        <div key={g}>
          <h4>{g}</h4>
          <ul>
            {found.filter((i) => i.group === g).slice(0, open.includes(g) ? undefined : SHOWN).map((i) => (
              <li key={`${i.app}:${i.id}`} data-severity={i.severity ?? undefined}>
                <a href={i.link}>{i.title}</a>
                <span>{i.app}{i.detail ? `, ${i.detail}` : ""}</span>
              </li>
            ))}
          </ul>
          {!open.includes(g) && found.filter((i) => i.group === g).length > SHOWN && (
            <button type="button" className={s.more} onClick={() => setOpen([...open, g])}>Show {found.filter((i) => i.group === g).length - SHOWN} more</button>
          )}
        </div>
      ))}
      {(missed.length > 0 || partly.length > 0) && (
        <p className={s.quiet} role="status">
          {missed.length > 0 && `${list(missed)} did not answer, so there may be more. `}
          {partly.length > 0 && `${list(partly)} could only read part of what it holds.`}
        </p>
      )}
    </section>
  );
}

const SHOWN = 5;
const list = (names: string[]) => names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
