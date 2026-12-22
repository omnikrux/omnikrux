// The palette's results from the other apps: the hub asks each app's `search` (X71 contract) and
// says which did not answer. Plain fetch, so the palette needs no query client.
import { useEffect, useState } from "react";
import { getJson } from "../../api/http";
import type { Across } from "../today/today";
import type { Command } from "./commands";

interface SearchItem { id: string; title: string; detail: string | null; link: string; group: string }
export const SEARCH_AFTER_MS = 250; // typing pauses this long before the apps are asked
export const MIN_LETTERS = 2;

export interface AcrossResult { commands: Command[]; missed: string[]; partly: string[]; reading: boolean }
const GAP: AcrossResult = { commands: [], missed: ["Other apps"], partly: [], reading: false };
const NONE: AcrossResult = { commands: [], missed: [], partly: [], reading: false };

/** A console link the browser opens in the same window, as the bell does. */
const open = (link: string) => () => { location.hash = link; };

export function useAcrossSearch(query: string, enabled: boolean): AcrossResult {
  const q = query.trim();
  const [got, setGot] = useState<{ q: string; result: AcrossResult } | null>(null);
  const asks = enabled && q.length >= MIN_LETTERS;
  useEffect(() => {
    if (!asks) return;
    setGot(null); // a retyped query shows as pending, never the last query's results
    const ctl = new AbortController();
    const timer = setTimeout(() => {
      getJson<Across<SearchItem>>(`/api/hub/across/search?${new URLSearchParams({ q })}`, ctl.signal).then(
        (r) => !ctl.signal.aborted && setGot({ q, result: !Array.isArray(r?.apps) ? GAP : {
          reading: false,
          missed: r.apps.filter((a) => a.state !== "answered").map((a) => a.title),
          partly: r.apps.filter((a) => a.state === "answered" && a.partial.length > 0).map((a) => a.title),
          commands: r.apps.flatMap((a) => a.state !== "answered" ? [] : a.items.map((i): Command => ({
            id: `search:${a.id}:${i.id}`, label: i.title, hint: i.detail ?? undefined, group: i.group, keywords: [], run: open(i.link),
          }))),
        } }),
        // The hub itself did not answer: every app is a gap, never "nothing found".
        () => !ctl.signal.aborted && setGot({ q, result: GAP }),
      );
    }, SEARCH_AFTER_MS);
    return () => { clearTimeout(timer); ctl.abort(); };
  }, [asks, q]);
  if (!asks) return NONE;
  return got?.q === q ? got.result : { commands: [], missed: [], partly: [], reading: true };
}
