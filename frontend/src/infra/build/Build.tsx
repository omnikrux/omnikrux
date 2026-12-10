import type { Overview } from "../api";
import { useEnvironments } from "./api";
import Editor from "./Editor";
import Environments from "./Environments";

export const buildHash = (hash: string) => /^#\/infra\/build(\/|$)/.test(hash);

/** `#/infra/build` lists the environments, `#/infra/build/<id>` edits one, `?plan=<id>` opens it on that plan. */
export default function Build({ hash, o }: { hash: string; o: Overview }) {
  const [raw, query] = (hash.split("/")[3] ?? "").split("?");
  let id: string | null = null;
  try { id = raw ? decodeURIComponent(raw) : null; } catch { /* a broken link shows the list */ }
  return id ? <One key={hash} id={id} plan={new URLSearchParams(query).get("plan")} o={o} /> : <Environments o={o} />;
}

function One({ id, plan, o }: { id: string; plan: string | null; o: Overview }) {
  const list = useEnvironments();
  return <Editor id={id} plan={plan} accounts={o.accounts} environments={list.data?.environments ?? []} />;
}
