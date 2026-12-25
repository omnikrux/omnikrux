import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";

/** A task a person owns in Compliance or Security, as the hub's `work` share gives it (X158). Calendar keeps no copy. */
export interface WorkItem { id: string; app: "compliance" | "secops"; title: string; detail: string | null; due: string | null; state: "open" | "done"; owner: { id: string; name: string }; mine: boolean; link: string }
interface Answer { id: string; title: string; state: "answered" | "not_answered" | "failed"; why: string | null; partial: { name: string; why: string | null }[]; items: WorkItem[] }
export const APP_NAME: Record<WorkItem["app"], string> = { compliance: "Compliance", secops: "Security" };

/** Work from the other apps; Calendar works as before when they are absent or do not answer (`notices` says in words which did not answer or were cut). */
export function useWork() {
  const q = useQuery({
    queryKey: ["hub", "across", "work"], retry: false, refetchInterval: 60_000,
    queryFn: ({ signal }) => getJson<{ apps: Answer[] }>("/api/hub/across/work", signal),
  });
  const apps = (q.data?.apps ?? []).filter(a => a.id !== "calendar"); // Calendar's own owned tasks are on the board already
  return {
    items: apps.flatMap(a => a.items),
    notices: [
      ...(q.isError ? ["The tasks of Compliance and Security could not be loaded, so they are not shown."] : []),
      ...apps.filter(a => a.state !== "answered").map(a => `${a.title} did not answer, its tasks are not shown.`),
      ...apps.flatMap(a => a.partial.map(p => `${a.title}: ${p.why ?? p.name}`)),
    ],
  };
}
