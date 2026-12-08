import { useEffect, useMemo, useState, type KeyboardEvent } from "react";
import type { Account, Resource } from "../api";
import { useCoverage, useInventory, useTypeRows, type Inventory, type OwnStatus, type Row } from "./api";
import { cellText, GENERIC, valueOf } from "./cells";
import Inspector from "./Inspector";
import { Failed, num, Own, plural, ReadAt, regionLabel, Skeleton, typeHash } from "./parts";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

const TAGS_SHOWN = 2;

export interface ViewProps { now: Date; accounts: Account[]; openId: string | null; onOpen(id: string): void; onClose(): void; onCheckPath(r: Resource): void; onCanvas(r: Resource): void }

/** The types that match the filter, the most numerous first. */
function matching(types: Inventory["categories"][number]["types"], filter: string) {
  const needle = filter.trim().toLowerCase();
  return types.filter(t => !needle || t.label.toLowerCase().includes(needle) || t.type.toLowerCase().includes(needle)).sort((a, b) => b.count - a.count);
}

function TypeList({ inv, type, filter }: { inv: Inventory; type: string | null; filter: string }) {
  return (
    <nav className={`${base.island} ${styles.side}`} aria-label="Resource types found">
      <a className={styles.sideHome} href="#/infra/inventory" aria-current={type ? undefined : "page"}>Everything found</a>
      {inv.categories.map(c => {
        const types = matching(c.types, filter);
        if (!types.length) return null;
        return (
          <div key={c.name} role="group" aria-label={c.name}>
            <h2>{c.name}</h2>
            {types.map(t => (
              <a key={t.type} href={typeHash(t.type)} aria-current={t.type === type ? "page" : undefined}>
                <span>{t.label}</span>
                {t.problems > 0 && <span className={base.badge} data-tone="bad" aria-label={plural(t.problems, "problem")}>{num(t.problems)}</span>}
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
  return (
    <div className={styles.main}>
      <p className={styles.totals}>
        <b>{num(inv.totals.resources)}</b> resources of {plural(inv.totals.types, "type")}
        {(Object.keys(own) as OwnStatus[]).filter(k => own[k] > 0).map(k => <span key={k}><Own status={k} /> {num(own[k])}</span>)}
      </p>
      <div className={styles.cats}>
        {inv.categories.map(c => {
          const types = matching(c.types, filter);
          if (!types.length) return null;
          const total = c.types.reduce((n, t) => n + t.count, 0);
          const most = Math.max(...c.types.map(t => t.count), 1);
          return (
            <section key={c.name} className={`${base.island} ${styles.cat}`} aria-label={c.name}>
              <h2>{c.name} <em>{num(total)}</em></h2>
              {types.map(t => (
                <a key={t.type} href={typeHash(t.type)}>
                  <span>{t.label}</span>
                  <span className={styles.bar} aria-hidden="true"><i style={{ width: `${(t.count / most) * 100}%` }} /></span>
                  <span className={styles.count}>{num(t.count)}</span>
                  {t.problems > 0 ? <span className={base.badge} data-tone="bad" aria-label={plural(t.problems, "problem")}>{num(t.problems)}</span> : <span />}
                </a>
              ))}
            </section>
          );
        })}
      </div>
    </div>
  );
}

function TypeTable({ type, account, region, q, scanning, now, accounts, openId, onOpen, onSelect }: {
  type: string; account: string; region: string; q: string; scanning: boolean; now: Date; accounts: Account[]; openId: string | null; onOpen(id: string): void; onSelect(row: Row | null, columns: { key: string; label: string }[]): void;
}) {
  const data = useTypeRows(type, account, region, q, scanning);
  const pages = data.data?.pages;
  const first = pages?.[0];
  const rows = useMemo(() => pages?.flatMap(p => p.rows) ?? [], [pages]);
  const names = useMemo(() => new Map(accounts.map(a => [a.id, a.name])), [accounts]);
  const columns = (first?.columns.length ? first.columns : GENERIC).filter(c => c.key !== "name");
  const openRow = rows.find(r => r.id === openId) ?? null;
  useEffect(() => { onSelect(openRow, columns); }, [openRow, first]); // eslint-disable-line react-hooks/exhaustive-deps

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
        <h2>{first?.label ?? type}</h2>
        {first && <span className={base.hint}>{first.category}, {num(first.total)} {q ? "match" : "found"}</span>}
        {first && <ReadAt at={first.read_at} now={now} />}
      </div>
      {data.isError && <Failed error={data.error} kept={!!first} retry={() => void data.refetch()} />}
      {data.isPending && <Skeleton what="the table" />}
      {first && rows.length === 0 && <p className={base.hint}>{q ? "Nothing matches. Try a name, an id or a tag value." : "None of this type was found here."}</p>}
      {rows.length > 0 && (
        <div className={`${base.island} ${styles.wrapTable}`}>
          <table className={styles.tbl}>
            <thead><tr><th scope="col">Name</th>{columns.map(c => <th key={c.key} scope="col">{c.label}</th>)}<th scope="col">Ownership</th></tr></thead>
            <tbody onKeyDown={onKey}>
              {rows.map(r => (
                <tr key={r.id} data-on={r.id === openId || undefined} data-tone={r.looks.some(l => l.tone === "bad") ? "bad" : r.looks.length ? "warn" : undefined} onClick={() => onOpen(r.id)}>
                  <th scope="row">
                    <button type="button" data-row aria-current={r.id === openId || undefined}>{r.name}</button>
                    {r.looks.map(l => <small key={l.code} data-tone={l.tone}>{l.text}</small>)}
                  </th>
                  {columns.map(c => {
                    const v = valueOf(r, c.key, names);
                    const text = c.key === "tags" && Array.isArray(v) && v.length > TAGS_SHOWN ? `${v.slice(0, TAGS_SHOWN).join(", ")} +${v.length - TAGS_SHOWN}` : cellText(v);
                    return <td key={c.key} className={text === "none" ? styles.none : undefined} title={cellText(v)}>{text}</td>;
                  })}
                  <td><Own status={r.ownership.status} /></td>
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

export default function InventoryView({ type, ...p }: ViewProps & { type: string | null }) {
  const [account, setAccount] = useState("");
  const [region, setRegion] = useState("");
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<{ row: Row | null; columns: { key: string; label: string }[] }>({ row: null, columns: [] });
  useEffect(() => { const t = setTimeout(() => setQ(text.trim()), 200); return () => clearTimeout(t); }, [text]);
  useEffect(() => { setText(""); setQ(""); }, [type]);
  const inventory = useInventory(account, region);
  const coverage = useCoverage(account);
  const regions = [...new Set(coverage.data?.accounts.flatMap(a => a.regions.filter(r => r.enabled).map(r => r.region)) ?? [])].sort();
  const inv = inventory.data;

  return (
    <>
      <div className={styles.tools}>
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
      {inventory.isPending && <Skeleton what="the inventory" lines={10} />}
      {inv && inv.totals.resources === 0 && (
        <section className={`${base.island} ${base.empty}`}>
          <h2>{inv.scanning ? "The first scan is running" : inv.read_at ? region ? "Nothing found in this region" : "Nothing found in this account" : "Not read yet"}</h2>
          <p>{inv.scanning ? "Resources appear here as they are found." : "Coverage shows what was read, and what was refused."}</p>
          <a className={base.btn} href={inv.scanning ? "#/infra/scan" : "#/infra/coverage"}>{inv.scanning ? "Watch the scan" : "Open coverage"}</a>
        </section>
      )}
      {inv && inv.totals.resources > 0 && (
        <div className={styles.work} data-inspect={p.openId ? true : undefined}>
          <TypeList inv={inv} type={type} filter={type ? "" : text} />
          {type ? <TypeTable key={type} type={type} account={account} region={region} q={q} scanning={inv.scanning} now={p.now} accounts={p.accounts} openId={p.openId} onOpen={p.onOpen} onSelect={(row, columns) => setSelected({ row, columns })} />
            : <Home inv={inv} filter={text} />}
          {p.openId && <Inspector key={p.openId} id={p.openId} now={p.now} row={selected.row?.id === p.openId ? selected.row : undefined} columns={selected.columns} onOpen={p.onOpen} onClose={p.onClose} onCheckPath={p.onCheckPath} onCanvas={p.onCanvas} />}
        </div>
      )}
    </>
  );
}
