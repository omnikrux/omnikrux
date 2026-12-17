// "Across OmniKrux" loads on its own, only when a panel that shows it opens, so it stays out of
// the first download.
import { lazy, Suspense } from "react";
import type { Related } from "./AcrossPanel";

export type { Related };
const Panel = lazy(() => import("./AcrossPanel").then((m) => ({ default: m.Across })));

export function Across(props: { from: string; object: Related | null }) {
  return props.object === null ? null : <Suspense fallback={null}><Panel {...props} /></Suspense>;
}
