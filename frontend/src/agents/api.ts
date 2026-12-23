import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson, postJson, deleteEmpty, HttpError, putJson, patchJson } from "../api/http";

export type ProgramId = "codex" | "opencode";
export interface Program { id: ProgramId; title: string; installed: boolean; version: string | null; connected: boolean }
export interface AgentSession { id: string; agent: string; name: string | null; number: number; position: number; started_at: string; attached: boolean; ended?: boolean }
/** A program the owner added: started as a command in a terminal, never run by OmniKrux itself. */
export interface CustomProgram { id: string; name: string; command: string; install: string }
export interface ProgramInput { name: string; command: string; install: string }
export interface AgentsStatus {
  shell: "ready" | "unreachable";
  owner: { name: string } | null;
  mine: boolean;
  unlocked: boolean;
  agents: Program[];
  sessions: AgentSession[];
  programs: CustomProgram[];
}

export const STATUS_KEY = ["agents", "status"] as const;

/** Where each program's maker explains the program and its terms. */
export const MAKER: Record<ProgramId, { page: string; name: string }> = {
  codex: { page: "https://developers.openai.com/codex", name: "OpenAI" },
  opencode: { page: "https://opencode.ai", name: "the OpenCode project" },
};

/** The server's state, read again every 5 s while the page is open (a session that ended by itself shows up); slowly while the window is closed. */
export function useStatus(idle = false) {
  return useQuery({ queryKey: STATUS_KEY, queryFn: ({ signal }) => getJson<AgentsStatus>("/api/agents/status", signal), refetchInterval: idle ? 30_000 : 5000, retry: false });
}

/** What the terminal tells a program when it starts (one text, kept by the server). */
export interface Told { text: string; begin: string; end: string; files: Record<string, string> }
export const useTold = (on: boolean) => useQuery({ queryKey: ["agents", "instructions"], enabled: on, staleTime: 60_000, retry: false, queryFn: ({ signal }) => getJson<Told>("/api/agents/instructions", signal) });

/** Every call that changes something, then the state is read again. */
export function useActions() {
  const qc = useQueryClient();
  const again = () => qc.invalidateQueries({ queryKey: STATUS_KEY });
  const done = async <T,>(p: Promise<T>) => { try { return await p; } finally { await again(); } };
  return {
    unlock: (password: string, code: string) => done(postJson<{ unlocked_until: string }>("/api/agents/unlock", { password, code })),
    claim: () => done(postJson<unknown>("/api/agents/claim")),
    takeOver: (confirm: string) => done(postJson<unknown>("/api/agents/take-over", { confirm })),
    install: (id: string) => done(postJson<{ session: string }>(`/api/agents/${id}/install`).then((r) => r.session)),
    start: (agent: string) => done(postJson<{ id: string }>("/api/agents/sessions", { agent }).then((r) => r.id)),
    rename: (id: string, name: string) => done(patchJson<unknown>(`/api/agents/sessions/${encodeURIComponent(id)}`, { name })),
    move: (id: string, position: number) => done(patchJson<unknown>(`/api/agents/sessions/${encodeURIComponent(id)}`, { position })),
    addProgram: (p: ProgramInput) => done(postJson<CustomProgram>("/api/agents/programs", p)),
    changeProgram: (id: string, p: ProgramInput) => done(putJson<CustomProgram>(`/api/agents/programs/${encodeURIComponent(id)}`, p)),
    removeProgram: (id: string) => done(deleteEmpty(`/api/agents/programs/${encodeURIComponent(id)}`)),
    end: (id: string) => done(deleteEmpty(`/api/agents/sessions/${encodeURIComponent(id)}`).catch((e) => { if (!(e instanceof HttpError && e.status === 404)) throw e; })), // 404: it already ended
    /**
     * Makes the person's own 90 day token and hands it to the server, which writes it into the program's settings.
     * The token is a local value here: never in state, a cache, a log or the page.
     */
    connect: (program: Program) => done((async () => {
      const made = await postJson<{ id?: string; token: string }>("/api/hub/my-tokens", { name: `${program.title} in the agent terminal`, expires_in_days: 90 });
      try {
        const out = await postJson<{ replaces?: string | null }>(`/api/agents/${program.id}/connect`, { token: made.token, token_id: made.id });
        // The new token is written: only now does the one this terminal made before it go (never a token the person made themself).
        if (out?.replaces) await deleteEmpty(`/api/hub/my-tokens/${encodeURIComponent(out.replaces)}`).catch(() => undefined);
      } catch (e) { // a token nothing holds would still count toward the person's limit of 10
        if (made.id) await deleteEmpty(`/api/hub/my-tokens/${encodeURIComponent(made.id)}`).catch(() => undefined);
        throw e;
      }
    })()),
  };
}

/** The server said the password is wanted again (locked after 12 hours). */
export const isLocked = (e: unknown) => e instanceof HttpError && e.code === "locked";
