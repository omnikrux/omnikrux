import type { QueryClient } from "@tanstack/react-query";
import { fail } from "./http";
import { ME_KEY } from "./session";
import { put } from "../features/shell/assistant";

/** What the last person left in this tab (cached answers, prepared changes, the open chat): the next one must not see it. */
export function forgetUser(client: QueryClient): void {
  client.removeQueries({ predicate: (q) => String(q.queryKey) !== String(ME_KEY) });
  put({ proposals: [], detail: null, hold: false });
  try { localStorage.removeItem("omnikrux.assistant.conversation"); } catch { /* no storage */ }
  window.dispatchEvent(new Event("omnikrux:forget")); // the chat store, if the assistant is loaded, empties itself
}

/** Signs out, then asks for me again so the gate shows the sign-in screen. */
export async function signOut(client: QueryClient): Promise<void> {
  const res = await fetch("/api/hub/signout", { method: "POST" });
  if (!res.ok) return fail(res);
  forgetUser(client);
  await client.invalidateQueries({ queryKey: ME_KEY });
}
