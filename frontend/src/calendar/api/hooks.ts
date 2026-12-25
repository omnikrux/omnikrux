import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { getChannels, getOncallSettings, getReminder, getStatus, listBusy, listChecklists, listColumns, listEvents, listKeyDates, listOncall, listPeople, listPto, listTasks, listWindows } from "./client";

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
/** Colleagues' busy blocks for a range; a failure just means none are shown. */
export const useBusy = (start: string, end: string, enabled: boolean) =>
  useQuery({ queryKey: ["calendar", "busy", start, end], queryFn: () => listBusy(start, end), enabled, staleTime: 20_000, refetchInterval: 60_000, retry: false, placeholderData: keepPreviousData });
export const useColumns = () => useQuery({ queryKey: ["calendar", "columns"], queryFn: () => listColumns() });
export const useTasks = () => useQuery({ queryKey: ["calendar", "tasks"], queryFn: () => listTasks() });
export const useWindows = (from: string, to: string) =>
  useQuery({ queryKey: ["calendar", "windows", from, to], queryFn: () => listWindows(from, to) });
export const useOncall = (from: string, to: string) =>
  useQuery({ queryKey: ["calendar", "oncall", from, to], queryFn: () => listOncall(from, to), placeholderData: keepPreviousData });
export const usePeople = () => useQuery({ queryKey: ["calendar", "people"], queryFn: listPeople });
export const usePto = () => useQuery({ queryKey: ["calendar", "pto"], queryFn: listPto });
export const useOncallSettings = () => useQuery({ queryKey: ["calendar", "oncall-settings"], queryFn: getOncallSettings });
/** Done tasks older than the board keeps by default; asked for only when the person wants them. */
export const OLDER_PAGE = 200;
export const useOlderDone = (enabled: boolean) =>
  useInfiniteQuery({
    queryKey: ["calendar", "tasks", "older"],
    queryFn: ({ pageParam }) => listTasks(undefined, undefined, "older", pageParam),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.more ? pages.length * OLDER_PAGE : undefined),
    enabled,
  });
export const useStatus = () => useQuery({ queryKey: ["calendar", "status"], queryFn: getStatus, refetchInterval: 60_000 });
export const useChannels = () => useQuery({ queryKey: ["calendar", "channels"], queryFn: getChannels });

export function useRefresh(): () => Promise<void> {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: ["calendar"] });
}

export const useChecklists = () => useQuery({ queryKey: ["calendar", "checklists"], queryFn: listChecklists });

/** The reminder of an event or window (a task's comes with the task). */
export const useReminder = (kind: "event" | "window", key: string | null) =>
  useQuery({ queryKey: ["calendar", "reminder", kind, key], queryFn: () => getReminder(kind, key!), enabled: key !== null });

export const useKeyDates = () => useQuery({ queryKey: ["calendar", "key-dates"], queryFn: listKeyDates, select: d => (Array.isArray(d) ? d : []) });
