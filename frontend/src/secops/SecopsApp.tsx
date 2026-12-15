import { useEffect, useState } from "react";
import { failure } from "../api/http";
import { useCan } from "../api/useCan";
import { Briefing, FindingsTable } from "./Briefing";
import { Connections } from "./Connections";
import { ConnectForm } from "./ConnectForm";
import { FindingPage } from "./FindingPage";
import { Layout, NotSetUp, type Page } from "./Layout";
import { AREAS, type AreaId } from "./model";
import { Empty, Head } from "./parts";
import { Repositories } from "./Repositories";
import {
  toConnection, toDetail, toFinding, toRepo, toScan, useAccept, useAddConnection, useChangeConnection, useConnectionRepos, useConnections,
  useFinding, useFindings, useOpenFix, useRepos, useScan, type ConnApi,
} from "./api";
import s from "./Secops.module.css";

const PAGES = ["overview", "findings", "repos", "connections", ...Object.keys(AREAS)] as Page[];
const parse = (hash: string): { page: Page; id?: string; finding?: string } => {
  const m = /^#\/secops\/([a-z]+)(?:\/([^/?]+))?/.exec(hash);
  if (m?.[1] === "finding" && m[2]) return { page: "findings", finding: decodeURIComponent(m[2]) };
  const page = PAGES.find(p => p === m?.[1]);
  return { page: page ?? "overview" };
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
  const operator = useCan("secops", "operator");
  const admin = useCan("secops", "admin");
  const conns = useConnections();
  const repos = useRepos();
  const open = useFindings("open");
  const scan = useScan();
  const connections: ConnApi[] = conns.data ?? [];
  const repoRows = (repos.data ?? []).map(r => toRepo(r, connections));
  const now = Date.now();
  const findings = (open.data?.findings ?? []).map(f => toFinding(f, now));
  const scanView = toScan(connections, repoRows.filter(r => r.score !== null).length);
  const loading = conns.isPending;

  let body;
  if (loading) body = <p role="status" className={s.tiny}>Loading...</p>;
  else if (conns.error) body = <Empty title="Security did not answer">{failure(conns.error)}</Empty>;
  else if (at.finding) body = <Finding id={at.finding} operator={operator} repoRows={repoRows} />;
  else if (at.page === "overview")
    body = <Briefing connected={connections.length > 0} scan={scanView} findings={findings} repos={repoRows} onOpen={id => (location.hash = `#/secops/finding/${id}`)} onConnect={() => go("connections")} onSeeAreas={() => go("images")} />;
  else if (at.page === "findings") body = <AllFindings />;
  else if (at.page === "repos") body = <Repositories repos={repoRows} />;
  else if (at.page === "connections") body = <ConnectionsPage conns={connections} admin={admin} />;
  else body = <NotSetUp area={at.page as AreaId} />;

  return (
    <Layout page={at.page} onPage={go} scan={scanView} canScan={operator && connections.length > 0}
      counts={{ findings: open.data ? findings.length : null, repos: repos.data ? repoRows.length : null }} onScan={() => scan.mutate(undefined)}>
      {scan.error && <p className={s.err} role="alert">{failure(scan.error)}</p>}
      {body}
    </Layout>
  );
}

const STATUSES = ["open", "accepted", "fixed", "gone"] as const;
function AllFindings() {
  const [status, setStatus] = useState<(typeof STATUSES)[number]>("open");
  const q = useFindings(status);
  const rows = (q.data?.findings ?? []).map(f => toFinding(f, Date.now()));
  return (
    <>
      <Head title="Findings" action={<div className={s.seg} role="group" aria-label="Status">{STATUSES.map(x => <button key={x} aria-pressed={status === x} onClick={() => setStatus(x)}>{x[0].toUpperCase() + x.slice(1)}</button>)}</div>}>
        Everything found in pipeline files and Dockerfiles, worst first.
      </Head>
      {q.isPending ? <p role="status" className={s.tiny}>Loading...</p> : rows.length ? <FindingsTable findings={rows} onOpen={id => (location.hash = `#/secops/finding/${id}`)} /> : <Empty title={`No ${status} findings`}>Nothing to show here.</Empty>}
      {q.data?.truncated && <p className={s.tiny}>Only the first 2000 are shown.</p>}
    </>
  );
}

function Finding({ id, operator, repoRows }: { id: string; operator: boolean; repoRows: ReturnType<typeof toRepo>[] }) {
  const q = useFinding(id);
  const fix = useOpenFix();
  const accept = useAccept();
  if (q.isPending) return <p role="status" className={s.tiny}>Loading...</p>;
  if (q.error || !q.data) return <Empty title="This finding is not available">{failure(q.error)}</Empty>;
  const f = q.data;
  const r = repoRows.find(x => x.name === f.repo?.full_name);
  const platform = r?.platform || "Platform";
  const err = fix.error ?? accept.error;
  return (
    <FindingPage f={toDetail(f, platform, r?.score ?? null, Date.now())} canFix={operator} canAccept={operator} today={new Date().toISOString().slice(0, 10)}
      busy={fix.isPending || accept.isPending} error={err ? failure(err) : null}
      onBack={() => go("overview")} onOpenFix={() => fix.mutate(id)}
      onAccept={a => accept.mutate({ id, ...a }, { onSuccess: () => go("overview") })} />
  );
}

function ConnectionsPage({ conns, admin }: { conns: ConnApi[]; admin: boolean }) {
  const [adding, setAdding] = useState(false);
  const add = useAddConnection();
  const change = useChangeConnection();
  return (
    <>
      {adding && admin && <ConnectForm busy={add.isPending} error={add.error ? failure(add.error) : null} onCancel={() => setAdding(false)} onSave={b => add.mutate(b, { onSuccess: () => setAdding(false) })} />}
      {conns.length > 0 && change.error && <p className={s.err} role="alert">{failure(change.error)}</p>}
      <ConnectionsList conns={conns} admin={admin} onConnect={() => setAdding(true)} onChange={change.mutate} />
    </>
  );
}

function ConnectionsList({ conns, admin, onConnect, onChange }: { conns: ConnApi[]; admin: boolean; onConnect: () => void; onChange: (c: { id: string; mode?: "all" | "chosen"; excluded?: string[]; chosen?: string[] }) => void }) {
  // Repos to tick come from the connection's own list; one query per connection in Chosen mode.
  const lists = useConnectionRepos(conns);
  const views = conns.map((c, i) => toConnection(c, lists[i]?.data ?? []));
  return (
    <Connections connections={views} canEdit={admin} onConnect={onConnect}
      onMode={(id, mode) => onChange({ id, mode })} onExclude={(id, excluded) => onChange({ id, excluded })}
      onChoose={(id, repo, on) => { const c = conns.find(x => x.id === id)!; onChange({ id, chosen: on ? [...c.chosen, repo] : c.chosen.filter(x => x !== repo) }); }} />
  );
}
