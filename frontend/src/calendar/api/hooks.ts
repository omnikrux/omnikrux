import { useEffect } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { getChannels, getReminder, getStatus, listChecklists, listEvents, listOncall, listTasks, listWindows, putZone } from "./client";

export const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

/** Events in a range of instants (ISO strings). Calendar answers from what it keeps and says
 *  `syncing` while it asks the calendar servers again: then the answer is asked for again shortly. */
export const eventsQuery = (start: string, end: string) => ({
  queryKey: ["calendar", "events", start, end],
  queryFn: () => listEvents(start, end),
  staleTime: 20_000,
});
export const useEvents = (start: string, end: string) =>
  useQuery({ ...eventsQuery(start, end), placeholderData: keepPreviousData, refetchInterval: q => (q.state.data?.syncing ? 1500 : 60_000) });
export const useTasks = () => useQuery({ queryKey: ["calendar", "tasks"], queryFn: () => listTasks() });
export const useWindows = (from: string, to: string) =>
  useQuery({ queryKey: ["calendar", "windows", from, to], queryFn: () => listWindows(from, to) });
export const useOncall = () => useQuery({ queryKey: ["calendar", "oncall"], queryFn: listOncall });
export const useStatus = () => useQuery({ queryKey: ["calendar", "status"], queryFn: getStatus, refetchInterval: 60_000 });
export const useChannels = () => useQuery({ queryKey: ["calendar", "channels"], queryFn: getChannels });

/** Tells Calendar the browser's zone when it differs from the saved one; Calendar needs it for reminders. */
export function useZone(zone: string, saved: string | undefined): void {
  const client = useQueryClient();
  useEffect(() => {
    if (saved === undefined || saved === zone) return;
    void putZone(zone).then(() => client.invalidateQueries({ queryKey: ["calendar", "status"] })).catch(() => undefined);
  }, [zone, saved, client]);
}

export function useRefresh(): () => Promise<void> {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: ["calendar"] });
}

export const useChecklists = () => useQuery({ queryKey: ["calendar", "checklists"], queryFn: listChecklists });

/** The reminder of an event or window (a task's comes with the task). */
export const useReminder = (kind: "event" | "window", key: string | null) =>
  useQuery({ queryKey: ["calendar", "reminder", kind, key], queryFn: () => getReminder(kind, key!), enabled: key !== null });
