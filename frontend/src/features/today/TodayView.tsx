import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import { useMe } from "../../api/session";
import { canDo, useCan } from "../../api/useCan";
import { useClusters } from "../../api/useClusters";
import { useCloudAccounts } from "../../api/useCloud";
import type { AuditPage } from "../../api/types";
import { Coverage } from "../../design/Coverage";
import { recordActionLabel, whatOf } from "../audit/labels";
import { getAccounts } from "../settings/api/hubAccounts";
import { useInvites, usePeople } from "../settings/access/data";
import { appName } from "../shell/apps";
import { READERS, useInstalled } from "../shell/installedApps";
import { ago } from "../shell/NoticeBell";
import { incidentDraftHash } from "../../route";
import { addDays, agendaParts, attentionRows, gapsOf, groupByApp, incidentWords, myWork, setupOf, startOfDay, useAgenda, useAttention, useIncidentLines, useTakeIncident, useWork, type Severity } from "./today";
import { changesHash } from "../changes/words";
import s from "./TodayView.module.css";
import { madeBy } from "../people/OwnerPicker";

const SEVERITY: Record<Severity, [word: string, badge: string]> = { critical: ["Critical", "danger"], warning: ["Warning", "warning"], info: ["Info", "info"] };
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString();
const MANY = 10; // rows of My work before "Show all"
// A task has a day, not a time: today's says Today.
const dayWord = (iso: string, now: Date, task = false) => { const d = new Date(iso); return sameDay(d, now) ? (task ? "Today" : hhmm(iso)) : d.toLocaleDateString([], { weekday: "short" }); };
const FEW = 3; // rows shown before "Show all"
const HIDE_KEY = "omnikrux.today.getStarted.hidden"; // shortcut: hidden per browser, move to the person's settings if people ask

function Card({ title, extra, children, wide }: { title: string; extra?: ReactNode; children: ReactNode; wide?: boolean }) {
  return <section className={`${s.card} ${wide ? s.wide : ""}`} aria-label={title}>
    <div className={s.cardHead}><h2>{title}</h2>{extra}</div>
    {children}
  </section>;
}

/** Today: what needs someone across the apps, my work, on call, recent changes, the team and first steps. */
export function TodayView() {
  // The clock moves while the page stays open, so on call, my work and the date never go stale.
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 60_000); return () => clearInterval(t); }, []);
  const grants = useMe().data?.grants ?? [];
  const admin = canDo(grants, "omnikrux", "admin");
  const attention = useAttention();
  const day = startOfDay(now);
  const agenda = useAgenda(day, addDays(day, 7));
  const work = useWork();
  return <div className={s.page}>
    <header className={s.top}>
      <h1>{now.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}</h1>
      <p>What needs someone across OmniKrux, then your work.</p>
    </header>
    <div className={s.grid}>
      <div className={s.main}>
        <Attention q={attention} admin={admin} />
        <Incidents seen={attention.data ? attentionRows(attention.data.apps).map((r) => r.id) : []} />
        <Changes auditor={canDo(grants, "omnikrux", "auditor")} />
      </div>
      <aside className={s.side}>
        <Agenda q={agenda} work={work} now={now} />
        {canDo(grants, "omnikrux", "viewer") && <Team />}
        {admin && <GetStarted attention={attention.data?.apps} />}
      </aside>
    </div>
  </div>;
}

function Attention({ q, admin }: { q: ReturnType<typeof useAttention>; admin: boolean }) {
  const inst = useInstalled();
  // Roles only on apps that report no problems (Email, Calendar): say so instead of asking for a role they already have.
  const useApps = [...new Set((useMe().data?.grants ?? []).filter((g) => g.app === "email" || g.app === "calendar").map((g) => appName(g.app)))];
  const [all, setAll] = useState(false);
  // A refused take must stay readable after the refresh turns the row into "X is on it".
  const [lost, setLost] = useState<Record<string, string>>({});
  const take = useTakeIncident((id, message) => setLost((m) => ({ ...m, [id]: message })));
  const me = useMe().data?.user?.id;
  const operator = useCan("monitoring", "operator");
  const reply = q.data;
  const mayOpen = operator && !!reply?.apps.some((a) => a.id === "monitoring" && a.state === "answered");
  const rows = reply ? attentionRows(reply.apps) : [];
  const gaps = reply ? gapsOf(reply.apps) : [];
  return <Card title="Needs attention" wide>
    {q.isError ? <p className={s.problem} role="alert">OmniKrux could not ask the apps. <button type="button" className="okx-btn okx-btn--sm" onClick={() => void q.refetch()}>Try again</button></p>
      : !reply ? <p className={s.quiet} role="status">Asking the apps…</p>
      : reply.apps.length === 0 ? (inst.none ? <p className={s.quiet}>No apps are installed yet.{admin && <> <a href="#/settings/apps">Open Apps and versions</a> to install one.</>}</p>
        : (useApps.length ? <p className={s.quiet}>The apps you use, {useApps.join(" and ")}, report no problems here. Your meetings and tasks are under My work.</p>
          : <p className={s.quiet}>None of your apps share what needs attention yet. Ask an administrator for a role on an app to see its problems here.</p>))
      : <>
        <Coverage total={reply.apps.length} noun="app" gaps={gaps} when={ago(reply.read_at)} onRetry={() => void q.refetch()} />
        {rows.length === 0 ? <p className={s.quiet}>{gaps.length ? "Nothing needs attention in the apps that answered." : "Nothing needs attention right now."}</p>
          : <>{groupByApp(rows, all ? Infinity : FEW).map((g) => <section key={g.app} className={s.group} aria-label={g.appTitle}>
            <h3 className={s.groupHead}>{g.appTitle}<span>{g.rows.length === g.total ? `${g.total}` : `${g.rows.length} of ${g.total}`}</span></h3>
            <ul className={s.rows}>{g.rows.map((r) => <li key={`${r.app}:${r.id}`} className={s.row} data-severity={r.severity}>
            <span className={s.what}><b>{r.title}</b>{r.detail && <span>{r.detail}</span>}{r.owner ? <span>Owner: {r.owner.id === me ? "me" : r.owner.name}</span> : r.can_own && <span className={s.nobody}>Nobody yet</span>}{lost[r.id.slice("incident:".length)] && r.id.startsWith("incident:") && <span className={s.problem} role="alert">{lost[r.id.slice("incident:".length)]}</span>}</span>
            <span className={s.end}>
              <span className={`okx-badge okx-badge--${SEVERITY[r.severity][1]}`}>{SEVERITY[r.severity][0]}</span>
              {r.at ? <time dateTime={r.at}>{ago(r.at)}</time> : <span className={s.noTime} />}
              {r.app === "monitoring" && r.id.startsWith("incident:") && r.detail?.startsWith("Nobody has it") && <IAmOnIt id={r.id.slice("incident:".length)} take={take} />}
              {mayOpen && r.app === "kubernetes" && <a href={incidentDraftHash({ title: (r.id.startsWith("pod:") && r.detail ? `${r.title} (${r.detail})` : r.title).slice(0, 200), severity: r.severity, link: r.link })} aria-label={`Open an incident for ${r.title}`}>Open an incident</a>}
              {r.app === "kubernetes" && <a href={r.at ? changesHash({ since: new Date(Math.max(Date.parse(r.at) - 3_600_000, Date.now() - 89 * 86_400_000)).toISOString(), until: new Date().toISOString() }) : "#/changes"} aria-label={`What changed around ${r.title}`}>What changed</a>}
              <a href={r.link} aria-label={`Open ${r.title}`}>Open</a>
            </span>
          </li>)}</ul></section>)}
            {rows.length > FEW && <button type="button" className="okx-btn okx-btn--sm" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${rows.length}`}</button>}</>}
      </>}
  </Card>;
}

/** "I am on it" for an incident nobody has, shown only to someone who may press it; a 409 says who has it. */
function IAmOnIt({ id, take }: { id: string; take: ReturnType<typeof useTakeIncident> }) {
  const operator = useCan("monitoring", "operator");
  if (!operator) return null;
  const mine = take.isPending && take.variables === id;
  return (
    <button type="button" className="okx-btn okx-btn--sm" aria-disabled={mine || undefined} onClick={() => { if (!mine) take.mutate(id); }}>{mine ? "Saving…" : "I am on it"}</button>
  );
}

/** Open incidents for everybody, one sentence each. Nothing when none, off, or Monitoring is not there; the ones Needs attention shows are left out. */
function Incidents({ seen }: { seen: string[] }) {
  const q = useIncidentLines();
  const viewer = useCan("monitoring", "viewer");
  const items = (q.data?.state === "answered" ? q.data.items : []).filter((i) => i.state !== "fixed" && !seen.includes(`incident:${i.id}`));
  if (items.length === 0) return null;
  return <Card title="Incidents" wide extra={<a href="#/incidents" className={s.more}>See all</a>}>
    <ul className={s.feed}>{items.map((i) => <li key={i.id}>
      <time dateTime={i.since}>{ago(i.since)}</time>
      <span>{viewer ? <a href={`#/monitoring/incidents/${encodeURIComponent(i.id)}`}><b>{i.title}</b></a> : <b>{i.title}</b>}. {incidentWords(i, ago)}.</span>
    </li>)}</ul>
  </Card>;
}

function Agenda({ q, work, now }: { q: ReturnType<typeof useAgenda>; work: ReturnType<typeof useWork>; now: Date }) {
  const [all, setAll] = useState(false);
  const reply = q.data, given = work.data;
  const retry = () => { void q.refetch(); void work.refetch(); };
  const failed = <p className={s.problem} role="alert">OmniKrux could not ask the apps for your work. <button type="button" className="okx-btn okx-btn--sm" onClick={retry}>Try again</button></p>;
  const asking = <p className={s.quiet} role="status">Asking the apps…</p>;
  if (q.isError) return <Card title="My work">{failed}</Card>;
  if (!reply) return <Card title="My work">{asking}</Card>;
  const { mine, onCallNow, onCallNext } = agendaParts(reply.apps, now);
  const calendar = reply.apps.find((a) => a.id === "calendar");
  const rows = myWork(mine, given?.apps ?? [], now);
  // A cut list puts my open items first: one that holds anything else has all of mine.
  const asked = (given?.apps ?? []).map((a) => a.items.some((i) => !i.mine || i.state !== "open") ? { ...a, partial: [] } : a);
  // An app is asked twice (what is planned, what is given to me): counted and named once.
  const gaps = [...new Map(gapsOf([...reply.apps, ...asked]).map((g) => [g.name, g])).values()];
  const apps = new Set([...reply.apps, ...asked].map((a) => a.id)).size;
  return <>
    {calendar && <Card title="On call now">
      {calendar.state !== "answered" ? <p className={s.quiet}>{calendar.why ?? "Calendar did not answer."} On call is not known.</p>
        : onCallNow.length === 0 ? <p className={s.quiet}>Nobody is on call right now.{onCallNext && ` Next: ${onCallNext.title.replace(/ is on call$/, "")}, ${dayWord(onCallNext.start, now)}.`}</p>
        : <ul className={s.list}>{onCallNow.map((i) => <li key={i.id}><b>{i.title}</b>{(i.detail || i.end) && <span className={s.faint}>{[i.detail, i.end && `until ${dayWord(i.end, now)}`].filter(Boolean).join(", ")}</span>}</li>)}</ul>}
    </Card>}
    <Card title="My work">
      {work.isError ? failed : !given ? asking : apps === 0 ? <p className={s.quiet}>No app you use shares meetings or tasks yet.</p> : <>
        <Coverage total={apps} noun="app" gaps={gaps} onRetry={retry} />
        {rows.length === 0 ? <p className={s.quiet}>{gaps.length ? "Nothing planned in the apps that answered." : "Nothing planned for the next 7 days."}</p>
          : <ul className={s.slots}>{rows.slice(0, all ? rows.length : MANY).map((i) => <li key={i.key} data-late={i.late || undefined}>
            {!i.at ? <span className={s.noDate}>No date</span>
              : <time dateTime={i.at}>{i.late || new Date(i.at) >= addDays(now, 7) ? new Date(i.at).toLocaleDateString([], { day: "numeric", month: "short" }) : dayWord(i.at, now, !i.timed)}</time>}
            <span>{i.link ? <a href={i.link}>{i.title}</a> : i.title}<span className={s.faint}>{i.sub}</span></span>
          </li>)}</ul>}
        {rows.length > MANY && <button type="button" className="okx-btn okx-btn--sm" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${rows.length}`}</button>}
      </>}
    </Card>
  </>;
}

function Changes({ auditor }: { auditor: boolean }) {
  const q = useQuery({ queryKey: ["audit", "today"], queryFn: ({ signal }) => getJson<AuditPage>("/api/audit?limit=6", signal), enabled: auditor, retry: false, refetchInterval: 60_000 });
  return <Card title="Recently changed" wide extra={auditor && <a href="#/audit" className={s.more}>Audit log</a>}>
    {!auditor ? <p className={s.quiet}>Recent changes are shown to auditors and administrators.</p>
      : q.isError ? <p className={s.problem} role="alert">The audit log could not be read.</p>
      : !q.data ? <p className={s.quiet} role="status">Reading the audit log…</p>
      : q.data.records.length === 0 ? <p className={s.quiet}>No changes recorded yet.</p>
      : <ul className={s.feed}>{q.data.records.map((r) => <li key={r.id}>
        <time dateTime={r.started_at}>{ago(r.started_at)}</time>
        <span><b>{madeBy(r.actor)}</b> {recordActionLabel(r).toLowerCase()} <Named name={whatOf(r).name} /><span className={s.faint}>{appName(r.app)}{r.outcome === "failed" ? ", failed" : ""}</span></span>
      </li>)}</ul>}
  </Card>;
}

/** A raw id is not a name: show the start of it, the whole id in a tooltip. */
const ID = /^[0-9a-f]{12,}(-[0-9a-f]+)*$/i;
function Named({ name }: { name: string }) {
  return ID.test(name) ? <span title={name}>{name.slice(0, 8)}…</span> : <>{name}</>;
}

function Team() {
  const q = usePeople();
  const people = [...(q.data?.users ?? [])].filter((p) => p.kind !== "break_glass").sort((a, b) => (b.last_seen_at ?? "").localeCompare(a.last_seen_at ?? ""));
  return <Card title="Team" extra={<a href="#/settings/people" className={s.more}>People</a>}>
    {q.isError ? <p className={s.problem} role="alert">The people list could not be read.</p>
      : !q.data ? <p className={s.quiet} role="status">Reading the people list…</p>
      : people.length === 0 ? <p className={s.quiet}>Nobody else has an account yet.</p>
      : <ul className={s.list}>{people.slice(0, 6).map((p) => <li key={p.id}><b>{p.name}</b><span className={s.faint}>{p.last_seen_at ? `Seen ${ago(p.last_seen_at)}` : "Not signed in yet"}</span></li>)}
        {people.length > 6 && <li className={s.faint}>{people.length - 6} more</li>}</ul>}
  </Card>;
}

const CLOUD_READERS = [["infra", "Cloud"], ["kubernetes", "Kubernetes"], ["compliance", "Compliance"], ["secops", "Security"]] as const;
const listed = (n: string[]) => n.length < 2 ? n[0] ?? "your apps" : `${n.slice(0, -1).join(", ")} and ${n[n.length - 1]}`;
// done: null while it is being checked, "unknown" when it could not be.
type Step = { id: string; title: string; text: string; done: boolean | null | "unknown"; href: string; action: string };
function GetStarted({ attention }: { attention: Parameters<typeof setupOf>[0] }) {
  const [hidden, setHidden] = useState(() => { try { return localStorage.getItem(HIDE_KEY) === "1"; } catch { return false; } });
  const clusters = useClusters(false);
  const sees = useCan("omnikrux", "viewer"); // cloud accounts are the hub Viewers'; others get no such step
  const cloud = useCloudAccounts(sees);
  const mail = useQuery({ queryKey: ["hub", "accounts"], queryFn: getAccounts, retry: false });
  const people = usePeople();
  const invites = useInvites();
  const inst = useInstalled();
  if (hidden) return null;
  const known = <T,>(q: { data?: T; isError: boolean }, done: (d: T) => boolean) => q.isError ? "unknown" as const : q.data !== undefined ? done(q.data) : null;
  const monitoring = setupOf(attention, "monitoring");
  const first: Step = { id: "first", title: "Install your first app", text: "Kubernetes, Monitoring, Email and more run beside the hub.", done: false, href: "#/settings/apps", action: "Apps and versions" };
  const steps: Step[] = [
    ...(inst.none ? [first] : []),
    ...(inst.has("kubernetes") && inst.anyOf(READERS.clusters) && !inst.none ? [{ id: "cluster", title: "Connect a cluster", text: "Add a kubeconfig or find clusters in a cloud account.", done: known(clusters, (d) => d.length > 0), href: "#/settings/clusters", action: "Add a cluster" }] : []),
    ...(sees && inst.anyOf(READERS["cloud-accounts"]) && !inst.none ? [{ id: "cloud", title: "Add a cloud account", text: `AWS, Azure, Google Cloud and others, for ${listed(CLOUD_READERS.filter(([id]) => inst.has(id)).map(([, name]) => name))}.`, done: known(cloud, (d) => d.length > 0), href: "#/settings/cloud-accounts", action: "Add an account" }] : []),
    ...(inst.anyOf(READERS["mail-accounts"]) && !inst.none ? [{ id: "mail", title: "Connect mail and calendar", text: "Your own mail, invites and meetings in OmniKrux.", done: known(mail, (d) => d.length > 0), href: "#/settings/mail-accounts", action: "Connect" }] : []),
    { id: "invite", title: "Invite someone", text: "Invite people by email, or set up single sign-on.", done: people.isError || invites.isError ? "unknown" : people.data && invites.data ? people.data.users.filter((p) => p.kind !== "break_glass").length > 1 || invites.data.length > 0 : null, href: "#/settings/people", action: "Invite people" },
    ...(monitoring === "absent" || !inst.has("monitoring") ? [] : [{ id: "monitoring", title: "Set up Monitoring", text: "Connect Prometheus, Loki or another source.", done: monitoring === "unknown" ? (attention ? "unknown" as const : null) : monitoring === "done", href: "#/monitoring/sources", action: "Set up" }]),
  ];
  const done = steps.filter((x) => x.done === true).length;
  const hide = () => { try { localStorage.setItem(HIDE_KEY, "1"); } catch { /* private mode: hidden until reload */ } setHidden(true); };
  return <Card title="Get started" extra={<button type="button" className={s.link} onClick={hide}>Hide this list</button>}>
    <div className={s.progress}><span className={s.bar}><i style={{ width: `${(100 * done) / steps.length}%` }} /></span><span className={s.faint}>{done} of {steps.length} done</span></div>
    <ol className={s.steps}>{steps.map((x) => <li key={x.id} data-done={x.done === true || undefined}>
      <span className={s.check} aria-hidden="true">{x.done === true ? "✓" : ""}</span>
      <span><b>{x.title}</b><span className={s.faint}>{x.done === "unknown" ? (x.id === "monitoring" ? "Monitoring did not answer, so this is not known yet." : "Could not be checked right now.") : x.done === null ? "Checking…" : x.text}</span></span>
      {x.done === true ? <span className={s.doneWord}>Done</span> : <a className="okx-btn okx-btn--sm" href={x.href}>{x.action}</a>}
    </li>)}</ol>
  </Card>;
}
