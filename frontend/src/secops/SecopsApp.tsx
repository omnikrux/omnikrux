import { useAssistantContext } from "../features/shell/assistant";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { failure } from "../api/http";
import { ChangedNotice, isChanged, isGone } from "../api/Changed";
import { useCan } from "../api/useCan";
import { useNeeds } from "../api/useNeeds";
import { Briefing } from "./Briefing";
import { AllFindings } from "./FindingsList";
import type { Setup } from "./Home";
import { Connections } from "./Connections";
import { ConnectForm } from "./ConnectForm";
import { FindingPage } from "./FindingPage";
import type { Related } from "../design/Across";
import { Layout, type Page } from "./Layout";
import { DetectionsScreen } from "./detections/DetectionsScreen";
import { SiemPage } from "./siem/SiemPage";
import { CodeScreen, ImageScreen, ImagesScreen, Registries, SettingsScreen, WhereScreen } from "./images/screens";
import { ExposureScreen, FixFirstBlock } from "./exposure/screens";
import { IdentityScreen } from "./identity/screens";
import { ClustersScreen } from "./clusters/screens";
import { shown, useClusterFindings, useClusters } from "./clusters/api";
import { Empty } from "./parts";
import { PipelinesScreen } from "./pipelines/PipelinesScreen";
import { Repositories } from "./Repositories";
import {
  overviewSources, toConnection, toDetail, toFinding, toRepo, toScan, useAccept, useAddConnection, useChangeConnection, useConnectionRepos, useConnections, useRemoveConnection,
  useFinding, useFindings, useOpenFix, useOwner, useReopen, useRepos, useScan, useScanState, type ConnApi,
} from "./api";
import s from "./Secops.module.css";
import { useExposure } from "./exposure/api";
import { useIdentity } from "./identity/api";
import { useImages } from "./images/api";
import type { Gap } from "../design/Coverage";

const PAGES = ["overview", "findings", "images", "code", "where", "pipelines", "repos", "connections", "settings", "clusters", "exposure", "identity", "siem", "detections"] as Page[];
// A hand-edited address with a broken % escape falls back to the overview instead of crashing.
const parse = (hash: string) => { try { return read(hash); } catch { return { page: "overview" as Page, params: new URLSearchParams() }; } };
const read = (hash: string): { page: Page; id?: string; finding?: string; pipeline?: [string, string]; params: URLSearchParams } => {
  const params = new URLSearchParams(hash.split("?")[1] ?? "");
  const m = /^#\/secops\/([a-z]+)(?:\/([^/?]+))?/.exec(hash);
  if (m?.[1] === "finding" && m[2]) return { page: "findings", finding: decodeURIComponent(m[2]), params };
  if (m?.[1] === "image" && m[2]) return { page: "image", id: decodeURIComponent(m[2]), params };
  if (m?.[1] === "where") return { page: "where", id: m[2] ? decodeURIComponent(m[2]) : "", params };
  const one = /^#\/secops\/pipeline\/([^/?]+)\/([^/?]+)/.exec(hash);
  if (one) return { page: "pipelines", pipeline: [decodeURIComponent(one[1]), decodeURIComponent(one[2])], params };
  const page = PAGES.find(p => p === m?.[1]);
  return { page: page ?? "overview", params };
};
const NAMES: Partial<Record<Page, string>> = { overview: "Overview", findings: "Findings", images: "Images", code: "Code", where: "Where is it running?", pipelines: "Pipelines", repos: "Repositories", clusters: "Clusters", exposure: "Exposure", identity: "Identity", siem: "SIEM", detections: "Detections", connections: "Connections", settings: "Settings" };

export default function SecopsApp() {
  const [hash, setHash] = useState(() => location.hash);
  useEffect(() => {
    const on = () => setHash(location.hash);
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  const at = parse(hash);
  // The page you opened a finding from, filters and all, is the way back.
  const from = useRef("#/secops/overview");
  useEffect(() => { if (!/^#\/secops\/finding\//.test(hash)) from.current = hash; }, [hash]);
  useAssistantContext({ app: "secops", page: at.page });
  const operator = useCan("secops", "operator");
  const admin = useCan("secops", "admin");
  const conns = useConnections();
  const connections: ConnApi[] = conns.data ?? [];
  const state = useScanState().data;
  const running = state?.live?.state === "running" || connections.some(c => c.scan?.state === "running" || c.scan?.state === "waiting");
  const repos = useRepos(running);
  const open = useFindings("open", running);
  const scan = useScan();
  // One last read when a scan ends, so the page does not stop on a half-finished picture.
  const qc = useQueryClient();
  const was = useRef(false);
  useEffect(() => { if (was.current && !running) void qc.invalidateQueries({ queryKey: ["secops"] }); was.current = running; }, [running, qc]);
  // A background try can start and end between two polls, so a new finish time reads everything again too.
  const ended = state ? state.live?.finished_at ?? null : undefined;
  const seen = useRef(ended);
  useEffect(() => { if (seen.current !== undefined && seen.current !== ended) void qc.invalidateQueries({ queryKey: ["secops"] }); seen.current = ended; }, [ended, qc]);
  const repoRows = (repos.data ?? []).map(r => toRepo(r, connections));
  const now = Date.now();
  const cl = useClusters(), clf = useClusterFindings();
  const findings = (open.data?.findings ?? []).map(f => toFinding(f, now, clusterNames(cl.data)));
  const scanView = toScan(connections, repoRows.filter(r => r.score !== null).length, state?.live);
  const loading = conns.isPending;
  const identity = useIdentity(), exposure = useExposure(), images = useImages();
  const down: Gap[] = ([["Clusters", "clusters", cl], ["Identity", "identity", identity], ["Exposure", "exposure", exposure], ["Images", "images", images]] as const)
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
  const noScan = needs ?? (state?.can_scan === false ? "Connect a Git platform, add a registry, join a cluster or add a cloud account first." : null);
  let body;
  if (loading) body = at.page === "overview" && !at.finding ? <Briefing admin={admin} scan={scanView} top={<FixFirstBlock operator={operator} />} /> : <p role="status" className={s.tiny}>Loading...</p>;
  else if (conns.error || repos.error || open.error) body = <Empty title="Security did not answer">{failure(conns.error ?? repos.error ?? open.error)}</Empty>;
  else if (at.finding) body = <Finding id={at.finding} operator={operator} repoRows={repoRows} from={from.current} />;
  else if (at.page === "overview")
    body = <Briefing admin={admin} scan={scanView} findings={open.data ? findings : undefined} truncated={open.data?.truncated} sources={sources} setup={setup} top={<FixFirstBlock operator={operator} />} />;
  else if (at.page === "findings") body = <AllFindings poll={running} params={at.params} />;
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
    <Layout page={at.page} scan={scanView} canScan={operator && !!state?.can_scan} why={noScan} admin={admin}
      counts={{ findings: connections.length && open.data ? findings.length : null, repos: connections.length && repos.data ? repoRows.length : null,
        // Nothing to read from yet: no number, so the menu says it is not set up instead of showing a zero.
        clusters: cl.data && clf.data && (!cl.data.no_cluster || cl.data.sources.repos > 0 || clf.data.findings.some(shown)) ? `${clf.data.findings.filter(shown).length}${clf.data.truncated ? "+" : ""}` : null }} onScan={() => scan.mutate(undefined)}>
      {scan.error && <p className={s.err} role="alert">{failure(scan.error)}</p>}
      {body}
    </Layout>
  );
}

const clusterNames = (d?: { clusters: { id: string; name: string }[] }) => new Map(d?.clusters?.map(c => [c.id, c.name]));
function Finding({ id, operator, repoRows, from }: { id: string; operator: boolean; repoRows: ReturnType<typeof toRepo>[]; from: string }) {
  const q = useFinding(id);
  const names = clusterNames(useClusters().data);
  const fix = useOpenFix();
  const accept = useAccept();
  const reopen = useReopen();
  const owner = useOwner();
  if (q.isPending) return <p role="status" className={s.tiny}>Loading...</p>;
  if (q.error || !q.data) return <Empty title="This finding is not available">{failure(q.error)}</Empty>;
  const f = q.data;
  const r = repoRows.find(x => x.name === f.repo?.full_name);
  const platform = r?.platform ?? "";
  const err = fix.error ?? accept.error ?? reopen.error ?? owner.error;
  // A new action clears what the last one said, so an old error does not outlive a success.
  const act = <A,>(m: { mutate: (a: A) => void }, a: A) => { for (const x of [fix, accept, reopen, owner]) x.reset(); m.mutate(a); };
  const back = { href: from, label: NAMES[parse(from).page] ?? "Overview" };
  // A live finding's place is <namespace>/<Kind>/<name>; its cluster is in the target.
  const [namespace, workload_kind, name] = (f.place ?? "").split("/").slice(-3);
  const cluster = f.target?.cluster;
  const across: Related | null = cluster ? (name ? { kind: "workload", cluster, namespace, name, workload_kind } : { kind: "cluster", cluster }) : null;
  return (
    <FindingPage across={across} f={{ ...toDetail(f, platform, r?.score ?? null, Date.now(), names), prRepo: repoRows.find(x => x.id === f.target?.fix_repo)?.name }} canFix={operator} canAccept={operator} today={new Date().toISOString().slice(0, 10)}
      busy={fix.isPending || accept.isPending || reopen.isPending || owner.isPending} error={err ? failure(err) : null} back={back}
      onOpenFix={() => act(fix, id)} onReopen={() => act(reopen, id)} onOwner={a => act(owner, { id, ...a })}
      onAccept={a => act(accept, { id, ...a })} />
  );
}

function ConnectionsPage({ conns, admin }: { conns: ConnApi[]; admin: boolean }) {
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const add = useAddConnection();
  const change = useChangeConnection();
  const remove = useRemoveConnection();
  const writeError = change.error ?? remove.error;
  return (
    <>
      {conns.length > 0 && change.error && (isChanged(change.error)
        // the write already refreshed the list: loading the saved one is closing this, then trying again
        ? <ChangedNotice error={change.error} onLoad={() => change.reset()} busy={change.isPending} />
        : <p className={s.err} role="alert">{failure(change.error)}</p>)}
      <ConnectionsList conns={conns} admin={admin} busy={change.isPending || remove.isPending} writeError={writeError ? failure(writeError) : null} writeGone={isGone(change.error)}
        onDialogClose={() => { change.reset(); remove.reset(); }} reread={() => void qc.invalidateQueries({ queryKey: ["secops"] })} onRemove={(id, done) => remove.mutate(id, { onSuccess: done })}
        onConnect={() => setAdding(true)} onChange={(b, done) => change.mutate(b, { onSuccess: done })} />
      {adding && admin && <ConnectForm busy={add.isPending} error={add.error ? failure(add.error) : null} onCancel={() => { add.reset(); setAdding(false); }} onSave={b => add.mutate(b, { onSuccess: () => setAdding(false) })} />}
      <Registries admin={admin} />
    </>
  );
}

type Change = { id: string; name?: string; token?: string; mode?: "all" | "chosen"; excluded?: string[]; chosen?: string[]; version?: string };
function ConnectionsList({ conns, admin, busy, writeError, writeGone, onConnect, onChange, onRemove, onDialogClose, reread }: { reread: () => void; conns: ConnApi[]; admin: boolean; busy: boolean; writeError: string | null; writeGone: boolean; onConnect: () => void; onChange: (c: Change, done?: () => void) => void; onRemove: (id: string, done: () => void) => void; onDialogClose: () => void }) {
  // Repos to tick come from the connection's own list; one query per connection in Chosen mode.
  const lists = useConnectionRepos(conns);
  const views = conns.map((c, i) => ({
    ...toConnection(c, lists[i]?.data ?? []),
    reposUnread: lists[i]?.data ? undefined : lists[i]?.error ? `The repo list could not be read. ${failure(lists[i].error)}` : "Loading...",
  }));
  const stamp = (id: string) => conns.find(x => x.id === id)?.version;
  return (
    <Connections connections={views} canEdit={admin} busy={busy} onConnect={onConnect}
      writeError={writeError} writeGone={writeGone} onRemove={onRemove} onDialogClose={onDialogClose} reread={reread} onEdit={(id, b, done) => onChange({ id, ...b }, done)}
      onMode={(id, mode) => onChange({ id, mode, version: stamp(id) })} onExclude={(id, excluded, done) => onChange({ id, excluded, version: stamp(id) }, done)}
      onChoose={(id, repo, on) => { const c = conns.find(x => x.id === id)!; onChange({ id, chosen: on ? [...c.chosen, repo] : c.chosen.filter(x => x !== repo), version: c.version }); }} />
  );
}
