import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getChannels, getStatus, listEvents, listOncall, listTasks, listWindows, putZone } from "./client";

export const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

/** Events in a range of instants (ISO strings); a new range is a new query, so a view change refetches. */
export const useEvents = (start: string, end: string) =>
  useQuery({ queryKey: ["calendar", "events", start, end], queryFn: () => listEvents(start, end), refetchInterval: 120_000 });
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
