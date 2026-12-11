import { lazy, Suspense, useEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Shell } from "./features/shell/Shell";
import { SignedIn, SignedInGrants, useMe } from "./api/session";

const Screens = lazy(() => import("./features/signin/Screens"));

/** Decides what to show from who the hub says you are; the app itself is untouched. */
export function Gate() {
  const me = useMe();
  const d = me.data;
  // Not answered yet: wait. The hub can't be reached: the Shell already explains that itself.
  if (!d) return me.isPending ? null : <Shell />;
  if (d.setup === "needed" || !d.user || d.grants.length === 0) return <Suspense><Screens me={d} /></Suspense>;
  return <SignedIn.Provider value={d.user}><SignedInGrants.Provider value={d.grants}><Shell /></SignedInGrants.Provider></SignedIn.Provider>;
}

export default function App() {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { refetchIntervalInBackground: false } } }));
  useEffect(() => void import("./api/sessionWatch").then((m) => m.installSessionWatch(client)), [client]);
  return <QueryClientProvider client={client}><Gate /></QueryClientProvider>;
}
