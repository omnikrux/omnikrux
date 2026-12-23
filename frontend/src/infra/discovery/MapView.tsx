import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useCan } from "../../api/useCan";
import { shortId } from "../api";
import { useInventory, useMap, type Territory, type Tile } from "./api";
import type { ViewProps } from "./InventoryView";
import Inspector from "./Inspector";
import { mapHash } from "./Discovery";
import { Failed, num, plural, ReadAt, regionLabel, Skeleton } from "./parts";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

/** More tiles than this in one territory fold by type. */
export const FOLD = 40;

const tileLabel = (t: Tile) => [t.name, t.type, t.state, t.grade && `grade ${t.grade}`, t.drift ? "drifted" : "", ...t.looks.map(l => l.text)].filter(Boolean).join(", ");
const tone = (tiles: Tile[]) => (tiles.some(t => t.looks.some(l => l.tone === "bad")) ? "bad" : tiles.some(t => t.looks.length) ? "warn" : undefined);

function Tiles({ tiles, openId, onOpen, named, labels }: { labels: Map<string, string>; tiles: Tile[]; openId: string | null; onOpen(id: string): void; named?: boolean }) {
  // One tab stop for the whole group; the arrows move inside it.
  const [at, setAt] = useState(0);
  const stop = Math.min(at, tiles.length - 1);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const all = [...e.currentTarget.querySelectorAll("button")];
    const i = all.indexOf(e.target as HTMLButtonElement);
    const to = { ArrowLeft: i - 1, ArrowUp: i - 1, ArrowRight: i + 1, ArrowDown: i + 1, Home: 0, End: all.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    all[to]?.focus();
  };
  return (
    <div className={styles.tiles} onKeyDown={onKey}>
      {tiles.map((t, i) => {
        const tile = (
          <button key={t.id} type="button" data-res={t.id} tabIndex={i === stop ? 0 : -1} onFocus={() => setAt(i)} className={styles.mtile} data-own={t.ownership.status} data-tone={tone([t])} data-off={t.state === "stopped" || undefined} data-drift={t.drift ? true : undefined}
            aria-pressed={t.id === openId} aria-label={tileLabel(t)} title={tileLabel(t)} onClick={() => onOpen(t.id)}>{t.grade}</button>
        );
        if (!named) return tile;
        // A group shown alone has room to say what each square is, and the words open it too; the button already says it to a screen reader and the keyboard.
        const twin = tiles.some(x => x !== t && x.name === t.name) && t.native_id;
        return (
          <span key={t.id} className={styles.named} data-on={t.id === openId || undefined}>
            {tile}
            <span className={styles.words} aria-hidden="true" onClick={() => onOpen(t.id)}>
              <b>{t.name}{twin ? ` (${shortId({ name: t.name, native_id: t.native_id!, scope: "" })})` : ""}</b>
              <span>{labels.get(t.type) ?? t.type}</span>
              <span>{[t.state, t.grade && `grade ${t.grade}`, t.drift ? "drifted" : "", ...t.looks.map(l => l.text)].filter(Boolean).join(", ")}</span>
            </span>
          </span>
        );
      })}
    </div>
  );
}

function Folded({ tiles, labels, openId, onOpen, focus, named }: { labels: Map<string, string>; tiles: Tile[]; openId: string | null; onOpen(id: string): void; focus?: string; named?: boolean }) {
  // A type folded away opens when the tile to show on the map is in it.
  const [open, setOpen] = useState<string[]>(() => { const t = tiles.find(x => x.id === focus); return t ? [t.type] : []; });
  const types = new Map<string, Tile[]>();
  for (const t of tiles) {
    const mine = types.get(t.type);
    if (mine) mine.push(t);
    else types.set(t.type, [t]);
  }
  if (tiles.length <= FOLD) {
    // A group shown alone names each square. In the overview the squares of one type sit under what they are and how many, before any grade.
    if (named) return <Tiles labels={labels} tiles={tiles} openId={openId} onOpen={onOpen} named={named} />;
    return (
      <div className={styles.folds}>
        {[...types].map(([type, mine]) => (
          <div key={type}>
            <p className={styles.typeName}>{labels.get(type) ?? type} <b>{num(mine.length)}</b></p>
            <Tiles labels={labels} tiles={mine} openId={openId} onOpen={onOpen} named={named} />
          </div>
        ))}
      </div>
    );
  }
  return (
    <div className={styles.folds}>
      {[...types].sort((a, b) => b[1].length - a[1].length).map(([type, mine]) => {
        const shown = open.includes(type);
        return (
          <div key={type}>
            <button type="button" className={styles.foldType} data-tone={tone(mine)} aria-expanded={shown} onClick={() => setOpen(o => (shown ? o.filter(x => x !== type) : [...o, type]))}>
              {labels.get(type) ?? type} <b>{num(mine.length)}</b>{mine.some(t => t.drift) && <span className={styles.drifted}>{num(mine.filter(t => t.drift).length)} drifted</span>}
            </button>
            {shown && <Tiles labels={labels} tiles={mine} openId={openId} onOpen={onOpen} named={named} />}
          </div>
        );
      })}
    </div>
  );
}

const nameOf = (t: Territory) => `${t.service}${t.env && t.env !== "none" ? ` ${t.env}` : ""}`;

function Land({ t, labels, openId, onOpen, focus, named }: { labels: Map<string, string>; t: Territory; openId: string | null; onOpen(id: string): void; focus?: string; named?: boolean }) {
  const name = nameOf(t);
  return (
    <section className={styles.terr} data-protected={t.protected || undefined} aria-label={`${name}${t.protected ? ", protected" : ""}`}>
      <h3><a href={mapHash(name)} title="Show this group alone"><b>{name}</b></a> <span>{num(t.tiles.length)}{t.protected ? ", protected" : ""}</span>
        {t.grade && <i className={styles.letter} data-grade={t.grade} role="img" aria-label={`Grade ${t.grade}`}>{t.grade}</i>}
        {!!t.drift && <span className={styles.drifted}>{num(t.drift)} drifted</span>}
      </h3>
      <Folded labels={labels} tiles={t.tiles} openId={openId} onOpen={onOpen} focus={focus} named={named} />
    </section>
  );
}

const FOG = [["cloud_made", "Made by the cloud"], ["elsewhere", "Owned elsewhere"], ["no_service", "In no service"]] as const;

export default function MapView({ group, focus, ...p }: ViewProps & { group?: string; focus?: string }) {
  const [account, setAccount] = useState("");
  const q = useMap(account);
  const viewer = useCan("infra", "viewer");
  const inventory = useInventory(account, "").data;
  const labels = new Map(inventory?.categories.flatMap(c => c.types.map(t => [t.type, t.label] as const)));
  const m = q.data;
  // Regions with no service go last, so the map opens on something.
  const busy = new Set(m?.territories.map(t => t.region));
  const regions = m ? [...new Set([...m.regions, ...m.territories.map(t => t.region)])].sort((a, b) => Number(busy.has(b)) - Number(busy.has(a))) : [];
  const shownTerritories = m ? m.territories.filter(t => !group || nameOf(t) === group) : [];
  const shownFog = FOG.filter(([k, title]) => m && m.fog[k].length > 0 && (!group || title === group));
  const missing = !!group && !!m && shownTerritories.length === 0 && shownFog.length === 0;
  const done = useRef<string | null>(null);
  // Show on map: bring the tile into view and open it, once per address.
  useEffect(() => {
    if (!m || !focus || done.current === focus) return;
    done.current = focus;
    const el = document.querySelector<HTMLElement>(`[data-res="${CSS.escape(focus)}"]`);
    el?.scrollIntoView?.({ block: "center" });
    el?.focus();
    if (el && p.openId !== focus) p.onOpen(focus); // opening the open one would close it
  }, [m, focus, p]);
  const empty = m && m.territories.length === 0 && FOG.every(([k]) => m.fog[k].length === 0);
  return (
    <>
      <div className={styles.tools}>
        <select className={styles.select} aria-label="Account" value={account} onChange={e => setAccount(e.target.value)}>
          <option value="">All accounts</option>
          {p.accounts.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        {m && <ReadAt at={m.read_at} now={p.now} />}
        <p className={styles.legend}>
          <span><i className={styles.mtile} />Not in code yet</span><span><i className={styles.mtile} data-own="cloud_made" />Made by the cloud</span>
          <span><i className={styles.mtile} data-own="elsewhere" />Owned elsewhere</span><span><i className={styles.mtile} data-own="omnikrux" />In OmniKrux</span>
          <span><i className={styles.mtile} data-tone="bad" />Needs a look</span><span><i className={styles.mtile} data-tone="warn" />Worth a look</span><span><i className={styles.mtile} data-off="true" />Stopped</span><span><i className={styles.mtile} data-drift="true" />Drifted</span><span>Letter: grade</span>
        </p>
      </div>
      {q.isPending && <Skeleton what="the map" lines={10} />}
      {q.isError && <Failed error={q.error} kept={!!m} retry={() => void q.refetch()} />}
      {empty && <section className={`${base.island} ${base.empty}`}><h2>{m.read_at ? "Nothing found in this account" : "Not read yet"}</h2><p>Coverage shows what was read, and what was refused.</p>{viewer && <a className={base.btn} href="#/infra/coverage">Open coverage</a>}</section>}
      {group && (
        <nav className={styles.crumbs} aria-label="Breadcrumb">
          <a href={mapHash()}>All</a><span aria-hidden="true"> / </span><span aria-current="page">{group}</span>
        </nav>
      )}
      {missing && <p className={base.hint}>No group named {group} is on the map now.</p>}
      {m && !empty && !missing && (
        <div className={styles.work} data-inspect={p.openId ? true : undefined} data-map
          onKeyDown={e => { if (e.key === "Escape" && p.openId) p.onClose(); }}>
          <div className={styles.main}>
            <div className={styles.map}>
              {regions.filter(r => !group || shownTerritories.some(t => t.region === r)).map(region => {
                const mine = shownTerritories.filter(t => t.region === region);
                return (
                  <section key={region ?? "global"} className={`${base.island} ${styles.col}`} aria-label={`Region ${regionLabel(region)}`}>
                    <h2>{regionLabel(region)} {mine.length > 0 && <span>{plural(mine.reduce((n, t) => n + t.tiles.length, 0), "resource")}</span>}</h2>
                    {mine.length === 0 && <p className={base.hint}>No service here: only resources made by the cloud, owned elsewhere or in no service. They are listed below.</p>}
                    {mine.map(t => <Land key={`${t.service} ${t.env}`} labels={labels} t={t} openId={p.openId} onOpen={p.onOpen} focus={focus} named={!!group} />)}
                  </section>
                );
              })}
            </div>
            <div className={styles.fogs}>
              {shownFog.map(([k, title]) => (
                <section key={k} className={styles.fog} aria-label={title}>
                  <h3><a href={mapHash(title)} title="Show this group alone"><b>{title}</b></a> <span>{num(m.fog[k].length)}</span></h3>
                  <Folded labels={labels} tiles={m.fog[k]} openId={p.openId} onOpen={p.onOpen} focus={focus} named={!!group} />
                </section>
              ))}
            </div>
          </div>
          {p.openId && <Inspector key={p.openId} id={p.openId} tileLooks={[...m.territories.flatMap(t => t.tiles), ...FOG.flatMap(([k]) => m.fog[k])].find(t => t.id === p.openId)?.looks} now={p.now} onOpen={p.onOpen} onClose={p.onClose} onCheckPath={p.onCheckPath} onCanvas={p.onCanvas} />}
        </div>
      )}
    </>
  );
}
