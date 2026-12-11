import { show } from "./model";
import type { Change } from "./api";

type Field = Change["fields"][number];
const set = (f: Field) => f.before !== null && f.before !== undefined || f.after !== null && f.after !== undefined;
/** Noise: provider copies of the tags, and values nobody set or knows yet. A real value being taken away is not noise. */
const quiet = (f: Field) => /(^|\.)tags_all(\.|$)/.test(f.name) || show(f.after) === "(known after apply)" || show(f.after) === "nothing" && show(f.before) === "nothing";
const shortName = (name: string) => name.replace(/^(aws|azurerm|google|oci|hcloud|digitalocean|cloudflare)_[a-z0-9_]+\.[^.]+\./, "");

const text = (f: Field) => (f.before === null ? show(f.after) : f.after === null ? `${show(f.before)} to nothing` : `${show(f.before)} to ${show(f.after)}`);

/** The values a change sets or takes away, with the noise folded under "More values". */
export function Fields({ fields, short, destroyed }: { fields: Field[]; short?: boolean; destroyed?: boolean }) {
  const line = (f: Field) => <small key={f.name}>{short ? shortName(f.name) : f.name}: {text(f)}</small>;
  const listed = fields.filter(set);
  // A destroyed resource loses every attribute: the row says so, and the list of them is not news.
  const fold = (f: Field) => destroyed || quiet(f);
  const more = listed.filter(fold);
  return (
    <>
      {listed.filter(f => !fold(f)).map(line)}
      {more.length > 0 && <details><summary>More values</summary>{more.map(line)}</details>}
    </>
  );
}
