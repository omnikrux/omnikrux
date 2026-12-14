import { useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson, postJson } from "../../api/http";
import { useCan } from "../../api/useCan";
import { useEnvironments } from "../build/api";
import type { SplitState } from "./split";

export type Step = "waiting" | "writing" | "polishing" | "planning" | "importing" | "done" | "needs_you" | "failed" | "cancelled";
export interface Run {
  id: string; status: "running" | "done" | "cancelled"; cancel: boolean; created_at: string; finished_at: string | null;
  states: {
    state_id: string; name: string; step: Step; changes_left: number | null; message: string | null;
    environment_id?: string | null; log?: string | null; started_at?: string; in_code?: number; exceptions?: number; needs_you?: number; gone?: number;
  }[];
}
export interface Choice { id: string; label: string; needs: "secret" | "reason" | null }
export interface Question {
  id: string; state_id: string; resource_id: string; name: string | null; type: string | null; kind: string;
  region?: string | null; cluster?: string | null; label: string; message: string; choices: Choice[]; suggested: string | null; secrets: { id: string; name: string }[];
}
export interface Answer { choice: string; secret_id?: string; reason?: string; new_secret?: { name: string; value: string } }
export interface Answered extends Question {
  answer: { choice: string; label: string; secret_id: string | null; secret_name: string | null; reason: string | null };
  answered_at: string; changeable: boolean; write_again: boolean;
}
export interface ManyResult { answered: string[]; failed: { id: string; code: string | null; message: string | null }[] }

const BASE = "/api/infra";
const enc = encodeURIComponent;

/** The accepted states the server will write: one built from definitions in Build would refuse them all. */
export function useWritable(states: SplitState[]) {
  const environments = useEnvironments().data?.environments ?? [];
  const byHand = new Set(environments.filter(e => e.definitions?.length).map(e => e.id));
  // Members already in code, or waiting on an answer, are not planned again: a state with nothing else left is not counted.
  const left = (s: SplitState) => { const e = environments.find(x => x.id === s.environment_id); return s.count - (e?.resource_count ?? 0) - (e?.needs_you ?? 0); };
  return states.filter(s => s.accepted && s.count > 0 && !byHand.has(s.environment_id ?? "") && left(s) > 0);
}

/** The newest run, so a reload finds it again. */
export const useRun = () => useQuery({
  queryKey: ["infra", "codify"], queryFn: () => getJson<{ run: Run | null }>(`${BASE}/codify`).then(r => r.run), enabled: useCan("infra", "viewer"),
  refetchInterval: q => (q.state.data?.status === "running" ? 2_000 : 30_000),
});
export const useQuestions = (running: boolean) => useQuery({
  queryKey: ["infra", "questions"], queryFn: () => getJson<Question[]>(`${BASE}/questions`), refetchInterval: running ? 5_000 : 30_000, enabled: useCan("infra", "viewer"),
});

/** Everything a run or an answer changes. */
export const CHANGED = ["codify", "questions", "split", "overview", "resource", "type", "environments"];
export function useChange<T>(send: (value: T) => Promise<unknown>) {
  const client = useQueryClient();
  return useMutation({ mutationFn: send, onSettled: () => Promise.all(CHANGED.map(k => client.invalidateQueries({ queryKey: ["infra", k] }))) });
}
/** Starts a run and opens it. */
function useOpenRun<T>(send: (value: T) => Promise<Run>) {
  const client = useQueryClient();
  return useChange(async (value: T) => {
    // In the cache at once, so the code screen never opens on the run before this one.
    client.setQueryData(["infra", "codify"], await send(value));
    location.hash = "#/infra/code";
  });
}
export const useStartCode = () => useOpenRun((state_ids: string[]) => postJson<Run>(`${BASE}/codify`, { state_ids }));
/** What was just adopted, tied to the run that writes it so it is never shown next to another. */
export interface Adopted { run: string; resource: string; state_id: string; state: string }
export const useAdopted = () => useQuery<Adopted | null>({ queryKey: ["infra", "adopted"], queryFn: () => null, enabled: false }).data;
export function useAdopt(resource_id: string, resource: string) {
  const client = useQueryClient();
  return useOpenRun(async (state: { id: string; name: string }) => {
    const run = await postJson<Run>(`${BASE}/codify/adopt`, { resource_id, state_id: state.id });
    client.setQueryData(["infra", "adopted"], { run: run.id, resource, state_id: state.id, state: state.name });
    return run;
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
      // The run too: an answer given while it went starts the next one on its own.
      CHANGED.forEach(k => void client.invalidateQueries({ queryKey: ["infra", k] }));
    }
    was.current = now;
  }, [now, run?.status, client]);
}
export const cancelRun = (id: string) => postJson<unknown>(`${BASE}/codify/${enc(id)}/cancel`);
export const answerQuestion = (id: string, answer: Answer) => postJson<unknown>(`${BASE}/questions/${enc(id)}`, answer);
export const answerMany = (question_ids: string[], answer: Answer) => postJson<ManyResult>(`${BASE}/questions-many`, { question_ids, answer });
/** The name a hand-typed secret was stored under, from the answered list. */
export const storedSecretName = (id: string) => getJson<Answered[]>(`${BASE}/questions-answered`).then(l => l.find(a => a.id === id)?.answer.secret_name ?? null).catch(() => null);
export const changeAnswer = (id: string, answer: Answer) => postJson<unknown>(`${BASE}/questions/${enc(id)}/change`, answer);
export const useAnswered = () => useQuery({ queryKey: ["infra", "questions", "answered"], queryFn: () => getJson<Answered[]>(`${BASE}/questions-answered`), enabled: useCan("infra", "viewer") });
