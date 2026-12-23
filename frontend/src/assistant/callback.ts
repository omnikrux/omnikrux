/** What OpenAI sent back to the Settings page, taken out of the address bar the moment the app loads. */
export interface SignInBack { code?: string; state: string; client_id?: string; error?: string }

let held: SignInBack | null = null;
const m = /^#\/settings\/assistant\?(.*)$/.exec(location.hash);
if (m) {
  const q = new URLSearchParams(m[1]), state = q.get("state");
  // The code and state must not stay in the history, the address bar or a copied link.
  history.replaceState(null, "", `${location.pathname}#/settings/assistant`);
  if (state) held = { state, code: q.get("code") ?? undefined, client_id: q.get("client_id") ?? undefined, error: q.get("error") ?? undefined };
}

/** Hands the values over once; a second call gets nothing. */
export function takeSignIn(): SignInBack | null { const v = held; held = null; return v; }
