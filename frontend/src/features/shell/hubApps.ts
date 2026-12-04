import { useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { deleteEmpty, getJson } from "../../api/http";

export type HubAppState = "running" | "not_responding" | "needs_newer_hub";
export interface HubApp {
  id: string; title: string; version: string; needs_hub: string; state: HubAppState;
  last_answer_at: string; ui_entry: string;
}
export interface HubApps {
  hub: { version: string };
  apps: HubApp[];
  available: { id: string; title: string }[];
}

export const HUB_APPS_KEY = ["hub", "apps"] as const;
const FAST_POLL_MS = 10000;

function valid(data: unknown): data is HubApps {
  const d = data as Partial<HubApps> | null;
  return !!d && typeof d.hub?.version === "string" && Array.isArray(d.apps) && Array.isArray(d.available);
}

/** The hub's list of apps, read once per load (every 10 s where the Apps list is open); a state change shows without a reload. */
export function useHubApps(fast = false): UseQueryResult<HubApps> {
  return useQuery({
    queryKey: HUB_APPS_KEY,
    queryFn: async ({ signal }) => {
      const data = await getJson<unknown>("/api/hub/apps", signal);
      if (!valid(data)) throw new Error("The hub's list of apps came back in a form this page does not know.");
      return data;
    },
    refetchInterval: fast ? FAST_POLL_MS : false, // once per load and on a change (focus, install, remove); polled only where the Apps list is open
    retry: false,
    staleTime: 10_000,
  });
}

/** Takes an app that is not responding off the list (its data stays in its own volume). */
export function useRemoveHubApp() {
  const client = useQueryClient();
  return async (id: string) => {
    await deleteEmpty(`/api/hub/apps/${encodeURIComponent(id)}`);
    await client.invalidateQueries({ queryKey: HUB_APPS_KEY });
  };
}

/** `Answered 2 s ago`, or the time of the last answer when the app has gone quiet. */
export function answerWords(app: HubApp, now: number): string {
  const at = Date.parse(app.last_answer_at);
  if (Number.isNaN(at)) return "No answer yet";
  const seconds = Math.max(0, Math.round((now - at) / 1000));
  const ago = seconds < 60 ? `${seconds} s` : seconds < 3600 ? `${Math.round(seconds / 60)} min` : `${Math.round(seconds / 3600)} h`;
  if (app.state === "running") return `Answered ${ago} ago`;
  const time = new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  return `Last answered at ${time}, ${ago} ago`;
}

/** The commands that start an available app next to the hub. */
export const composeCommand = (id: string) => `docker compose --profile ${id} up -d`;
export const helmCommand = (id: string) => `helm upgrade omnikrux omnikrux/omnikrux --reuse-values --set ${id}.enabled=true`;
