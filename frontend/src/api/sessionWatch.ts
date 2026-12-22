import type { QueryClient } from "@tanstack/react-query";
import { forgetUser } from "./signOut";
import { ME_KEY, type Me } from "./session";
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
    const url = String(args[0] instanceof Request ? args[0].url : args[0]);
    // Any 401 from our API means the session ended: ask who is signed in, the gate then shows sign-in and the same page comes back after.
    if (res.status === 401 && new URL(url, location.href).pathname.startsWith("/api/") && !url.includes("/api/hub/me")) refetchMe();
    else if (res.status === 401 || res.status === 403 || res.status === 503) res.clone().json().then((b) => { if (CODES.includes(b?.detail?.code)) refetchMe(); }, () => {});
    return res;
  }) as typeof window.fetch & { watched?: true };
  // A different person signed in on this tab (no sign-out in between): drop what the last one had.
  let who: string | undefined;
  client.getQueryCache().subscribe(({ query: q }) => {
    const id = String(q.queryKey) === String(ME_KEY) ? (q.state.data as Me | undefined)?.user?.id : undefined;
    if (id) { if (who && who !== id) forgetUser(client); who = id; }
  });
  wrapped.watched = true;
  window.fetch = wrapped;
}
