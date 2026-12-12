import type { Overview } from "../api";
import { useEnvironments } from "./api";
import { lazy, Suspense } from "react";
import Editor from "./Editor";
import Environments from "./Environments";

const Templates = lazy(() => import("./Templates"));

export const buildHash = (hash: string) => /^#\/infra\/build(\/|$)/.test(hash);

/** `#/infra/build` lists the environments, `#/infra/build/<id>` edits one, `?plan=<id>` opens it on that plan. */
export default function Build({ hash, o, onResource }: { hash: string; o: Overview; onResource(id: string): void }) {
  const [raw, query] = (hash.split("/")[3] ?? "").split("?");
  let id: string | null = null;
  try { id = raw ? decodeURIComponent(raw) : null; } catch { /* a broken link shows the list */ }
  if (id === "templates") return <Suspense fallback={null}><Templates o={o} /></Suspense>;
  return id ? <One key={hash} id={id} plan={new URLSearchParams(query).get("plan")} o={o} onResource={onResource} /> : <Environments o={o} />;
}

function One({ id, plan, o, onResource }: { id: string; plan: string | null; o: Overview; onResource(id: string): void }) {
  const list = useEnvironments();
  return <Editor id={id} plan={plan} accounts={o.accounts} environments={list.data?.environments ?? []} onResource={onResource} />;
}
