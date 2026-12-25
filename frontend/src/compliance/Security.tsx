import { OpenIn } from "./OpenIn";
import { useInstalled } from "../features/shell/installedApps";
import type { ReactNode } from "react";
import { Coverage, type Gap } from "../design/Coverage";
import { useEvidence, useProcess, type AuditReport, type ClusterRead, type Part, type SecopsArea, type SecopsFact, type SecopsSummary, type SecretReport, type SecurityRead, type Trivy, type Unread } from "./api";
import s from "./Compliance.module.css";
import { day, Load, when } from "./Process";

// The Security area: what the latest scan read of each cluster (through the Kubernetes app) and of the Cloud grade, as it was kept.
export const SECURITY = ["vulnerabilities", "certificates", "secrets", "cloud"] as const;
export type SecurityPage = (typeof SECURITY)[number];
export const SECURITY_TITLE: Record<SecurityPage, string> = { vulnerabilities: "Vulnerabilities", certificates: "Certificates", secrets: "Secrets", cloud: "Cloud grade" };
const LEDE: Record<SecurityPage, string> = {
  vulnerabilities: "What Trivy Operator found in each cluster: images with critical or high vulnerabilities, configuration checks that fail, and secrets inside images. OmniKrux only reads the reports; it never changes the cluster for these checks.",
  certificates: "Every TLS Secret's certificate and every cert-manager Certificate, the soonest to expire first. Only the certificate is read, never its private key.",
  secrets: "The Secrets that hold a credential, oldest first. Only their names, types and ages are read, never a value.",
  cloud: "The Cloud app's security findings for each account, as the Cloud app graded them. Compliance shows the grade as it is and never grades again.",
};
const DAY = 86_400_000;
const daysSince = (iso: string) => Math.floor((Date.now() - Date.parse(iso)) / DAY);
const OLD_DAYS = 2; // a read older than this is not current

function Empty({ title, children }: { title: string; children: ReactNode }) {
  return <div className={s.empty}><b>{title}</b><p>{children}</p></div>;
}

// The summary page, once Security answers. "Security is on" is read from the latest scan: its facts hold the summary, an error, or nothing.
export const SUMMARY = "security" as const;
export const isSummary = (f: SecopsFact | null | undefined): f is SecopsSummary => !!f && "areas" in f;
export function useSecops() {
  const p = useProcess();
  const e = useEvidence(p.data?.scan?.id);
  const fact = e.data?.facts.secops;
  return { summary: isSummary(fact) ? fact : null };
}

export function Security({ page }: { page: SecurityPage | typeof SUMMARY }) {
  const q = useProcess();
  const head = <div className={s.head}><h2>{page === SUMMARY ? "Security" : SECURITY_TITLE[page]}</h2></div>;
  return (
    <Load q={q} what="The latest scan">{() => {
      const scan = q.data?.scan;
      if (!scan) return <section className={s.island}>{head}<p className={s.lede}>{page === SUMMARY ? SUMMARY_LEDE : LEDE[page]}</p><Empty title="Nothing has been read yet">The scan on the <a href="#/compliance">Overview</a> reads every cluster and the Cloud grade.</Empty></section>;
      return page === SUMMARY ? <Summary id={scan.id} /> : <Read id={scan.id} page={page} head={head} />;
    }}</Load>
  );
}

function Read({ id, page, head }: { id: string; page: SecurityPage; head: ReactNode }) {
  const q = useEvidence(id);
  return (
    <Load q={q} what="The scan">{() => {
      const scan = q.data!;
      const read = scan.facts.security;
      return (
        <>
          <section className={s.island}>
            {head}
            <p className={s.lede}>{LEDE[page]}</p>
            <p className={s.hint}>Read by the scan of {when(scan.finished_at)}. <a href={`#/compliance/scans/${encodeURIComponent(id)}`}>See this scan's evidence</a></p>
            {scan.facts.secops && "error" in scan.facts.secops && <p className={s.hint}>Security is not answering, showing what Kubernetes and Cloud report.</p>}
          </section>
          {!read ? <section className={s.island}><Empty title="This scan read no security summaries">Scan again on the Overview to read them.</Empty></section>
            : page === "cloud" ? <Cloud read={read.cloud} /> : <Clusters read={read} page={page} />}
        </>
      );
    }}</Load>
  );
}

const SUMMARY_LEDE = "What the Security app found, as counts. Compliance reads only the counts and never changes anything in Security. This helps you meet your own targets for fixing findings; it is not a certificate.";
// Each area's label and the Security page that lists it .
const AREA: Record<string, [string, string]> = {
  cicd: ["Pipelines", "pipelines"], dockerfile: ["Dockerfiles", "repos"], platform: ["Code platforms", "repos"], identity: ["Identity", "identity"], runs: ["Pipeline runs", "pipelines"],
  images: ["Images", "images"], code: ["Code", "code"], clusters: ["Clusters", "clusters"], exposure: ["Exposure", "exposure"],
  siem: ["SIEM", "siem"], detections: ["Detections", "detections"],
};
const LEVELS = ["critical", "high", "medium", "low"] as const;

// What Security could not read: the word for it, its Security page and the areas it feeds.
const UNREAD: Record<Unread | "platforms", [string, string, string, string[]]> = {
  platforms: ["code platform", "code platforms", "connections", ["cicd", "dockerfile", "platform", "runs", "code"]],
  repos: ["repository", "repositories", "repos", ["cicd", "dockerfile", "platform", "runs", "code"]],
  clusters: ["cluster", "clusters", "clusters", ["clusters"]],
  identity: ["identity place", "identity places", "identity", ["identity"]],
  exposure: ["exposure source", "exposure sources", "exposure", ["exposure"]],
  detections: ["detection source", "detection sources", "detections", ["detections"]],
};
const unreadOf = (f: SecopsSummary) => (Object.keys(UNREAD) as (keyof typeof UNREAD)[])
  .map(k => [k, (k === "platforms" ? f.connections_stale : f.unread?.[k]) ?? 0] as const).filter(([, n]) => n > 0);

function Row({ a, unread }: { a: SecopsArea; unread: boolean }) {
  const [label, page] = AREA[a.area] ?? [a.area, "findings"];
  const total = LEVELS.reduce((n, k) => n + a.open[k], 0);
  return (
    <li className={s.li}>
      <span className={s.badge} data-g={a.open.critical ? "blocks" : total || unread || !a.last_scan_at ? "warn" : "done"}>{a.open.critical ? `${a.open.critical} critical` : total ? `${total} open` : !a.last_scan_at ? "Not scanned" : unread ? "Not all read" : "Clear"}</span>
      <span>
        <b>{label}</b>
        <span className={s.count}>{LEVELS.map(k => `${a.open[k]} ${k}`).join(", ")}{a.overdue > 0 && `, ${a.overdue} overdue`}</span>
      </span>
      <span className={s.r}>{a.last_scan_at ? `Scanned ${when(a.last_scan_at)}` : "Not scanned yet"} <OpenIn app="secops" href={`#/secops/${page}`}>Open in Security</OpenIn></span>
    </li>
  );
}

function Summary({ id }: { id: string }) {
  const q = useEvidence(id);
  const secops = useInstalled().has("secops");
  return (
    <Load q={q} what="The scan">{() => {
      const scan = q.data!;
      const f = scan.facts.secops;
      // Not on, or on and not answering: the four pages stay.
      if (!isSummary(f)) return <Read id={id} page="vulnerabilities" head={<div className={s.head}><h2>{SECURITY_TITLE.vulnerabilities}</h2></div>} />;
      const { siem, detections: d } = f;
      const unread = unreadOf(f);
      const missed = new Set(unread.flatMap(([k]) => UNREAD[k][3]));
      return (
        <>
          <section className={s.island}>
            <div className={s.head}><h2>Security</h2></div>
            <p className={s.lede}>{SUMMARY_LEDE}</p>
            <p className={s.hint}>Security reported this on {when(f.generated_at)}. Read by the scan of {when(scan.finished_at)}. <a href={`#/compliance/scans/${encodeURIComponent(id)}`}>See this scan's evidence</a></p>
          </section>
          <Coverage {...summaryCoverage(f, scan.facts.security)} noun="source" when={when(scan.finished_at)} />
          {scan.facts.security && <ClusterImages read={scan.facts.security} />}
          <section className={s.island} aria-labelledby="sec-areas">
            <div className={s.head}><h2 id="sec-areas">Open findings by area</h2></div>
            {f.areas.length ? <ul className={s.plain}>{f.areas.map(a => <Row key={a.area} a={a} unread={missed.has(a.area)} />)}</ul>
              : <Empty title="Security has not scanned yet">{secops ? <>Connect a code platform on Security's <a href="#/secops/connections">Connections</a> page and scan, then scan again here.</> : "Security is not installed, so nothing is scanned. An administrator can install it from Apps and versions."}</Empty>}
          </section>
          <section className={s.island} aria-labelledby="sec-feeds">
            <div className={s.head}><h2 id="sec-feeds">SIEM and detections</h2></div>
            <ul className={s.plain}>
              <li className={s.li}>
                <span className={s.badge} data-g={siem && (siem.sending || siem.wazuh_linked) ? "done" : "warn"}>{!siem ? "Not set up" : siem.sending || siem.wazuh_linked ? "On" : "Off"}</span>
                <span><b>SIEM</b><span className={s.count}>{!siem ? "No destination and no Wazuh link." : `${siem.destinations} destination${siem.destinations === 1 ? "" : "s"}${siem.wazuh_linked ? ", Wazuh linked" : ""}${siem.last_sent_at ? `, last sent ${when(siem.last_sent_at)}` : ""}`}</span></span>
                <span className={s.r}><OpenIn app="secops" href="#/secops/siem">Open in Security</OpenIn></span>
              </li>
              <li className={s.li}>
                <span className={s.badge} data-g={d && d.critical_new_over_7_days === 0 && d.rules_on === d.rules_total && !missed.has("detections") ? "done" : "warn"}>{!d ? "Not set up" : d.critical_new_over_7_days ? `${d.critical_new_over_7_days} critical waiting` : d.rules_on < d.rules_total ? "Rules off" : missed.has("detections") ? "Not all read" : "No critical waiting"}</span>
                <span><b>Detections</b><span className={s.count}>{!d ? "No detection source is connected." : `${d.rules_on} of ${d.rules_total} default rules on, ${d.last_7_days.critical} critical and ${d.last_7_days.high} high in 7 days`}</span></span>
                <span className={s.r}><OpenIn app="secops" href="#/secops/detections">Open in Security</OpenIn></span>
              </li>
            </ul>
          </section>
        </>
      );
    }}</Load>
  );
}

const imageReads = (c: ClusterRead) => {
  const v = "error" in c || "error" in c.trivy || !c.trivy.installed ? undefined : c.trivy.vulnerabilities;
  const counts = v && !("error" in v) ? v : undefined;
  const newest = !("error" in c) && !("error" in c.trivy) && c.trivy.installed ? c.trivy.newest : undefined;
  return { counts, old: !!counts && (!newest || daysSince(newest) >= OLD_DAYS) };
};

/** What the summary rests on: each area Security scanned or not, and each cluster's image reports. */
function summaryCoverage(f: SecopsSummary, read?: SecurityRead) {
  const gaps: Gap[] = f.areas.filter(a => !a.last_scan_at).map(a => {
    const [name, page] = AREA[a.area] ?? [a.area, "findings"];
    return { name, kind: "never", href: `#/secops/${page}` };
  });
  for (const [k, n] of unreadOf(f)) {
    const [one, many, page] = UNREAD[k];
    gaps.push({ name: `${n} ${n === 1 ? one : many}`, n, kind: "failed", why: k === "platforms" ? "Not read in the last 7 days." : undefined, href: `#/secops/${page}` });
  }
  const sent = unreadOf(f).reduce((sum, [, n]) => sum + n, 0);
  const clusters = Object.values(read?.clusters ?? {});
  for (const c of clusters) {
    const { counts, old } = imageReads(c);
    const href = "#/compliance/vulnerabilities";
    if ("error" in c) gaps.push({ name: c.name, kind: "unreachable", why: c.error, href });
    else if (!counts) gaps.push({ name: c.name, kind: "never", why: "No image reports from this cluster.", href });
    else if (old) gaps.push({ name: c.name, kind: "partly", why: "Image reports are not current.", href });
  }
  return { total: f.areas.length + sent + clusters.length, gaps };
}

/** The area counts below leave image vulnerabilities out. */
function ClusterImages({ read }: { read: SecurityRead }) {
  const list = Object.entries(read.clusters);
  if (!list.length) return null;
  return (
    <section className={s.island} aria-labelledby="sec-clusters">
      <div className={s.head}><h2 id="sec-clusters">Image vulnerabilities in clusters</h2></div>
      <p className={s.lede}>What Trivy Operator reported to the scan. The counts by area below do not include these.</p>
      <ul className={s.plain}>{list.map(([id, c]) => {
        const { counts, old } = imageReads(c);
        return (
          <li key={id} className={s.li}>
            <span className={s.badge} data-g={!counts || old ? "warn" : counts.critical ? "blocks" : counts.high ? "warn" : "done"}>{!counts ? "Not read" : old ? "Not current" : counts.critical ? `${counts.critical} critical` : counts.high ? `${counts.high} high` : "Clear"}</span>
            <span><b>{c.name}</b><span className={s.count}>{counts ? `${counts.reports} images scanned: ${counts.critical} critical and ${counts.high} high` : "No image reports from this cluster."}</span></span>
            <span className={s.r}><a href="#/compliance/vulnerabilities">See the images</a></span>
          </li>
        );
      })}</ul>
    </section>
  );
}

function Fresh({ at, error }: { at: string | null; error?: string | null }) {
  if (error || !at) return <span className={s.badge} data-g="warn">Did not answer</span>;
  const days = daysSince(at);
  if (days >= OLD_DAYS) return <span className={s.badge} data-g="warn">Read {days} days ago, not current</span>;
  return <span className={s.hint}>Read {when(at)}</span>;
}

function Clusters({ read, page }: { read: SecurityRead; page: Exclude<SecurityPage, "cloud"> }) {
  const list = Object.entries(read.clusters);
  const kube = useInstalled().has("kubernetes");
  if (!list.length) return <section className={s.island}>{kube ? <Empty title="No cluster is connected">Connect a cluster in the Kubernetes app, then scan again.</Empty> : <Empty title="Nothing to read here">Clusters are read through the Kubernetes app, which is not installed.</Empty>}</section>;
  return <>{list.map(([id, c]) => (
    <section key={id} className={s.island} aria-labelledby={`sec-${id}`}>
      <div className={s.head}><h2 id={`sec-${id}`}>{c.name}</h2><Fresh at={"error" in c ? null : c.read_at} error={"error" in c ? c.error : null} /></div>
      {"error" in c ? <><p className={s.lede}>This cluster could not be read. Nothing from it is current.</p><details className={s.hint}><summary>Details</summary>{c.error}</details></>
        : page === "vulnerabilities" ? <Vulnerabilities trivy={c.trivy} />
        : page === "certificates" ? <Certificates c={c} /> : <Secrets part={c.secrets} />}
    </section>
  ))}</>;
}

const where = (r: { namespace: string; workload: string; container: string | null }) => `${r.namespace}/${r.workload}${r.container ? `, container ${r.container}` : ""}`;
const more = (truncated: boolean) => truncated ? " Only the first page was read." : "";

function Vulnerabilities({ trivy }: { trivy: Trivy }) {
  if ("error" in trivy) return <p className={s.lede}>{trivy.error}</p>;
  if (!trivy.installed) return <Empty title="Trivy Operator is not installed in this cluster">Install it with its Helm chart (aquasecurity/trivy-operator), the way your team installs cluster tools. Its reports show here after the next scan. OmniKrux never installs anything in a cluster.</Empty>;
  const v = trivy.vulnerabilities;
  return (
    <>
      <div className={s.group}>
        <h3>Images with critical or high vulnerabilities{"items" in v && <span>{v.items.length}</span>}</h3>
        {"error" in v ? <p className={s.hint}>{v.error}</p> : <>
          {(!trivy.newest || daysSince(trivy.newest) >= OLD_DAYS) && <p className={s.hint}><span className={s.badge} data-g="warn">Reports not current</span> Trivy has written no report in the last two days, so the scan does not count them.</p>}
          <p className={s.hint}>{v.reports} images scanned: {v.critical} critical and {v.high} high vulnerabilities. Newest report {trivy.newest ? when(trivy.newest) : "not written yet"}.{more(v.truncated)}</p>
          {v.items.length ? <ul className={s.list}>{v.items.map(r => (
            <li key={`${r.namespace}/${r.workload}/${r.container}`}>
              <details className={s.issue}>
                <summary>
                  <span className={s.badge} data-g={r.counts.critical ? "blocks" : "warn"}>{r.counts.critical ? `${r.counts.critical} critical` : `${r.counts.high} high`}</span>
                  <span><b>{r.image ?? r.workload}</b><span className={s.count}>{where(r)}{r.counts.critical > 0 && r.counts.high > 0 && `, ${r.counts.high} high`}</span></span>
                  <span className={s.r}>{r.updated && `Scanned ${when(r.updated)}`}</span>
                </summary>
                <div className={s.fix}>
                  {r.top.length ? <ul className={s.plain}>{r.top.map(x => (
                    <li key={x.id} className={s.li}>
                      <span className={s.id}>{x.id}</span>
                      <span>{x.package} {x.installed}{x.fixed ? `, fixed in ${x.fixed}` : ", no fix yet"}</span>
                      <span className={s.r}>{x.published ? `Published ${day(x.published.slice(0, 10))}` : "No published date"}</span>
                    </li>
                  ))}</ul> : <p className={s.hint}>The report lists no vulnerability by name.</p>}
                </div>
              </details>
            </li>
          ))}</ul> : <p className={s.empty}>No image has a critical or high vulnerability.</p>}
        </>}
      </div>
      <Listed title="Configuration checks that fail" part={trivy.config} none="No critical or high configuration check fails." row={(r: AuditReport) => (
        <li key={`${r.namespace}/${r.workload}/${r.container}`} className={s.li}>
          <span className={s.badge} data-g="warn">{r.failed.length} failed</span>
          <span><b>{where(r)}</b><span className={s.count}>{r.failed.map(c => `${c.id} ${c.title}`).join(", ")}</span></span>
          <span className={s.r}>{r.updated && `Scanned ${when(r.updated)}`}</span>
        </li>
      )} />
      <Listed title="Secrets inside images" part={trivy.secrets} none="No image holds a secret Trivy can find." row={(r: SecretReport) => (
        <li key={`${r.namespace}/${r.workload}/${r.container}`} className={s.li}>
          <span className={s.badge} data-g="blocks">{r.secrets.length} found</span>
          <span><b>{r.image ?? r.workload}</b><span className={s.count}>{r.secrets.map(x => `${x.title} in ${x.target}`).join(", ")}</span></span>
          <span className={s.r}>{where(r)}</span>
        </li>
      )} />
    </>
  );
}

function Listed<T>({ title, part, none, row }: { title: string; part: Part<T>; none: string; row: (item: T) => ReactNode }) {
  return (
    <div className={s.group}>
      <h3>{title}{part && "items" in part && <span>{part.items.length}</span>}</h3>
      {!part ? <p className={s.hint}>This cluster does not serve these reports.</p>
        : "error" in part ? <p className={s.hint}>{part.error}</p>
        : <>
          {typeof part.scanned === "number" && <p className={s.hint}>{part.scanned} reports read.{more(part.truncated)}</p>}
          {part.items.length ? <ul className={s.plain}>{part.items.map(row)}</ul> : <p className={s.empty}>{none}</p>}
        </>}
    </div>
  );
}

type Cluster = Extract<ClusterRead, { read_at: string }>;
interface Cert { key: string; name: string; end: string | null; about: string; error?: string }

function Certificates({ c }: { c: Cluster }) {
  const { tls, cert_manager: managed } = c.certificates;
  if (!tls || "error" in tls) return <p className={s.lede}>{tls ? tls.error : "This cluster does not serve TLS Secrets."}</p>;
  const listed = new Set(tls.items.map(x => `${x.namespace}/${x.name}`));
  const certs: Cert[] = [
    ...tls.items.map(x => ({ key: `tls/${x.namespace}/${x.name}`, name: `${x.namespace}/${x.name}`, end: x.not_after ?? null, error: x.error,
      about: [x.subject, x.issuer && `issued by ${x.issuer}`, x.certificate && `cert-manager Certificate ${x.certificate}`].filter(Boolean).join(", ") })),
    ...("items" in managed ? managed.items.filter(m => !listed.has(`${m.namespace}/${m.secret}`)).map(m => ({
      key: `cm/${m.namespace}/${m.name}`, name: `${m.namespace}/${m.name}`, end: m.not_after,
      about: `cert-manager Certificate${m.ready ? "" : ", not ready"}${m.dns.length ? `, ${m.dns.join(", ")}` : ""}` })) : []),
  ].sort((a, b) => (a.end ? Date.parse(a.end) : 0) - (b.end ? Date.parse(b.end) : 0));
  return (
    <div className={s.group}>
      <h3>Certificates<span>{certs.length}</span></h3>
      <p className={s.hint}>
        {"error" in managed ? managed.error : managed.installed ? "TLS Secrets and cert-manager Certificates." : "cert-manager is not installed, so only TLS Secrets are listed."}
        {more(tls.truncated || ("truncated" in managed && managed.truncated))}
      </p>
      {certs.length ? <ul className={s.plain}>{certs.map(x => {
        const left = x.end ? Math.floor((Date.parse(x.end) - Date.now()) / DAY) : null;
        return (
          <li key={x.key} className={s.li}>
            {left === null ? <span className={s.badge} data-g="warn">{x.error ? "Unreadable" : "No date"}</span>
              : left < 0 ? <span className={s.badge} data-g="blocks">Expired</span>
              : left <= 30 ? <span className={s.badge} data-g="warn">{left} days left</span>
              : <span className={s.badge} data-g="done">Valid</span>}
            <span><b>{x.name}</b><span className={s.count}>{x.error ?? x.about}</span></span>
            <span className={s.r}>{x.end && `${left !== null && left < 0 ? "Ended" : "Until"} ${when(x.end)}`}</span>
          </li>
        );
      })}</ul> : <p className={s.empty}>This cluster has no TLS certificate.</p>}
    </div>
  );
}

function Secrets({ part }: { part: Cluster["secrets"] }) {
  if (!part || "error" in part) return <p className={s.lede}>{part ? part.error : "This cluster does not serve Secrets."}</p>;
  return (
    <div className={s.group}>
      <h3>Credentials<span>{part.credentials}</span></h3>
      <p className={s.hint}>{part.count} Secrets, {part.credentials} of them hold a credential.{part.credentials > part.items.length && ` The oldest ${part.items.length} are kept.`}{more(part.truncated)}</p>
      {part.items.length ? <ul className={s.plain}>{part.items.map(x => {
        const age = daysSince(x.created);
        return (
          <li key={`${x.namespace}/${x.name}`} className={s.li}>
            <span className={s.badge} data-g={age > 365 ? "warn" : undefined}>{age > 365 ? "Over a year" : `${age} days`}</span>
            <span><b>{x.namespace}/{x.name}</b><span className={s.count}>{x.type}{x.service_account && `, for the service account ${x.service_account}`}</span></span>
            <span className={s.r}>Made {when(x.created)}</span>
          </li>
        );
      })}</ul> : <p className={s.empty}>No Secret holds a credential.</p>}
    </div>
  );
}

const SEVERITY: Record<string, string | undefined> = { high: "blocks", medium: "warn" };

function Cloud({ read }: { read: SecurityRead["cloud"] }) {
  if (read && "error" in read) return <section className={s.island}><p className={s.lede}>{read.error} The Cloud grade shows here once a scan reads it.</p></section>;
  if (!read || !read.accounts.length) return <section className={s.island}><Empty title="No Cloud account is connected">Connect one in the Cloud app; its security findings show here after the next scan.</Empty></section>;
  return <>{read.accounts.map(a => (
    <section key={a.id} className={s.island} aria-labelledby={`cloud-${a.id}`}>
      <div className={s.head}>
        <h2 id={`cloud-${a.id}`}>{a.name}</h2>
        {a.letter && <span className={s.badge}>Security {a.letter}{a.score !== null && `, ${a.score} of 100`}</span>}
        {a.graded_at ? <Fresh at={a.graded_at} /> : <span className={s.badge} data-g="warn">Not graded yet</span>}
        <OpenIn app="infra" className={s.btn} href="#/infra/grade">Open in Cloud</OpenIn>
      </div>
      <p className={s.hint}>{a.provider.toUpperCase()} account. {a.graded_at ? `Graded by the Cloud app ${when(a.graded_at)}.` : "The Cloud app has not graded it yet."}{a.error && ` Its last read failed: ${a.error}`}</p>
      <div className={s.group}>
        <h3>Open security findings<span>{a.open}</span></h3>
        {a.open > a.findings.length && <p className={s.hint}>The first {a.findings.length} of {a.open} are kept.</p>}
        {a.findings.length ? <ul className={s.plain}>{a.findings.map((f, i) => (
          <li key={`${f.rule}/${f.resource}/${i}`} className={s.li}>
            <span className={s.badge} data-g={SEVERITY[f.severity]}>{f.severity.charAt(0).toUpperCase() + f.severity.slice(1)}</span>
            <span><b>{f.title}</b><span className={s.count}>{f.resource}, {f.type}{f.region ? `, ${f.region}` : ""}</span></span>
            <span className={s.r}>Found {when(f.found_at)}</span>
          </li>
        ))}</ul> : <p className={s.empty}>No open security finding.</p>}
      </div>
    </section>
  ))}{read.truncated && <p className={s.note}>Only the first 1,000 findings were read.</p>}</>;
}
