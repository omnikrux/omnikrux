import type { QueryClient } from "@tanstack/react-query";
import { ME_KEY } from "./session";
import { SESSION_CLOSED } from "./ws";

const CODES = ["signed_out", "setup_needed", "no_access"];

/** Wraps window.fetch once: a hub answer that says the session changed asks for me again. The response is passed on untouched. */
export function installSessionWatch(client: QueryClient): void {
  const refetchMe = () => void client.invalidateQueries({ queryKey: ME_KEY });
  // The sockets (useWatch) say when the hub closed one because the session changed.
  window.addEventListener(SESSION_CLOSED, refetchMe);
  const current = window.fetch as typeof window.fetch & { watched?: true };
  if (current.watched) return;
  const wrapped = (async (...args: Parameters<typeof fetch>) => {
    const res = await current(...args);
    if (res.status === 401 || res.status === 403 || res.status === 503) res.clone().json().then((b) => { if (CODES.includes(b?.detail?.code)) refetchMe(); }, () => {});
    return res;
  }) as typeof window.fetch & { watched?: true };
  wrapped.watched = true;
  window.fetch = wrapped;
}
