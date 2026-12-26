import { useQuery } from "@tanstack/react-query";
import { getJson, HttpError } from "../api/http";
import type { Proposal } from "../features/shell/assistant";

export interface ModelInfo { id: string; tools: "native" | "prompted" | "none"; context: number | null; found_tools: string; found_context: number | null; overridden: boolean; pictures?: boolean | null; price_in?: number | null; price_out?: number | null }
export interface Usage { used: number; cap: number | null; level: string }
export interface Prov {
  id: string; kind: string; name: string; base_url: string; scope: "team" | "personal"; owner: string | null; roles: string[] | null;
  has_key: boolean; key_last4: string; local: boolean; on_network: boolean; reach?: "machine" | "network" | "remote"; data_allow: string[];
  mail_consent: { by: string; at: string } | null; cap_tokens: number | null; cap_per: "everyone" | "person"; enabled: boolean;
  checked_at: string | null; check_error: string | null; models: ModelInfo[]; usage: Usage | null;
}
export interface Providers { personal_keys: boolean; providers: Prov[] }
/** A prepared change as the server sends it (draft_out). */
export interface Draft extends Proposal {
  target?: Record<string, unknown> | null; args: Record<string, unknown>; diff?: { before: string; after: string } | string | null;
  summary?: string[] | string | null; warnings?: string[] | null; destructive: boolean; production: boolean; confirm: string | null;
  prepared_after: { source: string; at: string }[]; conversation_id: string | null; created_at: string; expires_at: string;
  cluster?: { id: string; name: string; provider: string; environment: string } | null; object_kind?: string | null;
  before?: unknown; after?: unknown; changes?: { path: string; before: unknown; after: unknown }[] | null;
  /** The pack's dry run and write route (`{places}` still in them); null for Kubernetes and for drafts that cannot be applied. */
  route?: { plan: string; method: "POST" | "PUT" | "PATCH" | "DELETE"; path: string } | null;
  /** The one sentence the assistant does next once this is applied. */
  then?: string | null; affects?: unknown;
}
export interface Said { id?: number; files?: Stored[]; role: "user" | "assistant" | "applied"; text: string; meta?: { next?: string; app?: string; kind?: string; made?: { id?: string; name?: string } | null; sources?: { source: string; at: string }[]; tools?: string[]; model?: string; stopped?: boolean; error?: string | null; draft?: string }; at?: string }
export interface Stored { id: string; name: string; type: string; size: number }
export interface Room { percent: number; tokens: number; context: number | null }
export interface Conversation { id: string; title: string; created_at: string; updated_at: string; answered?: boolean; favourite?: boolean; folder?: string | null; archived?: boolean; uses_apps?: boolean }
export interface Opened extends Conversation { messages: Said[]; summary_upto: number | null; room: Room }
/** A file as the box holds it before it is sent: the bytes in base64. */
export interface Att { name: string; type: string; size: number; data: string }

export const useProviders = () => useQuery({ queryKey: ["assistant", "providers"], queryFn: ({ signal }) => getJson<Providers>("/api/assistant/providers", signal), retry: false });
export const useConversations = (q = "") => useQuery({ queryKey: ["assistant", "conversations", q], queryFn: ({ signal }) => getJson<Conversation[]>(`/api/assistant/conversations${q ? `?q=${encodeURIComponent(q)}` : ""}`, signal), retry: false });
export const modelId = (p: Prov, m: ModelInfo) => `${p.id}/${m.id}`;
export const tokens = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n);

export type TurnEvent =
  | { event: "text"; data: { text: string } }
  | { event: "tool"; data: { name: string; read_from: string; at: string; not_prepared?: string; link?: string; failed?: boolean } }
  | { event: "proposal"; data: Draft }
  | { event: "usage"; data: { tokens: number; estimated: boolean; used: number; cap: number | null; level: string } }
  | { event: "error"; data: { message: string; action?: "usage" | "signin" | "retry" | null } }
  | { event: "done"; data: { conversation_id: string | null; tools: number | string; stopped?: boolean; apps?: string[]; message_id?: number; user_message_id?: number; room?: Room; notes?: string[] } };

/** Reads the answer as it arrives. The server sends `event:` and `data:` lines, a blank line apart. */
export async function* streamTurn(body: unknown, signal: AbortSignal): AsyncGenerator<TurnEvent | { event: "id"; data: string }> {
  const res = await fetch("/api/assistant/turns", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal });
  if (!res.ok || !res.body) {
    let words = `The OmniKrux assistant did not answer (${res.status}).`;
    let code: string | undefined;
    try { const j = await res.json(); words = j?.detail?.message ?? (typeof j?.detail === "string" ? j.detail : words); code = j?.detail?.code; } catch { /* not JSON */ }
    throw new HttpError(res.status, words, code);
  }
  const id = res.headers.get("X-Conversation-Id");
  if (id) yield { event: "id", data: id };
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    for (let at = buf.indexOf("\n\n"); at >= 0; at = buf.indexOf("\n\n")) {
      const block = buf.slice(0, at); buf = buf.slice(at + 2);
      // Split by line, not by a regexp: U+2028 inside a data line is not a line end here.
      const lines = block.split("\n"), ev = lines.find(l => l.startsWith("event: "))?.slice(7);
      const data = lines.filter(l => l.startsWith("data: ")).map(l => l.slice(6)).join("\n");
      if (!ev || !data) continue; // a keepalive comment
      try { yield { event: ev, data: JSON.parse(data) } as TurnEvent; } catch { yield { event: "error", data: { message: "Part of the answer could not be read." } }; }
    }
  }
}

/** The plan's one-line reasons, whether the app sent a list or a single line. */
export const why = (d: Draft): string[] => { const s = d.summary; const l = Array.isArray(s) ? s : s ? [s] : []; return l.length ? l : [d.title]; };
