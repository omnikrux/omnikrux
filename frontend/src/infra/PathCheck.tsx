import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { failure } from "../api/http";
import { useSearch, usePath, type PathOut, type Resource } from "./api";
import { Meta, OpenLink, useReturnFocus } from "./DebugTabs";
import styles from "./Infra.module.css";

export type End = Pick<Resource, "id" | "name" | "kind" | "type" | "engine"> | "internet" | null;
/** The port a database of this engine listens on unless told otherwise. */
export const dbPort = (engine: string) => (/mysql|maria/i.test(engine) ? "3306" : /sql ?server|sqlserver/i.test(engine) ? "1433" : /oracle|autonomous/i.test(engine) ? "1521" : "5432");
const A_KINDS = ["vm", "lb"], B_KINDS = ["vm", "database", "lb"];
const VERDICT = { reachable: "Reachable", blocked: "Blocked", unsure: "Not sure" } as const;
const HOP = { allow: "Allowed", deny: "Denied", unsure: "Not sure" } as const;
const SIDE = { from: "Leaving A", to: "Entering B" } as const;
const arrows = (e: KeyboardEvent<HTMLDivElement>) => {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const items = [...e.currentTarget.querySelectorAll<HTMLElement>("input, ul button")];
  const to = items[items.indexOf(e.target as HTMLElement) + (e.key === "ArrowDown" ? 1 : -1)];
  if (to) { e.preventDefault(); to.focus(); }
};

/** The default ends for a resource: a database is the target, a VM or load balancer the source. */
export const endsFor = (r: Resource): { a: End; b: End } => (r.kind === "database" ? { a: null, b: r } : { a: r, b: null });

function Picker({ label, value, kinds, internet, onPick }: { label: string; value: End; kinds: string[]; internet?: boolean; onPick(e: End): void }) {
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  useEffect(() => { const t = setTimeout(() => setQ(text.trim()), 200); return () => clearTimeout(t); }, [text]);
  const search = useSearch(q, null, value === null && q.length >= 2);
  const hits = (search.data?.groups.flatMap(g => g.resources) ?? []).filter(r => kinds.includes(r.kind ?? "")).slice(0, 8);
  // The pressed control goes away with its list, so the focus has to be handed on.
  const picked = useRef(false), changing = useRef(false);
  const change = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (value && picked.current) change.current?.focus(); picked.current = false; }, [value]);
  const pick = (e: End) => { picked.current = true; onPick(e); };
  if (value) {
    return <div className={styles.pick}><span className={styles.hint}>{label}</span><span><b>{value === "internet" ? "The internet" : value.name}</b> <button ref={change} type="button" className={`${styles.link} ${styles.inline}`} aria-label={`Change ${label}`} onClick={() => { changing.current = true; onPick(null); }}>Change</button></span></div>;
  }
  return (
    <div className={styles.pick} onKeyDown={arrows}>
      <label>
        <span className={styles.hint}>{label}</span>
        <input type="text" autoFocus={changing.current} className={styles.field} value={text} autoComplete="off" spellCheck={false} placeholder="Search for a VM, database or load balancer" onChange={e => setText(e.target.value)} />
      </label>
      <ul className={styles.plain} aria-label={`${label} matches`}>
        {internet && <li><button type="button" className={styles.opt} onClick={() => pick("internet")}>Use the internet</button></li>}
        {hits.map(r => <li key={r.id}><button type="button" className={styles.opt} onClick={() => pick(r)}><b>{r.name}</b> <small>{r.native_id.split("/").pop()}{r.ips[0] ? `, ${r.ips[0]}` : ""}, {r.type}{r.region ? `, ${r.region}` : ""}, {r.account}</small></button></li>)}
      </ul>
      {q.length >= 2 && search.data && hits.length === 0 && <p className={styles.hint}>No VM, database or load balancer matches.</p>}
      {search.isError && <p className={styles.alert} data-tone="bad" role="alert"><span>{failure(search.error)}</span></p>}
    </div>
  );
}

/** "Can A reach B on port P": the verdict in one sentence, then each hop with the rule that allowed or blocked it. */
export default function PathCheck({ start, now, onClose, onOpen, onResult }: {
  start: { a: End; b: End }; now: Date; onClose(): void; onOpen(id: string): void; onResult(r: PathOut): void;
}) {
  useReturnFocus();
  const root = useRef<HTMLElement>(null);
  const [a, setA] = useState<End>(start.a);
  const [b, setB] = useState<End>(start.b);
  const [typed, setPort] = useState<string | null>(null);
  const database = !!b && b !== "internet" && b.kind === "database";
  const port = typed ?? (database ? dbPort(`${b.engine ?? ""} ${b.type}`) : "443");
  const [protocol, setProtocol] = useState<"tcp" | "udp">("tcp");
  const run = usePath();
  useEffect(() => { root.current?.focus(); }, []);
  const n = Number(port);
  const okPort = Number.isInteger(n) && n >= 1 && n <= 65535;
  const id = (e: End) => (e === "internet" ? "internet" : e!.id);
  const d = run.data;
  // An answer belongs to the question it was asked for.
  const { reset } = run;
  useEffect(() => reset(), [a, b, port, protocol, reset]);
  return (
    <aside ref={root} className={`${styles.panel} ${styles.pathPanel}`} role="dialog" aria-label="Check a path" tabIndex={-1} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className={styles.panelHead}><h2>Can A reach B?</h2><button type="button" className={`${styles.btn} ${styles.btnGhost}`} onClick={onClose}>Close</button></div>
      <div className={styles.panelBody}>
        <form className={styles.pathForm} onSubmit={e => { e.preventDefault(); if (a && b && okPort && !run.isPending) run.mutate({ a: id(a), b: id(b), port: n, protocol }, { onSuccess: onResult }); }}>
          <Picker label="From (A)" value={a} kinds={A_KINDS} internet onPick={setA} />
          <Picker label="To (B)" value={b} kinds={B_KINDS} onPick={setB} />
          <div className={styles.row}>
            <label><span className={styles.hint}>Port</span><input type="number" className={styles.field} min={1} max={65535} value={port} onChange={e => setPort(e.target.value)} aria-invalid={!okPort} /></label>
            <label><span className={styles.hint}>Protocol</span>
              <select className={styles.field} value={protocol} onChange={e => setProtocol(e.target.value as "tcp" | "udp")}><option value="tcp">TCP</option><option value="udp">UDP</option></select>
            </label>
            <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} aria-disabled={!a || !b || !okPort || run.isPending}>Check path</button>
          </div>
          {!okPort && <p className={styles.hint} role="alert">The port is a number from 1 to 65535.</p>}
          {(!a || !b) && <p className={styles.hint}>Choose {!a ? "From (A)" : "To (B)"} to check.</p>}
          {database && <p className={styles.hint}>PostgreSQL uses 5432, MySQL 3306, SQL Server 1433.</p>}
        </form>
        {run.isPending && <p className={styles.hint} role="status"><span className={styles.spin} aria-hidden="true" /> Reading the rules…</p>}
        {run.isError && <p className={styles.alert} data-tone="bad" role="alert"><span>{failure(run.error)}</span></p>}
        {d && (
          <section className={styles.sect} aria-label="Result">
            {d.verdict && <p className={styles.verdict}><span className={styles.badge} data-tone={d.verdict === "reachable" ? "ok" : d.verdict === "blocked" ? "bad" : "warn"}>{VERDICT[d.verdict]}</span> {d.sentence}</p>}
            <Meta d={d} now={now} />
            {d.reasons.length > 0 && <ul className={styles.reasons}>{d.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}
            {d.hops.length > 0 && (
              <ol className={styles.plain} aria-label="Hops">
                {d.hops.map((h, i) => (
                  <li key={i} className={styles.check}>
                    <span className={styles.badge} data-tone={h.verdict === "allow" ? "ok" : h.verdict === "deny" ? "bad" : "warn"}>{HOP[h.verdict]}</span>
                    <span><small className={styles.hint}>{h.side === "route" ? h.name : `${SIDE[h.side]}: ${h.name}`}</small><br />{h.text} <OpenLink id={h.resource_id} label={h.name} onOpen={onOpen} /></span>
                  </li>
                ))}
              </ol>
            )}
          </section>
        )}
      </div>
    </aside>
  );
}
