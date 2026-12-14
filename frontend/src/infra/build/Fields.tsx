import { show } from "./model";
import type { Change } from "./api";

type Field = Change["fields"][number];
// An empty map or list on both sides says nothing: it is the container of the values listed beside it.
const empty = (v: unknown) => v === null || v === undefined || typeof v === "object" && Object.keys(v as object).length === 0;
const set = (f: Field) => !empty(f.before) || !empty(f.after);
/** Noise: provider copies of the tags, and values nobody set or knows yet. A real value being taken away is not noise. */
const quiet = (f: Field) => /(^|\.)tags_all(\.|$)/.test(f.name) || show(f.after) === "(known after apply)" || show(f.after) === "nothing" && show(f.before) === "nothing";
const shortName = (name: string) => name.replace(/^(aws|azurerm|google|oci|hcloud|digitalocean|cloudflare)_[a-z0-9_]+\.[^.]+\./, "");

const text = (f: Field, changing?: boolean) => (empty(f.before) ? `${changing ? "added " : ""}${show(f.after)}` : empty(f.after) ? `${show(f.before)} to nothing` : `${show(f.before)} to ${show(f.after)}`);

/** One plain line for a resource's values: how many it sets, or what differs. */
function summary(fields: Field[], action: string) {
  const names = [...new Set(fields.filter(f => !quiet(f)).map(f => shortName(f.name).split(/[.[]/)[0].replace(/_/g, " ")))];
  if (!names.length) return "Values";
  if (action === "create") return `Sets ${names.length} ${names.length === 1 ? "value" : "values"}`;
  const listed = names.length > 3 ? `${names.slice(0, 3).join(", ")} and ${names.length - 3} more` : names.join(", ").replace(/, ([^,]*)$/, " and $1");
  return `${action === "import" ? "Differs in" : "Changes"} ${listed}`;
}

/**
 * The values a change sets or takes away, with the noise folded under "More values". With an `action`
 * the values are folded under one plain line, except what is being taken away.
 */
export function Fields({ fields, short, destroyed, action }: { fields: Field[]; short?: boolean; destroyed?: boolean; action?: string }) {
  const changing = !!action && action !== "create";
  const line = (f: Field) => <small key={f.name}>{short ? shortName(f.name) : f.name}: {text(f, changing)}</small>;
  const listed = fields.filter(set);
  // A destroyed resource loses every attribute: the row says so, and the list of them is not news.
  const fold = (f: Field) => destroyed || quiet(f);
  const more = listed.filter(fold);
  const lost = (f: Field) => !fold(f) && empty(f.after);
  const rest = listed.filter(f => !fold(f) && !(action && lost(f)));
  const folded = <>{rest.map(line)}{more.length > 0 && <details><summary>More values</summary>{more.map(line)}</details>}</>;
  if (!action || destroyed) return folded;
  return (
    <>
      {listed.filter(lost).map(line)}
      {rest.length + more.length > 0 && <details><summary>{summary(listed, action)}</summary>{folded}</details>}
    </>
  );
}
