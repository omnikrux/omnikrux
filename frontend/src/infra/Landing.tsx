import { Fragment } from "react";
import { ago, providerOf, PROVIDERS, type Account, type Overview, type Provider } from "./api";
import styles from "./Infra.module.css";

export function Mark({ provider }: { provider: Provider }) {
  const p = providerOf(provider);
  return <span className={styles.pv} data-p={provider} title={p.label} aria-label={p.label}>{p.mark}</span>;
}

const Lock = () => <svg className={styles.lock} viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 018 0v3" /></svg>;
/** A search value, quoted when it holds a space or a quote. */
const val = (v: string) => (/[\s"'\\]/.test(v) ? `"${v.replace(/["\\]/g, "\\$&")}"` : v);
const envLabel = (e: string) => (e === "none" ? "no env tag" : e);
const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

export function Grid({ o, syncing, onSearch, onCanvas }: { o: Overview; syncing: boolean; onSearch(q: string): void; onCanvas(service: string, env: string): void }) {
  const { environments, protected: locked, services } = o.grid;
  const empty = services.length === 0 && o.not_grouped.resources === 0;
  return (
    <section className={`${styles.island} ${styles.tile} ${styles.svc}`} aria-labelledby="infra-grid">
      <h2 id="infra-grid">Services and environments <small>{plural(o.totals.services, "service")}, {plural(o.totals.environments, "environment")}, suggested from tags</small></h2>
      {empty ? <p className={styles.hint}>{syncing ? "This fills in as each account finishes syncing." : "No resources found yet."}</p> : (
        <div className={styles.scrollX}>
          <div className={styles.mx} style={{ gridTemplateColumns: `minmax(130px, 150px) repeat(${environments.length}, minmax(130px, 1fr))` }}>
            <span />
            {environments.map(e => <span key={e} className={styles.hd}>{locked.includes(e) ? `${e}, protected` : envLabel(e)}</span>)}
            {services.map(s => (
              <Fragment key={s.name}>
                <div className={styles.sn}><b>{s.name}</b>{s.team && <small>team {s.team}</small>}</div>
                {environments.map(e => {
                  const c = s.cells[e];
                  if (!c) return <div key={e} className={`${styles.envc} ${styles.no}`} aria-hidden="true" />;
                  return (
                    <div key={e} className={styles.envw}>
                    <button type="button" className={styles.envc} onClick={() => onSearch(`service:${val(s.name)} env:${val(e)}`)}
                      aria-label={`${s.name}, ${envLabel(e)}${locked.includes(e) ? ", protected" : ""}: ${plural(c.resources, "resource")}${c.current ? "" : ", not current"}`}>
                      <span className={styles.a}>
                        <i className={styles.dot} data-tone={c.current ? "ok" : "warn"} />
                        {c.providers.map(p => <Mark key={p} provider={p} />)}
                        {locked.includes(e) && <Lock />}
                      </span>
                      <small>{plural(c.resources, "resource")}{c.current ? "" : ", not current"}</small>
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
    </section>
  );
}

function AccountRow({ a, now, busy, onRefresh }: { a: Account; now: Date; busy: boolean; onRefresh(id: string): void }) {
  const syncing = a.state === "syncing";
  return (
    <li className={styles.acct}>
      <div className={styles.acctTop}>
        <span><b>{a.name}</b> <small className={styles.hint}>{plural(a.resources, "resource")}</small></span>
        <button type="button" className={`${styles.btn} ${styles.btnSm}`} disabled={syncing || busy} aria-label={`Refresh ${a.name}`} onClick={() => onRefresh(a.id)}>{syncing ? "Syncing" : "Refresh"}</button>
      </div>
      <small className={styles.hint} data-tone={a.current ? undefined : "warn"}>
        {syncing ? `Syncing: ${a.phase ?? "starting"}` : a.state === "never" ? "Not synced yet" : a.updated_at ? `Updated ${ago(a.updated_at, now)}` : "Never synced successfully"}
        {!a.current && !syncing && a.state !== "never" && ", not current"}
      </small>
      {a.error && <p className={styles.alert} data-tone="bad" role="alert"><span><b>{a.error.message}</b> {a.error.fix}{a.updated_at && ` Last worked ${ago(a.updated_at, now)}.`}</span></p>}
      {a.notices.map(n => <p key={n.code} className={styles.alert} data-tone="info"><span>{n.message}</span>{n.link && <a href={n.link} target="_blank" rel="noopener noreferrer">Open the console</a>}</p>)}
      {a.problems.map((p, i) => <p key={i} className={styles.alert} data-tone="warn">{p}</p>)}
    </li>
  );
}

export function Clouds({ o, now, refreshing, onRefresh }: { o: Overview; now: Date; refreshing: boolean; onRefresh(id: string | null): void }) {
  return (
    <section className={`${styles.island} ${styles.tile} ${styles.clouds}`} aria-labelledby="infra-clouds">
      <h2 id="infra-clouds">Clouds <small>{plural(o.totals.resources, "resource")}</small>
        <button type="button" className={`${styles.btn} ${styles.btnSm} ${styles.push}`} disabled={refreshing || o.accounts.every(a => a.state === "syncing")} onClick={() => onRefresh(null)}>Refresh all</button>
      </h2>
      {PROVIDERS.map(p => {
        const list = o.accounts.filter(a => a.provider === p.id);
        if (!list.length) return null;
        return (
          <div key={p.id} className={styles.prov}>
            <div className={styles.provHead}><Mark provider={p.id} /><b>{p.label}</b><small className={styles.hint}>{plural(list.length, "account")}, {plural(list.reduce((n, a) => n + a.resources, 0), "resource")}</small></div>
            <ul className={styles.plain}>{list.map(a => <AccountRow key={a.id} a={a} now={now} busy={refreshing} onRefresh={onRefresh} />)}</ul>
          </div>
        );
      })}
    </section>
  );
}

const LOOK: Record<string, [string, "bad" | "warn" | "info"]> = {
  public_buckets: ["Public", "bad"], stopped_vms: ["Waste", "warn"], no_owner: ["Owner", "warn"],
  certs_expiring: ["Expiry", "info"], accounts_failing: ["Sync", "bad"], search_off: ["Setup", "info"],
};

export function NeedsLook({ o, onLook }: { o: Overview; onLook(code: string): void }) {
  return (
    <section className={`${styles.island} ${styles.tile}`} aria-labelledby="infra-look">
      <h2 id="infra-look">Needs a look <small>{o.needs_look.length ? plural(o.needs_look.length, "thing") : ""}</small></h2>
      {o.needs_look.length === 0 && <p className={styles.hint}>Nothing stands out in what OmniKrux has synced.</p>}
      {o.needs_look.map(n => {
        const [label, tone] = LOOK[n.code] ?? ["Check", "info"];
        return (
          <div key={n.code} className={styles.nl}>
            <span className={styles.badge} data-tone={tone}>{label}</span><span>{n.text}</span>
            <button type="button" className={styles.link} aria-label={`Show: ${n.text}`} onClick={() => onLook(n.code)}>Show</button>
          </div>
        );
      })}
    </section>
  );
}

const changeText = (c: Overview["changes"][number]) => (c.change === "state" ? `${c.before ?? "unknown"} to ${c.after ?? "unknown"}` : c.change);

export function Changes({ o, now, onOpen }: { o: Overview; now: Date; onOpen(id: string): void }) {
  return (
    <section className={`${styles.island} ${styles.tile}`} aria-labelledby="infra-changes">
      <h2 id="infra-changes">Recent changes <small>Seen between syncs</small></h2>
      {o.changes.length === 0 && <p className={styles.hint}>No changes seen between syncs yet.</p>}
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
