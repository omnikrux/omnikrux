import { useAssistantContext } from "../features/shell/assistant";
import { Fragment, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../api/http";
import { useCan } from "../api/useCan";
import type { CloudProvider } from "../api/types";
import { askToConnect, CLOUD_PROVIDERS } from "../features/settings/cloudProviders";
import { useNow } from "../hooks/useNow";
import { ago, daysLeft, PROVIDERS, refresh, SEARCH_LIMIT, shortId, useOverview, useSearch, type CanvasTarget, type PathOut, type Resource } from "./api";
import { useEnvironments, type Environment } from "./build/api";
import Build, { buildHash } from "./build/Build";
import Canvas from "./Canvas";
import { getJson } from "../api/http";
import { setMode, useMode, type Mode } from "./code/mode";
import ModeToggle from "./code/ModeToggle";
import CodeBar from "./discovery/CodeBar";
import Discovery, { useMissedReads, viewOf } from "./discovery/Discovery";
import { useDecisions } from "./drift/api";
import Drift from "./drift/Drift";
import { GRADE_KEY } from "./grade/api";
import Grade from "./grade/Grade";
const Spend = lazy(() => import("./spend/Spend"));
import { GradeLink } from "./grade/parts";
import { ScanFailed, Skeleton } from "./discovery/parts";
import PathCheck, { endsFor, type End } from "./PathCheck";
import { Attention, Changes, Clouds, Grid, Mark } from "./Landing";
import Inspector from "./discovery/Inspector";
import styles from "./Infra.module.css";

/** Views about whole accounts: they need a grant that is not for one environment. */
const ACCOUNT_VIEWS = new Set(["coverage", "scan", "split", "code", "spend"]);
const SUGGEST = ["env=prod", "type:database", "state:stopped"];
const LOOK_LABEL: Record<string, string> = {
  public_buckets: "Buckets open to the internet", stopped_vms: "Stopped VMs still holding disks", unattached_disks: "Disks attached to nothing", waste: "Stopped VMs and unused disks", no_owner: "Resources with no owner tag",
  certs_expiring: "Certificates ending soon", accounts_failing: "Accounts that did not sync", search_off: "Accounts with their search turned off",
};
/** What to do about the rows of a look. */
const LOOK_HOW: Record<string, string> = {
  public_buckets: "To fix: open one and, if it should not be public, turn on the block on public access in the cloud.",
  stopped_vms: "To fix: delete the disks you no longer need in the cloud, or start the VM.",
  unattached_disks: "To fix: delete what nobody uses in the cloud.",
  waste: "To fix: delete what nobody uses in the cloud.",
  no_owner: "To fix: add an owner tag to each, in the cloud or in its code.",
  certs_expiring: "To fix: renew each certificate in the cloud that issued it.",
  accounts_failing: "To fix: open the account in Settings, check its login and sync again.",
};
const resourceHash = (hash: string) => { const m = /^#\/infra\/resource\/([^/?]+)$/.exec(hash); try { return m ? decodeURIComponent(m[1]) : null; } catch { return null; } };
const onGrade = (hash: string) => hash === "#/infra/grade";
const onSpend = (hash: string) => hash === "#/infra/spend";
const lookOf = (hash: string) => /^#\/infra\/look\/(\w+)$/.exec(hash)?.[1] ?? null;
/** The canvas has its own address, so Back closes it and a reload keeps it. */
export const canvasHash = (t: CanvasTarget) => `#/infra/canvas/${"resource" in t ? `resource/${encodeURIComponent(t.resource)}` : `service/${encodeURIComponent(t.service)}/${encodeURIComponent(t.env)}`}`;
function canvasOf(hash: string): { target: CanvasTarget; title: string } | null {
  const m = /^#\/infra\/canvas\/(?:resource\/([^/?]+)|service\/([^/?]+)\/([^/?]+))$/.exec(hash);
  if (!m) return null;
  try {
    if (m[1]) return { target: { resource: decodeURIComponent(m[1]) }, title: "Canvas" };
    const service = decodeURIComponent(m[2]), env = decodeURIComponent(m[3]);
    return { target: { service, env }, title: `${service}, ${env === "none" ? "no env tag" : env}` };
  } catch { return null; }
}
/** Views whose address stays when a resource is opened over them. */
const keepsHash = (hash: string) => !!(viewOf(hash) || onGrade(hash) || onSpend(hash) || buildHash(hash) || canvasOf(hash));
const typing = (t: EventTarget | null) => t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));

// Provider colours are tokens, named like the Kubernetes service for four of them.
const TILE_COLOUR: Partial<Record<CloudProvider, string>> = { aws: "eks", azure: "aks", gcp: "gke", oci: "oke" };

function EmptyState() {
  // Removing the last login must not hide what is still managed: code, plans and billed snapshots.
  const held = useEnvironments().data?.environments.length;
  // Accounts are added in Settings, which is the administrator's.
  const admin = useCan("omnikrux", "admin");
  return (
    <section className={`${styles.island} ${styles.empty}`} aria-label="Cloud">
      <h1 className={styles.sr}>Cloud</h1>
      <h2>{admin ? "Connect your first cloud" : "No cloud accounts yet"}</h2>
      {admin ? <>
        <p>Pick a provider. You enter read-only access in Settings and come back here.</p>
        <ul className={`${styles.plain} ${styles.tiles}`} aria-label="Providers">
          {(Object.entries(CLOUD_PROVIDERS) as [CloudProvider, typeof CLOUD_PROVIDERS[CloudProvider]][]).map(([id, p]) =>
            <li key={id}><a className={styles.provider} href="#/settings/cloud-accounts" style={{ "--c": `var(--${TILE_COLOUR[id] ?? id})` } as CSSProperties}
              aria-label={`Connect ${p.cloud}, needs ${p.credential.toLowerCase()}`} onClick={() => askToConnect(id)}>
              <b>{p.cloud}</b><span>{p.credential}</span></a></li>)}
        </ul>
      </> : <>
        <p>See, search and debug everything you run in {Object.values(CLOUD_PROVIDERS).map(p => p.cloud).join(", ")} in one place.</p>
        <p>Ask an OmniKrux administrator to connect a cloud account. Accounts are added in Settings, which is theirs.</p>
      </>}
      <p className={styles.hint}>Nothing in a cloud changes until you apply a plan.</p>
      {!!held && <p><a href="#/infra/build">See your environments in Build</a></p>}
    </section>
  );
}

export default function InfraApp() {
  const now = useNow(30_000);
  // What is drawn behind the canvas: the view it was opened from, or Overview after a reload.
  const [hash, setHash] = useState(() => (canvasOf(location.hash) ? "#/infra" : location.hash));
  const client = useQueryClient();
  const overview = useOverview();
  const missed = useMissedReads();
  const held = useEnvironments().data?.environments.length;
  // A person with only environment grants has no account-wide views.
  const viewer = useCan("infra", "viewer");
  const pending = useDecisions().data?.total ?? 0;
  const [text, setText] = useState("");
  const [look, setLook] = useState<string | null>(() => lookOf(location.hash));
  const [debounced, setDebounced] = useState("");
  const [cur, setCur] = useState(0);
  const [openId, setOpenId] = useState<string | null>(() => resourceHash(location.hash));
  const [note, setNote] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [path, setPath] = useState<{ n: number; a: End; b: End } | null>(null);
  const [lastPath, setLastPath] = useState<PathOut | null>(null);
  const [canvas, setCanvas] = useState(() => canvasOf(location.hash));
  useAssistantContext({ app: "infra", page: canvas ? "Canvas" : hash.split("/")[2] || "overview", ref: openId ? { kind: "resource", id: openId } : undefined, filters: { search: debounced } });
  const cameFrom = useRef(false);
  const mode = useMode();
  const input = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLElement | null>(null);

  useEffect(() => { const id = setTimeout(() => setDebounced(text.trim()), 150); return () => clearTimeout(id); }, [text]);
  const searching = debounced !== "" || look !== null;
  const search = useSearch(debounced, look, searching);
  const rows = useMemo(() => search.data?.groups.flatMap(g => g.resources) ?? [], [search.data]);
  useEffect(() => setCur(0), [search.data]);
  useEffect(() => { const r = rows[cur]; if (r) document.getElementById(`infra-r-${r.id}`)?.scrollIntoView?.({ block: "nearest" }); }, [cur, rows]);

  // `/` focuses the search from anywhere in the app, unless a field has the keys.
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || typing(e.target) || buildHash(location.hash)) return;
      e.preventDefault();
      const own = document.querySelector<HTMLInputElement>("[data-infra-search]");
      if (own) return own.focus();
      if (input.current) return input.current.focus();
      location.hash = "#/infra";
      setTimeout(() => input.current?.focus(), 0);
    };
    const onHash = () => {
      const next = canvasOf(location.hash);
      setCanvas(next);
      if (next) return;
      cameFrom.current = false;
      setHash(location.hash);
      setOpenId(resourceHash(location.hash));
      setPath(null);
      const l = lookOf(location.hash);
      if (l) { setLook(l); setText(""); setDebounced(""); } else if (location.hash === "#/infra") setLook(null);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("hashchange", onHash);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("hashchange", onHash); };
  }, []);

  // A sync that just finished makes the answers of earlier searches old.
  const syncing = overview.data?.accounts.some(a => a.state === "syncing") ?? false;
  const wasSyncing = useRef(false);
  useEffect(() => { if (wasSyncing.current && !syncing) for (const queryKey of [["infra", "search"], ["infra", "coverage"], GRADE_KEY]) void client.invalidateQueries({ queryKey }); wasSyncing.current = syncing; }, [syncing, client]);
  // A scan quicker than the poll never shows as syncing: its new time is the only sign.
  const read = overview.data && !syncing ? overview.data.accounts.map(a => a.updated_at).join() : null;
  const lastRead = useRef<string | null>(null);
  useEffect(() => { if (read === null) return; if (lastRead.current !== null && lastRead.current !== read) void client.invalidateQueries({ queryKey: GRADE_KEY }); lastRead.current = read; }, [read, client]);

  // A first scan opens its live view once; leaving it is final.
  const firstScan = overview.data?.accounts.find(a => a.state === "syncing" && !a.updated_at && a.provider === "aws")?.id;
  useEffect(() => {
    if (!viewer || !firstScan || location.hash !== "#/infra" || sessionStorage.getItem(`okx.infra.scan.${firstScan}`)) return;
    sessionStorage.setItem(`okx.infra.scan.${firstScan}`, "1");
    location.hash = "#/infra/scan";
  }, [viewer, firstScan]);

  const open = (id: string) => {
    // A click on a result leaves the focus on the page itself, which is no place to come back to.
    const el = document.activeElement as HTMLElement | null;
    // Only the first open: a link inside the panel is gone with the panel.
    if (!openId) opener.current = el?.matches('button, a, input, [role="button"]') ? el : input.current;
    setOpenId(id); if (!keepsHash(location.hash)) history.replaceState(null, "", `#/infra/resource/${encodeURIComponent(id)}`);
  };
  const close = () => {
    setOpenId(null);
    if (!keepsHash(location.hash)) history.replaceState(null, "", look ? `#/infra/look/${look}` : "#/infra");
    const back = opener.current;
    setTimeout(() => (back?.isConnected ? back : input.current)?.focus(), 0);
  };
  const dropLook = () => { if (lookOf(location.hash)) history.replaceState(null, "", "#/infra"); setLook(null); };
  const run = (q: string) => { dropLook(); setText(q); setDebounced(q); input.current?.focus(); };
  const clear = () => { setText(""); setDebounced(""); dropLook(); };
  const toggleCloud = (id: string) => {
    const token = `cloud:${id}`;
    const parts = text.split(/\s+/).filter(Boolean);
    setText((parts.includes(token) ? parts.filter(p => p !== token) : [...parts, token]).join(" "));
  };
  const doRefresh = (id: string | null) => {
    setRefreshing(true);
    setNote(null);
    refresh(id).catch(err => setNote(failure(err))).finally(() => { setRefreshing(false); void client.invalidateQueries({ queryKey: ["infra", "overview"] }); });
  };

  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { if (!rows.length) return; e.preventDefault(); setCur(c => Math.min(rows.length - 1, Math.max(0, c + (e.key === "ArrowDown" ? 1 : -1)))); }
    else if (e.key === "Enter") { if (rows[cur]) { e.preventDefault(); open(rows[cur].id); } }
    else if (e.key === "Escape") { if (text || look) { e.preventDefault(); e.stopPropagation(); clear(); } }
  };

  const o = overview.data;
  const building = buildHash(hash);
  const drifting = /^#\/infra\/drift(\?|$)/.test(hash);
  const grading = onGrade(hash);
  const spending = onSpend(hash);
  // The view bar scrolls sideways when narrow: keep the current view in sight on load, on change, when the drift count
  // widens it and when it is resized (a page scrollbar appearing narrows it).
  const showCurrent = useCallback((nav: HTMLElement | null) => {
    if (!nav) return;
    // Only the bar scrolls: scrollIntoView would also move the page, losing the user's place.
    const show = () => {
      const current = nav.querySelector("[aria-current]");
      if (!current) return;
      const bar = nav.getBoundingClientRect(), r = current.getBoundingClientRect();
      nav.scrollLeft += r.left < bar.left ? r.left - bar.left : Math.max(0, r.right - bar.right);
    };
    show();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(show);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [hash, pending]);
  // One rule for every tab: no account, no tabs. Build stays reachable while environments are still held (EmptyState links there).
  if (o && !o.has_logins && (!building || held === 0)) return <div className={styles.app}><EmptyState /></div>;

  // Before the first answer there is nothing true to show: no tabs and a search box that would then vanish.
  if (!o && overview.isPending) return <section className={styles.app} aria-label="Cloud"><h1 className={styles.sr}>Cloud</h1><p className={styles.hint} role="status">Loading Cloud…</p></section>;
  const view = viewOf(hash);
  const here = spending ? "spend" : grading ? "grade" : drifting ? "drift" : building ? "build" : view ? view.name : "";
  // Code mode's home is an environment's folder, so switching on Overview or the list goes there.
  const switchMode = (mode: Mode) => {
    setMode(mode);
    if (mode !== "code" || !/^(#\/infra(\/build)?)?$/.test(location.hash)) return;
    getJson<{ environments: Environment[] }>("/api/infra/environments").then(r => {
      const first = r.environments.find(e => e.from_cloud) ?? r.environments[0];
      if (first) location.hash = `#/infra/build/${encodeURIComponent(first.id)}`;
    }, () => undefined);
  };
  const views = (
    <><nav ref={showCurrent} className={styles.views} aria-label="Cloud views">
      {[["", "Overview"], ["inventory", "Inventory"], ["map", "Map"], ["coverage", "Coverage"], ["split", "Split"], ["code", "Write the code"], ["build", "Build"], ["drift", "Drift"], ["grade", "Grade"], ["spend", "Spend"]].filter(([id]) => viewer || !ACCOUNT_VIEWS.has(id)).map(([id, label]) =>
        <Fragment key={id}>
          {(id === "split" || id === "drift") && <span className={styles.vsep} aria-hidden="true" />}
          <a href={id ? `#/infra/${id}` : "#/infra"} aria-current={here === id ? "page" : undefined}>
            {label}
            {id === "drift" && pending > 0 && <span className={styles.count}> {pending}<span className={styles.sr}> to decide</span></span>}
          </a>
        </Fragment>)}
    </nav><span className={styles.modeWrap}>Show as<ModeToggle onChange={switchMode} /></span>
    {mode === "code" && !building && view?.name !== "code" && <p className={styles.codeNote} role="status">Code mode shows the code of a resource you open, and of an environment in Build.{viewer && <> <a href="#/infra/code">Write the code</a> for what is not written yet.</>}</p>}</>
  );
  const checkPath = (r: Resource) => setPath(p => ({ n: (p?.n ?? 0) + 1, ...endsFor(r) }));
  // The path drawer would lie over the canvas; its last answer is still drawn on it.
  const goCanvas = (target: CanvasTarget) => { setPath(null); setOpenId(null); cameFrom.current = true; location.hash = canvasHash(target); };
  const showCanvas = (r: Resource) => goCanvas({ resource: r.id });
  const closeCanvas = () => { if (cameFrom.current) history.back(); else location.hash = "#/infra"; };
  const dialogs = (
    <>
      {canvas && <Canvas key={JSON.stringify(canvas.target)} target={canvas.target} title={canvas.title} now={now} path={lastPath} onOpen={open} onClose={closeCanvas} />}
      {openId && <Inspector overlay key={openId} id={openId} now={now} onClose={close} onOpen={open} onCheckPath={checkPath} onCanvas={showCanvas} />}
      {path && <PathCheck key={path.n} start={path} now={now} onClose={() => setPath(null)} onOpen={open} onResult={setLastPath} />}
    </>
  );
  if (view) return (
    <section className={styles.app} aria-label="Cloud">
      <header className={styles.top}><h1 className={styles.sr}>Cloud</h1>{views}</header>
      {overview.isError && !o && <p className={styles.alert} data-tone="bad" role="alert"><span><b>Cloud could not be loaded.</b> {failure(overview.error)}</span><button type="button" className={styles.btn} onClick={() => void overview.refetch()}>Try again</button></p>}
      {overview.isPending && <p className={styles.hint} role="status">Loading Cloud…</p>}
      {o && (viewer || !ACCOUNT_VIEWS.has(view.name)
        ? <Discovery view={view} now={now} accounts={o.accounts} onCheckPath={checkPath} onCanvas={showCanvas} />
        : <p className={styles.hint}>Your access is for single environments, so this view is not available to you. <a href="#/infra/build">Open Build</a></p>)}
      {dialogs}
    </section>
  );
  if (drifting) return (
    <section className={styles.app} aria-label="Cloud">
      <header className={styles.top}><h1 className={styles.sr}>Cloud</h1>{views}</header>
      {o?.accounts.filter(a => a.state === "failed" && a.error).map(a => <ScanFailed key={a.id} a={a} now={now} />)}
      <Drift hash={hash} />
      {dialogs}
    </section>
  );
  if (spending) return (
    <section className={styles.app} aria-label="Cloud">
      <header className={styles.top}><h1 className={styles.sr}>Cloud</h1>{views}</header>
      <Suspense fallback={<Skeleton what="the spend" />}><Spend /></Suspense>
      {dialogs}
    </section>
  );
  if (grading) return (
    <section className={styles.app} aria-label="Cloud">
      <header className={styles.top}><h1 className={styles.sr}>Cloud</h1>{views}</header>
      {o?.accounts.filter(a => a.state === "failed" && a.error).map(a => <ScanFailed key={a.id} a={a} now={now} />)}
      <Grade accounts={o?.accounts ?? []} onOpen={open} />
      {dialogs}
    </section>
  );
  if (building) return (
    <section className={styles.app} aria-label="Cloud">
      <header className={styles.top}><h1 className={styles.sr}>Cloud</h1>{views}</header>
      {overview.isError && !o && <p className={styles.alert} data-tone="bad" role="alert"><span><b>Cloud could not be loaded.</b> {failure(overview.error)}</span><button type="button" className={styles.btn} onClick={() => void overview.refetch()}>Try again</button></p>}
      {overview.isPending && <p className={styles.hint} role="status">Loading Cloud…</p>}
      {o?.accounts.filter(a => a.state === "failed" && a.error).map(a => <ScanFailed key={a.id} a={a} now={now} />)}
      {o && <Build hash={hash} o={o} onResource={open} />}
      {dialogs}
    </section>
  );

  // The oldest successful sync is how fresh the whole picture is.
  const stamps = o?.accounts.map(a => a.updated_at) ?? [];
  const oldest = stamps.length && stamps.every(Boolean) ? stamps.reduce((a, b) => (a! < b! ? a : b)) : null;
  const unscanned = o?.accounts.some(a => a.state === "never") ?? false;
  const headline = !o ? "" : syncing ? "Syncing" : oldest ? `Synced ${ago(oldest, now)}${missed > 0 ? `, ${missed === 1 ? "1 read" : `${missed} reads`} failed` : ""}` : unscanned ? "First scan starting" : "Not synced yet";
  const chosenClouds = text.split(/\s+/);
  let index = -1;

  return (
    <section className={styles.app} aria-label="Cloud">
      <header className={styles.top}>
        <h1 className={styles.sr}>Cloud</h1>
        {views}
        {o && <span className={styles.sync} role="status"><i className={styles.dot} data-tone={syncing || missed > 0 || !o.accounts.every(a => a.current) ? "warn" : "ok"} />{headline}</span>}
        {o && <span className={styles.push}><GradeLink /></span>}
      </header>
      <div className={`${styles.island} ${styles.band}`}>
        <label className={styles.srch}>
          <svg className={styles.i} viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5" /><path d="M16 16l4.5 4.5" /></svg>
          <span className={styles.sr}>Search everything in your clouds</span>
          <input ref={input} type="text" role="combobox" aria-expanded={searching && rows.length > 0} aria-controls="infra-results" aria-autocomplete="list"
            aria-activedescendant={searching && rows[cur] ? `infra-r-${rows[cur].id}` : undefined} autoComplete="off" spellCheck={false}
            placeholder={o ? (o.accounts.some(a => a.updated_at) ? `Search ${o.totals.resources.toLocaleString()} resources` : "Nothing has been read yet") : "Search"}
            value={text} onChange={e => { setText(e.target.value); dropLook(); }} onKeyDown={onKey} />
          <kbd aria-hidden="true">/</kbd>
        </label>
        <div className={styles.chips}>
          <span>Cloud</span>
          {PROVIDERS.filter(p => o?.accounts.some(a => a.provider === p.id) || chosenClouds.includes(`cloud:${p.id}`)).map(p => <button key={p.id} type="button" className="okx-chip" aria-pressed={chosenClouds.includes(`cloud:${p.id}`)} onClick={() => toggleCloud(p.id)}>{p.label}</button>)}
          <span className={styles.sep} />
          <span>Try</span>
          {SUGGEST.map(s => <button key={s} type="button" className={styles.sug} onClick={() => run(s)}>{s}</button>)}
          <button type="button" className={`${styles.btn} ${styles.btnSm}`} onClick={() => setPath(p => ({ n: (p?.n ?? 0) + 1, a: null, b: null }))}>Can A reach B?</button>
        </div>
      </div>
      {note && <p className={styles.alert} data-tone="bad" role="alert">{note}</p>}
      {overview.isError && !o && <p className={styles.alert} data-tone="bad" role="alert"><span><b>Cloud could not be loaded.</b> {failure(overview.error)}</span><button type="button" className={styles.btn} onClick={() => void overview.refetch()}>Try again</button></p>}
      {overview.isPending && <p className={styles.hint} role="status">Loading Cloud…</p>}

      {searching ? (
        <div className={`${styles.island} ${styles.results}`}>
          <div className={styles.resHead}>
            <b>{look ? LOOK_LABEL[look] ?? "Needs a look" : "Results"}</b>
            {search.data && <span className={styles.hint} role="status">{search.data.total > SEARCH_LIMIT ? `Showing ${SEARCH_LIMIT} of ${search.data.total.toLocaleString()}, refine the search` : `${search.data.total.toLocaleString()} found`}</span>}
            <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.push}`} onClick={clear}>Clear search</button>
          </div>
          {look && LOOK_HOW[look] && <p className={styles.how}>{LOOK_HOW[look]}</p>}
          {search.data && search.data.stale_accounts.length > 0 && <p className={styles.alert} data-tone="warn">Not current: {search.data.stale_accounts.map(a => a.name).join(", ")}. Their rows are marked and may be out of date.</p>}
          {search.isError && <p className={styles.alert} data-tone="bad" role="alert"><span>{failure(search.error)}</span><button type="button" className={styles.btn} onClick={() => void search.refetch()}>Try again</button></p>}
          {search.isPending && <p className={styles.hint} role="status">Searching…</p>}
          {search.data && rows.length === 0 && <p className={styles.hint}>Nothing matches. Try a name, an IP address, a tag like env=prod or a type like type:database.</p>}
          <div id="infra-results" role="listbox" aria-label="Search results" className={styles.list}>
            {search.data?.groups.map(g => (
              <div key={g.service ?? "none"} role="group" aria-label={g.service ?? "Not in a service"}>
                <div className={styles.sec}>{g.service ?? "Not in a service"} {g.service && <small>suggested</small>}</div>
                {g.resources.map((r: Resource) => {
                  index += 1;
                  const mine = index;
                  return (
                    <div key={r.id} id={`infra-r-${r.id}`} role="option" aria-selected={mine === cur} className={styles.res} data-on={mine === cur || undefined}
                      onClick={() => { setCur(mine); open(r.id); }}>
                      <Mark provider={r.provider} />
                      <span><b>{r.name}</b><small>{rows.filter(x => x.name === r.name).length > 1 ? `${shortId(r)}, ` : ""}{r.type}{r.region ? `, ${r.region}` : ""}, {r.account}{r.ips.length ? `, ${r.ips[0]}` : ""}{r.reason ? `. ${r.reason}` : ""}</small></span>
                      <span className={styles.r}>
                        {r.expires && <span className={styles.badge} data-tone={daysLeft(r.expires, now).tone}>{daysLeft(r.expires, now).text}</span>}
                        {r.environment && <span>{r.environment}</span>}
                        {r.state && <span>{r.state}</span>}
                        {!r.current && <span className={styles.stale}>not current</span>}
                      </span>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </div>
      ) : o && (
        <>
        {viewer && o.code && <CodeBar code={o.code} now={now} />}
        <Attention o={o} now={now} onOpen={open} onLook={code => { setText(""); setDebounced(""); setLook(code); location.hash = `#/infra/look/${code}`; input.current?.focus(); }} />
        <div className={styles.grid}>
          <Grid o={o} syncing={syncing || unscanned} onSearch={run} onCanvas={(service, env) => goCanvas({ service, env })} />
          <Clouds o={o} now={now} refreshing={refreshing} onRefresh={doRefresh} />
          <Changes o={o} now={now} onOpen={open} />
        </div>
        </>
      )}
      {dialogs}
    </section>
  );
}
