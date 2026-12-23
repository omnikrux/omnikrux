import { Fragment } from "react";
import { ago, daysLeft, providerOf, PROVIDERS, shortDay, type Account, type Attention as Row, type Overview, type Provider } from "./api";
import { useCosts, useEnvironments } from "./build/api";
import { about, CostNote } from "./build/Cost";
import { useCan } from "../api/useCan";
import { useCoverage } from "./discovery/api";
import styles from "./Infra.module.css";

export function Mark({ provider }: { provider: Provider }) {
  const p = providerOf(provider);
  return <span className={styles.pv} data-p={provider} title={p.label} aria-label={p.label}>{p.mark}</span>;
}

export const Lock = () => <svg className={styles.lock} viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 018 0v3" /></svg>;
/** A search value, quoted when it holds a space or a quote. */
const val = (v: string) => (/[\s"'\\]/.test(v) ? `"${v.replace(/["\\]/g, "\\$&")}"` : v);
const envLabel = (e: string) => (e === "none" ? "no env tag" : e);
const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

export function Grid({ o, syncing, onSearch, onCanvas }: { o: Overview; syncing: boolean; onSearch(q: string): void; onCanvas(service: string, env: string): void }) {
  const { environments, protected: locked, services } = o.grid;
  const empty = services.length === 0 && o.not_grouped.resources === 0;
  const costs = useCosts().data?.environments ?? [];
  const priced = costs.filter(c => c.monthly_usd !== null && services.some(s => s.name === c.service && s.cells[c.name]));
  const marks = new Set(o.accounts.map(a => a.provider)).size > 1;
  const split = new Set(services.flatMap(s => Object.values(s.cells).flatMap(c => c.regions.map(r => r[0])))).size > 1;
  return (
    <section className={`${styles.island} ${styles.tile} ${styles.svc}`} aria-labelledby="infra-grid">
      <h2 id="infra-grid">Services and environments <small>{plural(o.totals.services, "service")}, {plural(o.totals.environments, "environment")}, suggested from tags</small></h2>
      {empty ? <p className={styles.hint}>{syncing ? "This fills in as each account finishes syncing." : o.accounts.length > 0 && o.accounts.every(a => a.state === "failed" || a.state === "never") ? "Nothing has been read yet, so this is not a finding that the account is empty." : "No resources found yet."}</p> : (
        <div className={styles.scrollX}>
          <div className={styles.mx} style={{ gridTemplateColumns: `minmax(108px, 140px) repeat(${environments.length}, minmax(100px, 1fr))` }}>
            <span className={styles.sn} />
            {environments.map(e => <span key={e} className={styles.hd}>{envLabel(e)}{locked.includes(e) && <><Lock /><span className={styles.sr}>, protected</span></>}</span>)}
            {services.map(s => (
              <Fragment key={s.name}>
                <div className={styles.sn}><b>{s.name}</b>{s.team && <small title="team tag">{s.team}</small>}</div>
                {environments.map(e => {
                  const c = s.cells[e];
                  if (!c) return <div key={e} className={`${styles.envc} ${styles.no}`} aria-hidden="true" />;
                  const regions = split ? c.regions.slice(0, 3).map(([r, n]) => `${r} ${n}`) : [];
                  if (split && c.regions.length > 3) regions.push(`${c.regions.length - 3} more regions`);
                  const cost = costs.find(x => x.service === s.name && x.name === e);
                  const month = cost && about(cost);
                  const left = month && cost.monthly_usd !== null && cost.unpriced > 0 ? `, ${cost.unpriced} left out` : "";
                  return (
                    <div key={e} className={styles.envw}>
                    <button type="button" className={styles.envc} onClick={() => onSearch(`service:${val(s.name)} env:${val(e)}`)}
                      aria-label={`${s.name}, ${envLabel(e)}${locked.includes(e) ? ", protected" : ""}: ${[plural(c.resources, "resource"), ...regions, ...(month ? [month + left] : [])].join(", ")}${c.current ? "" : ", not current"}`}>
                      <span className={styles.a}>
                        <i className={styles.dot} data-tone={c.current ? "ok" : "warn"} />
                        {marks && c.providers.map(p => <Mark key={p} provider={p} />)}
                        <small>{plural(c.resources, "resource")}{c.current ? "" : ", not current"}</small>
                      </span>
                      {regions.map(r => <span key={r} className={styles.region}>{r}</span>)}
                      {month && <span>{month}{left}</span>}
                    </button>
                      <button type="button" className={styles.cvOpen} aria-label={`Canvas for ${s.name}, ${envLabel(e)}`} onClick={() => onCanvas(s.name, e)}>Canvas</button>
                    </div>
                  );
                })}
              </Fragment>
            ))}
            {o.not_grouped.resources > 0 && (
              <>
                <div className={styles.sn}><b>Not in a service</b><small>no service tag</small></div>
                <button type="button" className={`${styles.envc} ${styles.wide}`} style={{ gridColumn: `2 / ${environments.length + 2}` }} onClick={() => onSearch("service:none")}>
                  {plural(o.not_grouped.resources, "resource")} across {plural(o.not_grouped.providers, "cloud")}
                </button>
              </>
            )}
          </div>
        </div>
      )}
      {priced.length > 0 && <p className={styles.hint}><CostNote listedAt={priced.map(c => c.listed_at).filter(Boolean).sort()[0] ?? null} /></p>}
    </section>
  );
}

/** One word for each state: syncing, not synced yet, last try failed, updated. */
function statusText(a: Account, syncing: boolean, now: Date) {
  const phase = a.phase ?? "starting";
  if (syncing) return a.error ? `Syncing again, the last try failed: ${phase}` : `Syncing: ${phase}`;
  if (a.state === "failed") return a.updated_at ? `Last try failed. Last good sync ${ago(a.updated_at, now)}` : "Not synced yet, the last try failed";
  if (a.state === "never" || !a.updated_at) return "Not synced yet";
  return `Updated ${ago(a.updated_at, now)}${a.current ? "" : ", not current"}`;
}

function AccountRow({ a, now, busy, onRefresh }: { a: Account; now: Date; busy: boolean; onRefresh(id: string): void }) {
  const syncing = a.state === "syncing";
  const operator = useCan("infra", "operator");
  const missed = useCoverage("").data?.accounts.find(c => c.id === a.id)?.services?.filter(x => x.status === "failed" || x.status === "denied").length ?? 0;
  return (
    <li className={styles.acct}>
      <div className={styles.acctTop}>
        <span><b>{a.name}</b> <small className={styles.hint}>{plural(a.resources, "resource")}</small></span>
        {operator && <button type="button" className={`${styles.btn} ${styles.btnSm}`} disabled={syncing || busy} aria-label={`Refresh ${a.name}`} onClick={() => onRefresh(a.id)}>{syncing ? "Syncing" : "Refresh"}</button>}
      </div>
      <small className={styles.hint} data-tone={a.current && !(missed > 0 && !syncing) ? undefined : "warn"}>
        {statusText(a, syncing, now)}{missed > 0 && !syncing && a.state !== "failed" ? <>, {plural(missed, "read")} failed. <a href="#/infra/coverage">See which</a></> : null}
      </small>
      {a.error && !syncing && <p className={styles.alert} data-tone="bad" role="alert"><span><b>{a.error.message}</b>{a.error.fix && !/try again/i.test(a.error.message) ? ` ${a.error.fix}` : ""}</span></p>}
      {a.notices.map(n => <p key={n.code} className={styles.alert} data-tone="info"><span>{n.message}</span>{n.link && <a href={n.link} target="_blank" rel="noopener noreferrer">Open the console</a>}</p>)}
      {a.problems.map((p, i) => <p key={i} className={styles.alert} data-tone="warn">{p}</p>)}
    </li>
  );
}

export function Clouds({ o, now, refreshing, onRefresh }: { o: Overview; now: Date; refreshing: boolean; onRefresh(id: string | null): void }) {
  const operator = useCan("infra", "operator");
  return (
    <section className={`${styles.island} ${styles.tile} ${styles.clouds}`} aria-labelledby="infra-clouds">
      <h2 id="infra-clouds">Clouds <small>{plural(o.totals.resources, "resource")}</small>
        {operator && <button type="button" className={`${styles.btn} ${styles.btnSm} ${styles.push}`} disabled={refreshing || o.accounts.every(a => a.state === "syncing")} onClick={() => onRefresh(null)}>Refresh all</button>}
      </h2>
      {PROVIDERS.map(p => {
        const list = o.accounts.filter(a => a.provider === p.id);
        if (!list.length) return null;
        return (
          <div key={p.id} className={styles.prov}>
            <div className={styles.provHead}>{p.mark !== p.label && <Mark provider={p.id} />}<b>{p.label}</b><small className={styles.hint}>{plural(list.length, "account")}, {plural(list.reduce((n, a) => n + a.resources, 0), "resource")}</small></div>
            <ul className={styles.plain}>{list.map(a => <AccountRow key={a.id} a={a} now={now} busy={refreshing} onRefresh={onRefresh} />)}</ul>
          </div>
        );
      })}
    </section>
  );
}

const LOOK: Record<string, [label: string, tone: "bad" | "warn" | "info", next: string]> = {
  public_buckets: ["Public", "bad", "To fix: check it should be open"], certs_expiring: ["Expiry", "warn", "To fix: renew it"],
  accounts_failing: ["Sync", "bad", "To fix: check its login"], waste: ["Waste", "warn", "To fix: delete what nobody uses"],
  no_owner: ["Owner", "info", "To fix: add an owner tag"],
};
const buildLink = (id: string) => `#/infra/build/${encodeURIComponent(id)}`;

/** The final snapshots that go first, named, with their day. They are removed by themselves. */
function Removals({ snapshots }: { snapshots: NonNullable<Row["snapshots"]> }) {
  const day = shortDay(snapshots[0].remove_after);
  const names = snapshots.filter(s => shortDay(s.remove_after) === day).map(s => s.name);
  const later = snapshots.length - Math.min(names.length, 3);
  return <a href={buildLink(snapshots[0].environment_id)}>{names.slice(0, 3).join(", ")} removed on {day}{later > 0 ? `, ${later} more after` : ""}</a>;
}

/** What needs a look, above the grid, riskiest first. Nothing to say means no box. */
export function Attention({ o, now, onLook, onOpen }: { o: Overview; now: Date; onLook(code: string): void; onOpen(id: string): void }) {
  // An account that is syncing again is not failing now; the row counts only the ones that are.
  const failing = o.accounts.filter(a => a.error && a.state !== "syncing");
  const rows = o.needs_look.flatMap(n => {
    if (n.code !== "accounts_failing") return [n];
    if (!failing.length) return [];
    return [{ ...n, count: failing.length, text: `${plural(failing.length, "cloud account")} failed its last sync`, worst: failing.some(a => a.name === n.worst) ? n.worst : failing[0].name }];
  });
  if (!rows.length) return null;
  return (
    <section className={`${styles.island} ${styles.attention}`} aria-label="Needs a look">
      <ul className={styles.plain}>
        {rows.slice(0, 5).map(n => {
          let [label, tone, next] = LOOK[n.code] ?? ["Check", "info", ""];
          const left = n.expires ? daysLeft(n.expires, now) : null;
          if (left?.tone === "bad") tone = "bad";
          if (n.code === "accounts_failing") next = failing.find(a => a.name === n.worst)?.error?.fix ?? next;
          const snapshots = n.snapshots ?? [];
          return (
            <li key={n.code} className={styles.nl} data-tone={tone}>
              <span className={styles.badge} data-tone={tone}>{label}</span>
              <span>{n.text}</span>
              <span className={styles.worst}>
                {n.resource_id ? <button type="button" className={styles.link} onClick={() => onOpen(n.resource_id!)}>{n.worst}</button> : n.code !== "waste" && <b>{n.worst}</b>}
                {left && <span data-tone={left.tone}>{left.text}</span>}
                {snapshots.length > 0 && <Removals snapshots={snapshots} />}
              </span>
              <span className={styles.next}>{next}</span>
              {n.code === "waste" && n.resources === 0
                ? <a className={styles.link} href={buildLink(snapshots[0].environment_id)}>Open</a>
                : <button type="button" className={styles.link} aria-label={`Show: ${n.text}`} onClick={() => onLook(n.code)}>Show</button>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

const changeText = (c: Overview["changes"][number]) => (c.change === "state" ? `${c.before ?? "unknown"} to ${c.after ?? "unknown"}` : c.change);

/** A whole sync's worth of losses is said once, with what it leaves out of date. */
function Gone({ count, at, now }: { count: number; at: string; now: Date }) {
  const stale = useEnvironments().data?.environments.filter(e => e.gone).length ?? 0;
  return (
    <p className={styles.alert} data-tone="warn">
      <span>{count >= 500 ? "500 or more" : count.toLocaleString()} resources disappeared in the sync {ago(at, now)}.</span>
      {stale > 0 && <a href="#/infra/build">{plural(stale, "environment")} {stale === 1 ? "is" : "are"} out of date</a>}
    </p>
  );
}

export function Changes({ o, now, onOpen }: { o: Overview; now: Date; onOpen(id: string): void }) {
  const lost = o.changes.find(c => c.change === "disappeared");
  return (
    <section className={`${styles.island} ${styles.tile}`} aria-labelledby="infra-changes">
      <h2 id="infra-changes">Recent changes <small>Seen between syncs</small></h2>
      {(o.disappeared ?? 0) >= 10 && lost && <Gone count={o.disappeared!} at={lost.at} now={now} />}
      {o.changes.length === 0 && <p className={styles.hint}>{o.accounts.some(a => a.updated_at) ? "No changes seen between syncs yet." : "No sync has finished yet, so no changes can be seen."}</p>}
      <ul className={styles.plain}>
        {o.changes.map((c, i) => (
          <li key={i} className={styles.ch}>
            <time dateTime={c.at}>{ago(c.at, now)}</time>
            <span>
              {c.resource_id ? <button type="button" className={styles.link} onClick={() => onOpen(c.resource_id!)}>{c.name}</button> : <b>{c.name}</b>} {changeText(c)}
              <small>{providerOf(c.provider).label}, {c.account}</small>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
