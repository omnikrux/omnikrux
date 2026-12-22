import { useAssistantContext } from "../features/shell/assistant";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { failure } from "../api/http";
import { useCan } from "../api/useCan";
import { useNeeds } from "../api/useNeeds";
import { Briefing, FindingsTable } from "./Briefing";
import type { Setup } from "./Home";
import { Connections } from "./Connections";
import { ConnectForm } from "./ConnectForm";
import { FindingPage } from "./FindingPage";
import type { Related } from "../design/Across";
import { Layout, type Page } from "./Layout";
import { SEVERITIES, type Severity } from "./model";
import { DetectionsScreen } from "./detections/DetectionsScreen";
import { SiemPage } from "./siem/SiemPage";
import { CodeScreen, ImageScreen, ImagesScreen, Registries, SettingsScreen, WhereScreen } from "./images/screens";
import { ExposureScreen, FixFirstBlock } from "./exposure/screens";
import { IdentityScreen } from "./identity/screens";
import { ClustersScreen } from "./clusters/screens";
import { shown, useClusterFindings, useClusters } from "./clusters/api";
import { Empty, Head } from "./parts";
import { PipelinesScreen } from "./pipelines/PipelinesScreen";
import { Repositories } from "./Repositories";
import {
  overviewSources, toConnection, toDetail, toFinding, toRepo, toScan, useAccept, useAddConnection, useChangeConnection, useConnectionRepos, useConnections, useRemoveConnection,
  useFinding, useFindings, useOpenFix, useReopen, useRepos, useScan, type ConnApi,
} from "./api";
import s from "./Secops.module.css";
import { useExposure, useFixFirst } from "./exposure/api";
import { useIdentity } from "./identity/api";
import { useImages } from "./images/api";
import type { Gap } from "../design/Coverage";

const PAGES = ["overview", "findings", "images", "code", "where", "pipelines", "repos", "connections", "settings", "clusters", "exposure", "identity", "siem", "detections"] as Page[];
// A hand-edited address with a broken % escape falls back to the overview instead of crashing.
const parse = (hash: string) => { try { return read(hash); } catch { return { page: "overview" as Page }; } };
const read = (hash: string): { page: Page; id?: string; finding?: string; pipeline?: [string, string]; severity?: Severity } => {
  const m = /^#\/secops\/([a-z]+)(?:\/([^/?]+))?/.exec(hash);
  if (m?.[1] === "finding" && m[2]) return { page: "findings", finding: decodeURIComponent(m[2]) };
  if (m?.[1] === "image" && m[2]) return { page: "image", id: decodeURIComponent(m[2]) };
  if (m?.[1] === "where") return { page: "where", id: m[2] ? decodeURIComponent(m[2]) : "" };
  const one = /^#\/secops\/pipeline\/([^/?]+)\/([^/?]+)/.exec(hash);
  if (one) return { page: "pipelines", pipeline: [decodeURIComponent(one[1]), decodeURIComponent(one[2])] };
  const page = PAGES.find(p => p === m?.[1]);
  const severity = SEVERITIES.find(k => new RegExp(`[?&]severity=${k}(?:&|$)`).test(hash));
  return { page: page ?? "overview", severity };
};
const go = (page: Page) => { location.hash = `#/secops/${page}`; };

export default function SecopsApp() {
  const [hash, setHash] = useState(() => location.hash);
  useEffect(() => {
    const on = () => setHash(location.hash);
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  const at = parse(hash);
  useAssistantContext({ app: "secops", page: at.page });
  const operator = useCan("secops", "operator");
  const admin = useCan("secops", "admin");
  const conns = useConnections();
  const connections: ConnApi[] = conns.data ?? [];
  const running = connections.some(c => c.scan?.state === "running" || c.scan?.state === "waiting");
  const repos = useRepos(running);
  const open = useFindings("open", running);
  const scan = useScan();
  // One last read when a scan ends, so the page does not stop on a half-finished picture.
  const qc = useQueryClient();
  const was = useRef(false);
  useEffect(() => { if (was.current && !running) void qc.invalidateQueries({ queryKey: ["secops"] }); was.current = running; }, [running, qc]);
  const repoRows = (repos.data ?? []).map(r => toRepo(r, connections));
  const now = Date.now();
  const cl = useClusters(), clf = useClusterFindings();
  const findings = (open.data?.findings ?? []).map(f => toFinding(f, now, clusterNames(cl.data)));
  const scanView = toScan(connections, repoRows.filter(r => r.score !== null).length);
  const loading = conns.isPending;
  const identity = useIdentity(), exposure = useExposure(), images = useImages(), fixFirst = useFixFirst();
  const down: Gap[] = ([["Clusters", "clusters", cl], ["Identity", "identity", identity], ["Exposure", "exposure", exposure], ["Fix first", "exposure", fixFirst], ["Images", "images", images]] as const)
    .flatMap(([name, page, q]) => q.error ? [{ name, why: failure(q.error), href: `#/secops/${page}`, kind: "unreachable" as const }] : []);
  // Only once every answer is in: a source still loading is not a source that was read.
  const sources = repos.data && open.data && [cl, identity, exposure, images].every(q => q.data || q.error)
    ? overviewSources(repos.data, connections, cl.data?.clusters ?? [], { places: identity.data?.places, exposure: exposure.data?.sources, images: images.data?.not_checked, down }) : undefined;

  // Set up is what a source has to read at all; a source that failed to answer counts as set up, so it shows as not read.
  const setup: Setup | undefined = sources && {
    Code: connections.length > 0, Clusters: !!cl.error || (cl.data?.clusters?.length ?? 0) > 0, Identity: !!identity.error || (identity.data?.places?.length ?? 0) > 0,
    Exposure: !!exposure.error || !!exposure.data?.sources?.repos?.read || !!exposure.data?.sources?.clusters?.length || !!exposure.data?.sources?.clouds?.length,
    Images: !!images.error || (images.data?.images?.length ?? 0) > 0 || (images.data?.registries ?? 0) > 0,
  };
  const needs = useNeeds("secops", "operator", "Security");
  const noScan = needs ?? (conns.data?.length === 0 ? "Add a connection first, on the Connections page." : null);
  const readOf = sources && { total: sources.total, read: sources.total - sources.gaps.filter(g => g.kind !== "partly").reduce((n, g) => n + (g.n ?? 1), 0) };
  let body;
  if (loading) body = at.page === "overview" && !at.finding ? <Briefing admin={admin} scan={scanView} top={<FixFirstBlock operator={operator} />} /> : <p role="status" className={s.tiny}>Loading...</p>;
  else if (conns.error || repos.error || open.error) body = <Empty title="Security did not answer">{failure(conns.error ?? repos.error ?? open.error)}</Empty>;
  else if (at.finding) body = <Finding id={at.finding} operator={operator} repoRows={repoRows} />;
  else if (at.page === "overview")
    body = <Briefing admin={admin} scan={scanView} findings={open.data ? findings : undefined} truncated={open.data?.truncated} sources={sources} setup={setup} top={<FixFirstBlock operator={operator} />} />;
  else if (at.page === "findings") body = <AllFindings poll={running} severity={at.severity} />;
  else if (at.page === "images") body = <ImagesScreen />;
  else if (at.page === "image") body = <ImageScreen id={at.id!} operator={operator} />;
  else if (at.page === "clusters") body = <ClustersScreen operator={operator} />;
  else if (at.page === "exposure") body = <ExposureScreen operator={operator} />;
  else if (at.page === "identity") body = <IdentityScreen operator={operator} />;
  else if (at.page === "code") body = <CodeScreen operator={operator} />;
  else if (at.page === "where") body = <WhereScreen query={at.id ?? ""} />;
  else if (at.page === "settings") body = <SettingsScreen admin={admin} />;
  else if (at.page === "pipelines") body = <PipelinesScreen at={at.pipeline} scanning={running} />;
  else if (at.page === "repos") body = <Repositories repos={repoRows} failed={scanView.state === "idle" ? scanView.failed : null} />;
  else if (at.page === "connections") body = <ConnectionsPage conns={connections} admin={admin} />;
  else if (at.page === "siem") body = <SiemPage admin={admin} />;
  else if (at.page === "detections") body = <DetectionsScreen operator={operator} admin={admin} />;

  return (
    <Layout page={at.page} scan={scanView} canScan={operator && connections.length > 0} why={noScan} read={readOf} admin={admin}
      counts={{ findings: connections.length && open.data ? findings.length : null, repos: connections.length && repos.data ? repoRows.length : null,
        // Nothing to read from yet: no number, so the menu says it is not set up instead of showing a zero.
        clusters: cl.data && clf.data && (!cl.data.no_cluster || cl.data.sources.repos > 0 || clf.data.findings.some(shown)) ? `${clf.data.findings.filter(shown).length}${clf.data.truncated ? "+" : ""}` : null }} onScan={() => scan.mutate(undefined)}>
      {scan.error && <p className={s.err} role="alert">{failure(scan.error)}</p>}
      {body}
    </Layout>
  );
}

const clusterNames = (d?: { clusters: { id: string; name: string }[] }) => new Map(d?.clusters?.map(c => [c.id, c.name]));
const STATUSES = ["open", "accepted", "fixed", "gone"] as const;
function AllFindings({ poll, severity }: { poll: boolean; severity?: Severity }) {
  const [status, setStatus] = useState<(typeof STATUSES)[number]>("open");
  const q = useFindings(status, poll);
  const names = clusterNames(useClusters().data);
  const rows = (q.data?.findings ?? []).map(f => toFinding(f, Date.now(), names)).filter(f => !severity || f.severity === severity);
  const pick = (k?: Severity) => { location.hash = k ? `#/secops/findings?severity=${k}` : "#/secops/findings"; };
  return (
    <>
      <Head title="Findings" action={<>
        <div className={s.seg} role="group" aria-label="Severity">{[undefined, ...SEVERITIES].map(k => <button key={k ?? "all"} aria-pressed={severity === k} onClick={() => pick(k)}>{k ? k[0].toUpperCase() + k.slice(1) : "All"}</button>)}</div>
        <div className={s.seg} role="group" aria-label="Status">{STATUSES.map(x => <button key={x} aria-pressed={status === x} onClick={() => setStatus(x)}>{x[0].toUpperCase() + x.slice(1)}</button>)}</div>
      </>}>
        Everything Security found, worst first.
      </Head>
      {q.error ? <Empty title="Security did not answer">{failure(q.error)}</Empty> : q.isPending ? <p role="status" className={s.tiny}>Loading...</p> : rows.length ? <FindingsTable findings={rows} onOpen={id => (location.hash = `#/secops/finding/${id}`)} /> : <Empty title={`No ${severity ? `${severity} ` : ""}${status} findings`}>Nothing to show here.</Empty>}
      {q.data?.truncated && <p className={s.tiny}>Only the first 2000 are shown.</p>}
    </>
  );
}

function Finding({ id, operator, repoRows }: { id: string; operator: boolean; repoRows: ReturnType<typeof toRepo>[] }) {
  const q = useFinding(id);
  const names = clusterNames(useClusters().data);
  const fix = useOpenFix();
  const accept = useAccept();
  const reopen = useReopen();
  if (q.isPending) return <p role="status" className={s.tiny}>Loading...</p>;
  if (q.error || !q.data) return <Empty title="This finding is not available">{failure(q.error)}</Empty>;
  const f = q.data;
  const r = repoRows.find(x => x.name === f.repo?.full_name);
  const platform = r?.platform ?? "";
  const err = fix.error ?? accept.error ?? reopen.error;
  // A live finding's place is <namespace>/<Kind>/<name>; its cluster is in the target.
  const [namespace, workload_kind, name] = (f.place ?? "").split("/").slice(-3);
  const cluster = f.target?.cluster;
  const across: Related | null = cluster ? (name ? { kind: "workload", cluster, namespace, name, workload_kind } : { kind: "cluster", cluster }) : null;
  return (
    <FindingPage across={across} f={{ ...toDetail(f, platform, r?.score ?? null, Date.now(), names), prRepo: repoRows.find(x => x.id === f.target?.fix_repo)?.name }} canFix={operator} canAccept={operator} today={new Date().toISOString().slice(0, 10)}
      busy={fix.isPending || accept.isPending || reopen.isPending} error={err ? failure(err) : null}
      onBack={() => go("overview")} onOpenFix={() => fix.mutate(id)} onReopen={() => reopen.mutate(id)}
      onAccept={a => accept.mutate({ id, ...a }, { onSuccess: () => go("overview") })} />
  );
}

function ConnectionsPage({ conns, admin }: { conns: ConnApi[]; admin: boolean }) {
  const [adding, setAdding] = useState(false);
  const add = useAddConnection();
  const change = useChangeConnection();
  const remove = useRemoveConnection();
  const writeError = change.error ?? remove.error;
  return (
    <>
      {conns.length > 0 && change.error && <p className={s.err} role="alert">{failure(change.error)}</p>}
      <ConnectionsList conns={conns} admin={admin} busy={change.isPending || remove.isPending} writeError={writeError ? failure(writeError) : null}
        onDialogClose={() => { change.reset(); remove.reset(); }} onRemove={(id, done) => remove.mutate(id, { onSuccess: done })}
        onConnect={() => setAdding(true)} onChange={(b, done) => change.mutate(b, { onSuccess: done })} />
      {adding && admin && <ConnectForm busy={add.isPending} error={add.error ? failure(add.error) : null} onCancel={() => { add.reset(); setAdding(false); }} onSave={b => add.mutate(b, { onSuccess: () => setAdding(false) })} />}
      <Registries admin={admin} />
    </>
  );
}

type Change = { id: string; name?: string; token?: string; mode?: "all" | "chosen"; excluded?: string[]; chosen?: string[] };
function ConnectionsList({ conns, admin, busy, writeError, onConnect, onChange, onRemove, onDialogClose }: { conns: ConnApi[]; admin: boolean; busy: boolean; writeError: string | null; onConnect: () => void; onChange: (c: Change, done?: () => void) => void; onRemove: (id: string, done: () => void) => void; onDialogClose: () => void }) {
  // Repos to tick come from the connection's own list; one query per connection in Chosen mode.
  const lists = useConnectionRepos(conns);
  const views = conns.map((c, i) => toConnection(c, lists[i]?.data ?? []));
  return (
    <Connections connections={views} canEdit={admin} busy={busy} onConnect={onConnect}
      writeError={writeError} onRemove={onRemove} onDialogClose={onDialogClose} onEdit={(id, b, done) => onChange({ id, ...b }, done)}
      onMode={(id, mode) => onChange({ id, mode })} onExclude={(id, excluded) => onChange({ id, excluded })}
      onChoose={(id, repo, on) => { const c = conns.find(x => x.id === id)!; onChange({ id, chosen: on ? [...c.chosen, repo] : c.chosen.filter(x => x !== repo) }); }} />
  );
}
