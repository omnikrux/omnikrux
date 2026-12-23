import { useEffect, useMemo, useState, type KeyboardEvent } from "react";
import { useCan } from "../../api/useCan";
import type { Account, Resource } from "../api";
import { useCoverage, useInventory, useTypeRows, type Inventory, type OwnStatus, type Row } from "./api";
import { cellText, valueOf } from "./cells";
import Inspector from "./Inspector";
import { inventoryHash, type SortKey } from "./Discovery";
import { Failed, num, Own, Ownership, plural, ReadAt, regionLabel, Skeleton, typeHash } from "./parts";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

const TAGS_SHOWN = 2;

export interface ViewProps { now: Date; accounts: Account[]; openId: string | null; onOpen(id: string): void; onClose(): void; onCheckPath(r: Resource): void; onCanvas(r: Resource): void }

/** Real problems in red and warnings (a missing tag) in amber, each counted on its own. */
function Problems({ t }: { t: Inventory["categories"][number]["types"][number] }) {
  const warn = t.warn ?? 0;
  const bad = t.bad ?? t.problems - warn;
  return (
    <span>
      {bad > 0 && <span className={base.badge} data-tone="bad" aria-label={plural(bad, "problem")}>{num(bad)}</span>}
      {" "}
      {warn > 0 && <span className={base.badge} data-tone="warn" aria-label={plural(warn, "warning")}>{num(warn)}</span>}
    </span>
  );
}

/** The types that match the filter, the most numerous first. */
function matching(types: Inventory["categories"][number]["types"], filter: string) {
  const needle = filter.trim().toLowerCase();
  return types.filter(t => !needle || t.label.toLowerCase().includes(needle) || t.type.toLowerCase().includes(needle)).sort((a, b) => b.count - a.count);
}

function TypeList({ inv, type, filter }: { inv: Inventory; type: string | null; filter: string }) {
  return (
    <nav className={`${base.island} ${styles.side}`} aria-label="Resource types found">
      <a className={styles.sideHome} href="#/infra/inventory" aria-current={type ? undefined : "page"}>Everything found</a>
      {!inv.categories.some(c => matching(c.types, filter).length) && <p className={base.hint}>{filter.trim() ? "No type matches. Clear the filter to see every type." : "No resource has been found yet."}</p>}
      {inv.categories.map(c => {
        const types = matching(c.types, filter);
        if (!types.length) return null;
        return (
          <div key={c.name} role="group" aria-label={c.name}>
            <h2>{c.name}</h2>
            {types.map(t => (
              <a key={t.type} href={typeHash(t.type)} aria-current={t.type === type ? "page" : undefined}>
                <span>{t.label}</span>
                {t.problems > 0 && <Problems t={t} />}
                <span className={styles.count}>{num(t.count)}</span>
              </a>
            ))}
          </div>
        );
      })}
    </nav>
  );
}

function Home({ inv, filter }: { inv: Inventory; filter: string }) {
  const own = inv.totals.ownership;
  const found = filter.trim() ? inv.categories.flatMap(c => matching(c.types, filter)) : null;
  const shown = found ? found.reduce((n, t) => n + t.count, 0) : 0;
  return (
    <div className={styles.main}>
      {/* The ownership split is for every type, so it is left out while the filter narrows the list. */}
      {found
        ? <p className={styles.totals}><b>{num(shown)}</b> {shown === 1 ? "resource" : "resources"} of {plural(found.length, "type")} {shown === 1 ? "matches" : "match"} the filter</p>
        : <p className={styles.totals}>
          <b>{num(inv.totals.resources)}</b> {inv.totals.resources === 1 ? "resource" : "resources"} of {plural(inv.totals.types, "type")}
          {(Object.keys(own) as OwnStatus[]).filter(k => own[k] > 0).map(k => <span key={k}><Own status={k} /> {num(own[k])}</span>)}
        </p>}
      <div className={styles.cats}>
        {inv.categories.map(c => {
          const types = matching(c.types, filter);
          if (!types.length) return null;
          const total = types.reduce((n, t) => n + t.count, 0);
          const most = Math.max(...types.map(t => t.count), 1);
          return (
            <section key={c.name} className={`${base.island} ${styles.cat}`} aria-label={c.name}>
              <h2>{c.name} <em>{num(total)}</em></h2>
              {types.map(t => (
                <a key={t.type} href={typeHash(t.type)}>
                  <span>{t.label}</span>
                  <span className={styles.bar} aria-hidden="true"><i style={{ width: `${(t.count / most) * 100}%` }} /></span>
                  <span className={styles.count}>{num(t.count)}</span>
                  {t.problems > 0 ? <Problems t={t} /> : <span />}
                </a>
              ))}
            </section>
          );
        })}
      </div>
    </div>
  );
}

/** A header that sorts on the server; the choice lives in the address, so Back and a shared link keep it. */
function SortTh({ type, k, col, label, sort = "name", dir, flip }: { type: string; k: SortKey; col?: string; label: string; sort?: SortKey; dir?: "desc"; flip?: boolean }) {
  const on = sort === k;
  // Age runs against the created date: the oldest first is the highest age, so its arrow and first click are turned round.
  const down = flip ? !dir : !!dir;
  return (
    <th scope="col" data-col={col} aria-sort={on ? (down ? "descending" : "ascending") : "none"}>
      <button type="button" onClick={() => { location.hash = inventoryHash(type, k, on ? (dir ? undefined : "desc") : flip ? "desc" : undefined); }}>
        {label}<span aria-hidden="true">{on ? (down ? " ▼" : " ▲") : ""}</span>
      </button>
    </th>
  );
}
const SORTABLE: Record<string, SortKey> = { state: "state", created: "created", age: "created", owner: "owner" };

function TypeTable({ type, account, region, q, scanning, now, openId, onOpen, onSelect, sort, dir }: {
  type: string; account: string; region: string; q: string; scanning: boolean; now: Date; openId: string | null; onOpen(id: string): void; onSelect(row: Row | null): void; sort?: SortKey; dir?: "desc";
}) {
  const data = useTypeRows(type, account, region, q, scanning, sort, dir);
  const pages = data.data?.pages;
  const first = pages?.[0];
  const rows = useMemo(() => pages?.flatMap(p => p.rows) ?? [], [pages]);
  // A bucket's region is left blank when the cloud gave none; with none at all there is no column.
  const noRegion = type === "s3:bucket" && rows.every(r => !r.region);
  const columns = (first?.columns ?? []).filter(c => c.key !== "name" && !(noRegion && c.key === "region"));
  const openRow = rows.find(r => r.id === openId) ?? null;
  useEffect(() => { onSelect(openRow); }, [openRow, onSelect]);

  // Arrows move between rows; Enter on the focused name opens it.
  const onKey = (e: KeyboardEvent<HTMLTableSectionElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const all = [...e.currentTarget.querySelectorAll<HTMLButtonElement>("button[data-row]")];
    const at = all.indexOf(e.target as HTMLButtonElement);
    const to = all[at + (e.key === "ArrowDown" ? 1 : -1)];
    if (to) { e.preventDefault(); to.focus(); }
  };

  return (
    <div className={styles.main}>
      <div className={styles.head}>
        <h2>{first?.label ?? (data.isError ? "Resources" : "Loading…")}</h2>
        {first && <span className={base.hint}>{first.category}, {num(first.total)} {q ? (first.total === 1 ? "match" : "matches") : "found"}</span>}
        {first && <ReadAt at={first.read_at} now={now} />}
      </div>
      {data.isError && <Failed error={data.error} kept={!!first} retry={() => void data.refetch()} />}
      {data.isPending && <Skeleton what="the table" />}
      {first && rows.length === 0 && <p className={base.hint}>{q ? "Nothing matches. Try a name, an id or a tag value." : region ? "None of this type was found in this region." : "None of this type was found here."}</p>}
      {rows.length > 0 && (
        <div className={`${base.island} ${styles.wrapTable}`}>
          <table className={styles.tbl} data-many={columns.length > 6 || undefined}>
            <thead><tr><SortTh type={type} k="name" label="Name" sort={sort} dir={dir} />{columns.map(c => SORTABLE[c.key] ? <SortTh key={c.key} type={type} k={SORTABLE[c.key]} col={c.key} flip={c.key === "age"} label={c.label} sort={sort} dir={dir} /> : <th key={c.key} scope="col" data-col={c.key}>{c.label}</th>)}<SortTh type={type} k="ownership" label="Ownership" sort={sort} dir={dir} /></tr></thead>
            <tbody onKeyDown={onKey}>
              {rows.map(r => (
                <tr key={r.id} data-on={r.id === openId || undefined} data-tone={r.looks.some(l => l.tone === "bad") ? "bad" : r.looks.length ? "warn" : undefined} onClick={() => onOpen(r.id)}>
                  <th scope="row">
                    <button type="button" data-row data-res={r.id} aria-current={r.id === openId || undefined}>{r.name}</button>
                    {r.native_id.split("/").pop() !== r.name && <small className="mono">{r.native_id.split("/").pop()}</small>}
                    {r.looks.map(l => <small key={l.code} data-tone={l.tone}>{l.text}</small>)}
                  </th>
                  {columns.map(c => {
                    const v = valueOf(type, c.key, r.cells[c.key]);
                    const text = c.key === "tags" && Array.isArray(v) && v.length > TAGS_SHOWN ? `${v.slice(0, TAGS_SHOWN).join(", ")} +${v.length - TAGS_SHOWN}` : cellText(v);
                    return <td key={c.key} data-col={c.key} title={cellText(v)}>{text}</td>;
                  })}
                  <td><Ownership own={r.ownership.status} code={r.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data.hasNextPage && <button type="button" className={base.btn} disabled={data.isFetchingNextPage} onClick={() => void data.fetchNextPage()}>{data.isFetchingNextPage ? "Loading…" : `Load more (${num(rows.length)} of ${num(first!.total)} shown)`}</button>}
    </div>
  );
}

export default function InventoryView({ type, sort, dir, ...p }: ViewProps & { type: string | null; sort?: SortKey; dir?: "desc" }) {
  const [account, setAccount] = useState("");
  const [region, setRegion] = useState("");
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<Row | null>(null);
  useEffect(() => { const t = setTimeout(() => setQ(text.trim()), 200); return () => clearTimeout(t); }, [text]);
  useEffect(() => { setText(""); setQ(""); }, [type]);
  const inventory = useInventory(account, region);
  const coverage = useCoverage(account);
  const viewer = useCan("infra", "viewer");
  const regions = [...new Set(coverage.data?.accounts.flatMap(a => a.regions.filter(r => r.enabled).map(r => r.region)) ?? [])].sort();
  const inv = inventory.data;
  const leftOut = type ? inv?.left_out?.[type] ?? 0 : Object.values(inv?.left_out ?? {}).reduce((a, b) => a + b, 0);

  return (
    <>
      <div className={styles.tools}>
        {inv && inv.totals.resources > 0 && (
          <select className={`${styles.select} ${styles.picker}`} aria-label="Resource type" value={type ?? ""} onChange={e => { location.hash = e.target.value ? typeHash(e.target.value) : "#/infra/inventory"; }}>
            <option value="">Everything found</option>
            {inv.categories.map(c => <optgroup key={c.name} label={c.name}>{c.types.map(t => <option key={t.type} value={t.type}>{t.label} ({num(t.count)})</option>)}</optgroup>)}
          </select>
        )}
        <input className={styles.find} data-infra-search type="search" aria-label={type ? "Search this table" : "Filter the types"} placeholder={type ? "Search by name, id or tag  ( / )" : "Filter types  ( / )"} value={text} onChange={e => setText(e.target.value)} />
        <select className={styles.select} aria-label="Account" value={account} onChange={e => { setAccount(e.target.value); setRegion(""); }}>
          <option value="">All accounts</option>
          {p.accounts.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select className={styles.select} aria-label="Region" value={region} onChange={e => setRegion(e.target.value)}>
          <option value="">All regions</option>
          {regions.map(r => <option key={r} value={r}>{regionLabel(r)}</option>)}
        </select>
        {inv && <ReadAt at={inv.read_at} now={p.now} scanning={inv.scanning} />}
      </div>
      {inventory.isError && <Failed error={inventory.error} kept={!!inv} retry={() => void inventory.refetch()} />}
      {leftOut > 0 && <p className={base.hint} role="status">The region filter leaves out {plural(leftOut, "resource")} that are global or have no region. Pick All regions to see {leftOut === 1 ? "it" : "them"}.</p>}
      {inventory.isPending && <Skeleton what="the inventory" lines={10} />}
      {inv && inv.totals.resources === 0 && (
        <section className={`${base.island} ${base.empty}`}>
          <h2>{inv.scanning ? "The first scan is running" : inv.read_at ? region ? "Nothing found in this region" : "Nothing found in this account" : "Not read yet"}</h2>
          <p>{inv.scanning ? "Resources appear here as they are found." : "Coverage shows what was read, and what was refused."}</p>
          {viewer && <a className={base.btn} href={inv.scanning ? "#/infra/scan" : "#/infra/coverage"}>{inv.scanning ? "Watch the scan" : "Open coverage"}</a>}
        </section>
      )}
      {inv && inv.totals.resources > 0 && (
        <div className={styles.work} data-inspect={p.openId ? true : undefined}>
          <TypeList inv={inv} type={type} filter={type ? "" : text} />
          {type ? <TypeTable key={type} type={type} account={account} region={region} q={q} scanning={inv.scanning} now={p.now} openId={p.openId} onOpen={p.onOpen} onSelect={setSelected} sort={sort} dir={dir} />
            : <Home inv={inv} filter={text} />}
          {p.openId && <Inspector key={p.openId} id={p.openId} now={p.now} row={selected?.id === p.openId ? selected : undefined} onOpen={p.onOpen} onClose={p.onClose} onCheckPath={p.onCheckPath} onCanvas={p.onCanvas} />}
        </div>
      )}
    </>
  );
}
