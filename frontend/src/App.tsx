import { lazy, Suspense, useEffect, useLayoutEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Shell } from "./features/shell/Shell";
import { SignedIn, SignedInGrants, useMe } from "./api/session";

const Screens = lazy(() => import("./features/signin/Screens"));

const isInvite = () => location.hash.startsWith("#/invite/");

/** Decides what to show from who the hub says you are; the app itself is untouched. */
export function Gate() {
  const me = useMe();
  const d = me.data;
  // True while the address is an invite link, also one pasted into an open tab. A layout effect listens
  // before the shell's own listeners: on a typed address the shell's popstate handler writes the app's
  // address back, so an invite stops it there and keeps its address. A hash change fires popstate too;
  // hashchange is left to the sign-in screen.
  const [invite, setInvite] = useState(isInvite);
  useLayoutEffect(() => {
    const check = (e: Event) => { const on = isInvite(); if (on) e.stopImmediatePropagation(); setInvite(on); };
    addEventListener("popstate", check);
    return () => removeEventListener("popstate", check);
  }, []);
  // Not answered yet: wait. The hub can't be reached: the Shell already explains that itself.
  if (!d) return me.isPending ? null : <Shell />;
  // An invite link opens its own screen, even over a signed-in tab (it asks to sign out first).
  if (d.setup === "needed" || !d.user || d.grants.length === 0 || invite) return <Suspense><Screens me={d} /></Suspense>;
  return <SignedIn.Provider value={d.user}><SignedInGrants.Provider value={d.grants}><Shell /></SignedInGrants.Provider></SignedIn.Provider>;
}

export default function App() {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { refetchIntervalInBackground: false } } }));
  useEffect(() => void import("./api/sessionWatch").then((m) => m.installSessionWatch(client)), [client]);
  return <QueryClientProvider client={client}><Gate /></QueryClientProvider>;
}
