import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson, postJson, putJson } from "../api/http";

export interface Control { id: string; area: string; title: string; guidance: string; iso: string[]; soc2: string[] }
export interface Library {
  frameworks: {
    iso27001: { title: string; items: Record<string, string> };
    soc2: { title: string; categories: Record<string, string>; items: Record<string, { category: string; title: string }> };
  };
  areas: Record<string, string>;
  controls: Control[];
}

export type Fix =
  | { kind: "task" | "switch"; steps: string[] }
  | { kind: "apply"; steps: string[]; label: string; method: "PUT" | "POST"; path: string; body: unknown };
export interface Result {
  check: string; target: string | null; title: string; severity: "blocker" | "warning" | "task";
  status: "pass" | "fail" | "unread"; found: string; fix: Fix; controls: string[]; attest: boolean;
}
export interface Task { id: string; check: string; target: string | null; title: string; owner: string | null; due: string | null; created_at: string; created_by: string; done_at: string | null; done_by: string | null; note: string | null }
export interface Risk { id: string; check: string; target: string | null; title: string; reason: string; owner: string; expires: string; created_at: string; created_by: string; ended_at: string | null; ended_by: string | null; active: boolean }
export interface ScanRow { id: string; started_at: string; finished_at: string; started_by: string; unread: string | null; issues: number }
export interface Issue extends Result { task: Task | null; risk: Risk | null }
export interface Process {
  on: boolean | null; scan: ScanRow | null; open_blockers: number; issues: Issue[];
  passed: { check: string; title: string; found: string; controls: string[] }[]; tasks: Task[]; risks: Risk[]; scans: ScanRow[];
}
export interface Evidence extends ScanRow { facts: { unread?: string; settings?: { id: string; title: string; value: unknown }[]; checks?: { id: string; title: string; value: unknown }[] }; results: Result[] }

const PROCESS = ["compliance", "process"];
// The library ships with the app: it changes only with a new version.
export const useLibrary = () => useQuery({ queryKey: ["compliance", "controls"], queryFn: () => getJson<Library>("/api/compliance/controls"), staleTime: Infinity });
export const useProcess = () => useQuery({ queryKey: PROCESS, queryFn: () => getJson<Process>("/api/compliance/process") });
export const useEvidence = (id: string) => useQuery({ queryKey: ["compliance", "scan", id], queryFn: () => getJson<Evidence>(`/api/compliance/scans/${encodeURIComponent(id)}`), staleTime: Infinity });

/** A change, then the process read again (a scan answers with the whole process). */
export function useChange<T>(send: (body: T) => Promise<unknown>) {
  const client = useQueryClient();
  // onSettled: an apply whose change landed but whose scan failed still refreshes the view.
  return useMutation({ mutationFn: send, onSettled: (answer) => answer && typeof answer === "object" && "issues" in answer ? client.setQueryData(PROCESS, answer) : client.invalidateQueries({ queryKey: PROCESS }) });
}
export const runScan = () => postJson<Process>("/api/compliance/scans");
/** An apply fix calls the hub's own audited API as the signed-in person, then scans again. */
export const applyFix = async (fix: Extract<Fix, { kind: "apply" }>) => { await (fix.method === "PUT" ? putJson(fix.path, fix.body) : postJson(fix.path, fix.body)); return runScan(); };
/** Scans again, then asks the hub to turn compliance mode on for the signed-in Admin. */
export const turnOn = () => postJson<Process>("/api/compliance/on");
export const addTask = (body: { check: string; target: string | null; owner: string; due: string | null }) => postJson<Task>("/api/compliance/tasks", body);
export const attest = ({ id, note }: { id: string; note: string }) => postJson<Task>(`/api/compliance/tasks/${id}/attest`, { note });
export const acceptRisk = (body: { check: string; target: string | null; reason: string; owner: string; expires: string }) => postJson<Risk>("/api/compliance/risks", body);
export const endRisk = (id: string) => postJson<Risk>(`/api/compliance/risks/${id}/end`);
