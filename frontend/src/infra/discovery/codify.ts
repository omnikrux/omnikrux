import { useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson, postJson } from "../../api/http";
import type { SplitState } from "./split";

export type Step = "waiting" | "writing" | "polishing" | "planning" | "importing" | "done" | "needs_you" | "cancelled";
type Problem = { code: string; message: string };
export interface Run {
  id: string; status: "running" | "done" | "cancelled" | "failed"; started_at: string; finished_at: string | null; cancelling?: boolean; error: Problem | null;
  states: { state_id: string; name: string; step: Step; changes_left: number | null; error: Problem | null }[];
}
export interface Choice { id: string; label: string; hint?: string | null; needs?: "secret" | "reason" | null }
export interface Question {
  id: string; state_id: string; state_name: string; resource_id: string; resource_name: string; type: string;
  title: string; text: string; choices: Choice[]; suggested: string | null; secrets?: { id: string; name: string }[];
}
export interface Answer { choice: string; secret_id?: string; reason?: string }

const BASE = "/api/infra";
const enc = encodeURIComponent;

/** The accepted states that still have something to write. */
export const toWrite = (states: SplitState[]) => states.filter(s => s.accepted && (!s.code || s.code.not_yet + s.code.needs_you > 0));

/** The newest run, so a reload finds it again. */
export const useRun = () => useQuery({
  queryKey: ["infra", "codify"], queryFn: () => getJson<Run | null>(`${BASE}/codify`),
  refetchInterval: q => (q.state.data?.status === "running" ? 2_000 : 30_000),
});
export const useQuestions = (running: boolean) => useQuery({
  queryKey: ["infra", "questions"], queryFn: () => getJson<Question[]>(`${BASE}/questions`), refetchInterval: running ? 5_000 : 30_000,
});

/** Everything a run or an answer changes. */
export const CHANGED = ["codify", "questions", "split", "overview", "resource", "type", "environments"];
export function useChange<T>(send: (value: T) => Promise<unknown>) {
  const client = useQueryClient();
  return useMutation({ mutationFn: send, onSettled: () => Promise.all(CHANGED.map(k => client.invalidateQueries({ queryKey: ["infra", k] }))) });
}
export function useStartCode() {
  const client = useQueryClient();
  return useChange(async (state_ids: string[]) => {
    // In the cache at once, so the code screen never opens on the run before this one.
    client.setQueryData(["infra", "codify"], await postJson<Run>(`${BASE}/codify`, { state_ids }));
    location.hash = "#/infra/code";
  });
}
/** When a run ends, the counts, questions and statuses it changed are read again, whichever view is open. */
export function useRunEnd() {
  const client = useQueryClient();
  const run = useRun().data;
  const now = run === undefined ? undefined : `${run?.id} ${run?.status}`;
  const was = useRef(now);
  useEffect(() => {
    if (was.current !== undefined && was.current !== now && run?.status !== "running") {
      CHANGED.filter(k => k !== "codify").forEach(k => void client.invalidateQueries({ queryKey: ["infra", k] }));
    }
    was.current = now;
  }, [now, run?.status, client]);
}
export const cancelRun = (id: string) => postJson<unknown>(`${BASE}/codify/${enc(id)}/cancel`);
export const answerQuestion = (id: string, answer: Answer) => postJson<unknown>(`${BASE}/questions/${enc(id)}`, answer);
