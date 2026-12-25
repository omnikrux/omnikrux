import type { Gap } from "../design/Coverage";
import { SEVERITIES, type Severity } from "./model";
import { useInstalled } from "../features/shell/installedApps";
import s from "./Secops.module.css";
export const SOURCES = ["Code", "Clusters", "Identity", "Exposure", "Images"] as const;
export type Source = (typeof SOURCES)[number];
export type Setup = Record<Source, boolean>;
export type SourceState = "read" | "partly read" | "not read" | "not set up";
export type SourceChip = { name: Source; state: SourceState; href: string };

const PAGE: Record<Source, string> = { Code: "#/secops/repos", Clusters: "#/secops/clusters", Identity: "#/secops/identity", Exposure: "#/secops/exposure", Images: "#/secops/images" };
const sourceOf = (g: Gap): Source => SOURCES.find(n => g.href?.endsWith(`/${n.toLowerCase()}`)) ?? "Code"; // repos and connections are both Code

/** One state per source. Read only when it is set up and no gap names it; not read only when no place of it was read (`read` names the sources with one). */
export function sourceChips(setup: Setup, gaps: Gap[], read: string[] = []): SourceChip[] {
  return SOURCES.map(name => {
    const mine = gaps.filter(g => sourceOf(g) === name);
    const state: SourceState = !setup[name] ? "not set up" : mine.some(g => g.kind !== "partly") && !read.includes(name) ? "not read" : mine.length ? "partly read" : "read";
    return { name, state, href: PAGE[name] };
  });
}

/** The words next to a count: only what makes it unsure. "Not set up" stands in the chips and in the prompt. */
const note = (chips: SourceChip[]) => {
  const n = (st: SourceState) => chips.filter(c => c.state === st).length;
  return [[n("not read"), "not read"], [n("partly read"), "partly read"]]
    .filter(([c]) => c).map(([c, w], i) => `${c}${i ? "" : c === 1 ? " source" : " sources"} ${w}`).join(", ");
};

const LABEL: Partial<Record<Severity, string>> = { critical: "Critical", high: "High", medium: "Medium" };

/** Three counts, each opening Findings with that severity, and the sources they rest on. */
export function Strip({ findings, truncated, chips }: { findings?: { severity: Severity }[]; truncated?: boolean; chips?: SourceChip[] }) {
  const none = !!chips && chips.every(c => c.state === "not set up");
  const why = chips ? note(chips) : "";
  return (
    <div className={s.strip}>
      {SEVERITIES.filter(k => LABEL[k]).map(k => {
        const n = findings?.filter(f => f.severity === k).length;
        return (
          <a key={k} className={s.tile} href={`#/secops/findings?severity=${k}`} data-sev={k} aria-busy={findings ? undefined : true}>
            <span className={s.tl}><i />{LABEL[k]}</span>
            <b className={s.tn} data-none={none || undefined}>{none ? "Not set up" : n === undefined ? "..." : `${n}${truncated ? "+" : ""}`}</b>
            <span className={s.tnote}>{none ? "Nothing is connected to read." : why || (chips ? "" : "Checking sources")}</span>
          </a>
        );
      })}
      <div className={s.tile} role="group" aria-label="Sources">
        <span className={s.tl}>Sources</span>
        {chips ? (
          <span className={s.chips}>
            {chips.map(c => <a key={c.name} href={c.href} className={s.chip} data-state={c.state}>{c.name} <small>{c.state}</small></a>)}
          </span>
        ) : <span className={s.tnote} role="status">Reading sources...</span>}
      </div>
    </div>
  );
}

const MOST_LINES = 4;
const KINDS: Record<string, string> = { unreachable: "unreachable", failed: "could not be read", never: "not read yet", partly: "partly read" };

/** Why a source is not whole, one line per place and reason, naming the sources it touches. The chips above are the count. */
export function Reasons({ gaps }: { gaps: Gap[] }) {
  const rows = new Map<string, { place: string; why: string; href?: string; areas: Source[] }>();
  for (const g of gaps) {
    const place = /^(?:Identity|Exposure|Images), (.*)$/.exec(g.name)?.[1] ?? g.name, why = g.why || KINDS[g.kind], key = `${place}|${why}`;
    const r = rows.get(key) ?? { place, why: why.replace(/\.$/, "").replace(`${place}: `, ""), href: g.href, areas: [] };
    const a = sourceOf(g);
    if (!r.areas.includes(a)) r.areas.push(a);
    rows.set(key, r);
  }
  const list = [...rows.values()], line = (r: (typeof list)[number], i: number) => (
    <li key={i}>{r.href ? <a href={r.href}>{r.place}</a> : <b>{r.place}</b>}<span>: {r.why} ({r.areas.join(", ")})</span></li>
  );
  if (!list.length) return null;
  return (
    <div className={s.reasons}>
      <ul>{list.slice(0, MOST_LINES).map(line)}</ul>
      {list.length > MOST_LINES && <details><summary>{list.length - MOST_LINES} more</summary><ul>{list.slice(MOST_LINES).map(line)}</ul></details>}
    </div>
  );
}

/** At most one prompt: the first thing that is not set up, code platforms first. */
export function SetupPrompt({ chips, admin }: { chips: SourceChip[]; admin: boolean }) {
  const kube = useInstalled().has("kubernetes");
  // Without the Kubernetes app, Clusters is not a step: the prompt goes on to the next one.
  const c = chips.find(x => x.state === "not set up" && (kube || x.name !== "Clusters"));
  if (!c) return null;
  const code = c.name === "Code";
  return (
    <div className={`${s.box} ${s.dashed} ${s.prompt}`}>
      <span className="okx-badge">Not set up</span>
      <p>{code ? "No code platform connected. Connect GitHub, GitLab or Azure DevOps to read pipelines and Dockerfiles." : `${c.name} is not set up. Open it to see what it needs.`}</p>
      {code && !admin ? <span className={s.tiny}>An admin connects the platforms.</span> : <a className="okx-btn okx-btn--sm" href={code ? "#/secops/connections" : c.href}>{code ? "Connect" : "Open"}</a>}
    </div>
  );
}
