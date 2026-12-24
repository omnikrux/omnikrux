import { useCallback, useEffect, useRef, useState } from "react";
import { STATE_SERVICE } from "../roles";
import { useIsFetching, useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, postJson } from "../../api/http";
import { useCan } from "../../api/useCan";
import { useNow } from "../../hooks/useNow";
import { ago } from "../api";
import { useEnvironments } from "../build/api";
import { Failed, plural } from "../discovery/parts";
import { Coverage, type Gap } from "../../design/Coverage";
import { DRIFT_KEY, DRIFT_URL, type DriftSettings } from "../CloudSettings";
import shared from "../Infra.module.css";
import { addRule, decide, DECISIONS_KEY, getSource, removeRule, RULES_KEY, useDecisions, type Choice, type Decided, type Decision, type Rule, type Source } from "./api";
import Toast from "./Toast";
import styles from "./Drift.module.css";
import { madeBy } from "../../features/people/OwnerPicker";

const NO_EVENT = "No activity-log event explains this change. It may be older than 90 days, or logging was off when it happened.";

/** Plain sentences for the settings people care most about; anything else is named after its field. */
const HEADLINE: Record<string, string> = {
  publicly_accessible: "Public access setting changed", block_public_access: "Public access block changed", public_network_access_enabled: "Public network access setting changed",
  ingress: "Incoming traffic rules changed", egress: "Outgoing traffic rules changed", network_rules: "Network rules changed",
  encrypted: "Encryption setting changed", storage_encrypted: "Encryption setting changed", kms_key_id: "Encryption key changed", policy: "Access policy changed",
  instance_type: "Instance size changed", instance_class: "Instance size changed", size: "Size changed", desired_capacity: "Number of instances changed",
};
const ADDRESS = /^(aws|azurerm|azapi|google|hcloud|proxmox|vsphere|digitalocean|cloudflare|oci)_\w+\.[^.[]+(\[[^\]]*\])?\./;
export function headline(d: Pick<Decision, "field" | "missing" | "extra">): string {
  if (d.missing) return "Gone from the cloud";
  if (d.extra) return "In the cloud but not in your code";
  // A key with several cloud resources names each field `<address>.<field>`.
  const parts = (d.field ?? "").replace(/^(core|extras)\./, "").replace(ADDRESS, "").split(".");
  if (parts[0] === "versioning_configuration[0]") return "Versioning changed";
  const name = parts[parts.length - 1];
  if (parts.length > 1 && parts[parts.length - 2] === "tags") return `Tag ${name} changed`;
  const words = name.replace(/_/g, " ");
  return HEADLINE[name] ?? `${words.charAt(0).toUpperCase()}${words.slice(1)} changed`;
}

/** The clock time today, else the day too. */
function clock(iso: string, now: Date): string {
  const at = new Date(iso);
  const time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return at.toDateString() === now.toDateString() ? time : `${at.toLocaleDateString(undefined, { day: "numeric", month: "short" })} ${time}`;
}

export function value(d: Decision, side: "code" | "cloud"): string {
  if (d.sensitive) return "hidden, sensitive value";
  if (d.missing) return side === "code" ? "(declared)" : "(gone)";
  if (d.extra) return side === "code" ? "(not declared)" : "(exists)";
  const v = d[side];
  if (v === null || v === undefined) return side === "code" ? "(not set)" : "(removed)";
  return typeof v === "string" ? v : JSON.stringify(v);
}

const resourceName = (d: Decision) => (d.key.includes(".") ? d.key : `${d.resource_type}.${d.key}`);

/** True once the element has been on screen, so each card asks for its source only when read. */
function useSeen<T extends Element>() {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (seen || !ref.current) return;
    const watch = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) setSeen(true); }, { rootMargin: "100px" });
    watch.observe(ref.current);
    return () => watch.disconnect();
  }, [seen]);
  return [ref, seen] as const;
}

/** `onLog` hears why the log could not be read (null once it could), so the page says it once. */
function SourceLine({ d, now, seen, onLog }: { d: Decision; now: Date; seen: boolean; onLog(id: string, why: string | null): void }) {
  const q = useQuery({
    // A changed cloud value is another change, so it is looked up again.
    queryKey: ["infra", "drift-source", d.id, JSON.stringify(d.cloud)], queryFn: () => getSource(d.id),
    enabled: seen && !d.source, staleTime: Infinity, retry: false,
  });
  const s: Source | undefined = d.source ?? q.data;
  const why = s?.status === "unavailable" ? s.message ?? "" : q.isError && !s ? failure(q.error) : null;
  useEffect(() => { onLog(d.id, why); }, [d.id, why, onLog]);
  useEffect(() => () => onLog(d.id, null), [d.id, onLog]);
  if (why !== null) return <p className={styles.nolog}>Who made it: unknown</p>;
  if (!s) return <p className={styles.nolog} role="status">Looking in the activity log</p>;
  if (s.status === "none") return <p className={styles.nolog}>{NO_EVENT}</p>;
  const who = s.who && s.reason?.startsWith(s.who) ? s.who : null;
  return (
    <>
      {s.reason && <p className={styles.reason}>{who ? <><b>{who}</b>{s.reason.slice(who.length)}</> : s.reason}</p>}
      <p className={styles.event}>
        {s.at && <time dateTime={s.at}>{clock(s.at, now)}</time>}
        <span>{s.who && <b>{s.who}</b>} {s.action && <code>{s.action}</code>} {s.how}</span>
      </p>
    </>
  );
}

/** A secret, or a resource that is gone or new, has no live value to write. */
const writable = (d: Decision) => d.can_accept && !d.missing && !d.extra && !d.sensitive;

/** One resource's changes in one environment: a line each, one card, one decision for them all. */
function Card({ ds, now, checkedAt, fromCloud, service, onDone, onLog }: { ds: Decision[]; now: Date; checkedAt: string | null; fromCloud: boolean; service?: string; onDone(r: Decided, together: string[]): void; onLog(id: string, why: string | null): void }) {
  const d = ds[0];
  const [ref, seen] = useSeen<HTMLLIElement>();
  const operator = useCan("infra", service === STATE_SERVICE ? "admin" : "operator", { environment: d.environment_id });
  const viewer = useCan("infra", "viewer");
  const everywhere = useCan("infra", "operator");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lines = ds.length > 1;
  const writing = ds.filter(writable);
  const left = ds.length - writing.length;
  const choose = (choice: Choice, on: Decision = d) => {
    // The server takes every change of a resource or none: the others ride along.
    const together = choice === "accept" ? writing.slice(1).map(o => o.id) : [];
    setBusy(true);
    setError(null);
    decide(choice === "accept" ? writing[0].id : on.id, choice, together).then(r => onDone(r, choice === "put_back" ? ds.filter(o => o !== d).map(o => o.id) : together), err => setError(failure(err))).finally(() => setBusy(false));
  };
  const suggestion = ds.some(o => o.suggestion === "put_back") ? "put_back" : d.suggestion;
  const hot = suggestion === "put_back";
  const button = (choice: "put_back" | "accept", label: string) => (
    <button key={choice} type="button" className={`${shared.btn} ${suggestion === choice ? shared.btnPrimary : ""}`} disabled={busy} onClick={() => choose(choice)}>{label}</button>
  );
  const canAccept = writing.length > 0;
  const buttons = [button("put_back", "Put it back"), canAccept && button("accept", lines ? `Accept all ${writing.length} into code` : "Accept into code")];
  if (suggestion === "accept") buttons.reverse();
  const title = `drift-${d.id}`;
  const expect = (x: Decision) => everywhere && x.field && (
    <button type="button" className={`${shared.btn} ${shared.btnGhost} ${lines ? "" : shared.push}`} aria-label={lines ? `Always expect: ${headline(x)}` : undefined} disabled={busy} onClick={() => choose("expect", x)}>Always expect this kind of change</button>
  );
  return (
    <li ref={ref} className={`${shared.island} ${styles.card}`} data-tone={hot ? "bad" : "warn"} aria-labelledby={title}>
      <div className={styles.head}>
        <div className={styles.title}>
          <h2 id={title}>{lines ? `${ds.length} changes` : headline(d)}</h2>
          <p>in <b>{d.environment_name}</b>{checkedAt && `, read ${ago(checkedAt, now)}`}</p>
          <code>{resourceName(d)}</code>
        </div>
        <time className={styles.found} dateTime={d.found_at}>found {clock(d.found_at, now)}</time>
      </div>
      {ds.map(x => (
        <div key={x.id} className={lines ? styles.line : undefined} role={lines ? "group" : undefined} aria-label={lines ? headline(x) : undefined}>
          {lines && <h3>{headline(x)}</h3>}
          {x.field && <code className={styles.field}>{x.field}</code>}
          <dl className={styles.diff}>
            <div><dt>In your code</dt><dd className={x.sensitive || x.missing || x.extra ? undefined : styles.old}>{value(x, "code")}</dd></div>
            <div className={styles.now}><dt>In the cloud now</dt><dd>{value(x, "cloud")}</dd></div>
          </dl>
          <div className={styles.source}><SourceLine d={x} now={now} seen={seen} onLog={onLog} /></div>
          {lines && operator && <div className={styles.lineacts}>{expect(x)}{x.suggestion === "put_back" && <b className={styles.security}>{x.field === "tags.managed-by" ? "OmniKrux's own tag" : "Security setting"}</b>}</div>}
        </div>
      ))}
      <div className={styles.acts}>
        {operator && buttons}
        {!operator && viewer && <span className={shared.hint}>Putting changes back or accepting them needs the Operator role.</span>}
        {viewer && !d.can_accept && fromCloud && <a className={shared.btn} href="#/infra/code">Write the code again to take the cloud's values</a>}
        {operator && suggestion && (hot || canAccept) && <span className={shared.hint}>
          {d.missing ? "Suggested: Put it back, it is gone from the cloud" : hot ? "Suggested: Put it back, a security setting or OmniKrux's own tag" : "Suggested: Accept into code, not a security setting"}
        </span>}
        {!lines && operator && expect(d)}
      </div>
      {left > 0 && lines && canAccept && <p className={`${shared.hint} ${styles.left}`}>{plural(left, "change")} of this resource cannot be written into the code and {left === 1 ? "stays" : "stay"} listed.</p>}
      {error && <p className={`${shared.alert} ${styles.error}`} data-tone="bad" role="alert">{error}</p>}
    </li>
  );
}

function Expected({ environment, count, onStop }: { environment: string | null; count: number; onStop?(rule: Rule): void }) {
  const [open, setOpen] = useState(false);
  const q = useDecisions(environment, true, open);
  return (
    <div className={styles.expected}>
      <button type="button" className={`${shared.btn} ${shared.btnGhost}`} aria-expanded={open} onClick={() => setOpen(o => !o)}>
        {plural(count, "expected change")} hidden, {open ? "hide" : "show"}
      </button>
      {open && q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {open && q.isError && <p className={shared.alert} data-tone="bad" role="alert"><span>{failure(q.error)}</span><button type="button" className={shared.btn} onClick={() => void q.refetch()}>Try again</button></p>}
      {open && q.data && (
        <ul className={shared.plain} aria-label="Expected changes">
          {q.data.items.map(d => (
            <li key={d.id}>
              <span><b>{d.environment_name}</b> <code>{resourceName(d)}</code> <code>{d.field}</code></span>
              <span><code>{value(d, "code")}</code> in your code, <code>{value(d, "cloud")}</code> in the cloud</span>
              {d.rule && <small className={shared.hint}>Hidden by {d.rule.source === "builtin" ? "a built-in rule" : `a rule ${d.rule.created_by ? madeBy(d.rule.created_by) : "someone"} added`}: {d.rule.resource_type}, {d.rule.field}</small>}
              {d.rule && onStop && <button type="button" className={`${shared.btn} ${shared.btnSm}`} aria-label={`Stop hiding ${d.rule.resource_type} ${d.rule.field}`} onClick={() => onStop(d.rule!)}>Stop hiding</button>}
            </li>
          ))}
        </ul>
      )}
      {open && <p className={shared.hint}><a href="#/settings/infra">All expected change rules, in Settings</a></p>}
    </div>
  );
}

interface Done { id: string; also: string[]; name: string; text: string; build?: string; rule?: Rule; at?: string | null }
function said(r: Decided, also: string[]): Done {
  const d = r.decision;
  const id = d.id, name = [resourceName(d), d.field].filter(Boolean).join(" ");
  if (r.rule) return { id, also, name, rule: r.rule, text: `Hidden: ${plural(r.hidden, "change")} like this ${r.hidden === 1 ? "is" : "are"} now expected` };
  if (r.plan) return { id, also, name: also.length ? resourceName(d) : name, text: also.length ? `Put-back plan ready for all ${also.length + 1} changes,` : "Put-back plan ready,", build: `#/infra/build/${encodeURIComponent(d.environment_id)}?plan=${encodeURIComponent(r.plan.id)}` };
  return { id, also, name: also.length ? resourceName(d) : name, text: also.length ? `Accepted all ${also.length + 1} changes into code` : "Accepted into code" };
}

const environmentOf = (hash: string) => new URLSearchParams(hash.split("?")[1]).get("environment");

/** `#/infra/drift`: one decision for each field the cloud changed without a plan. */
export default function Drift({ hash }: { hash: string }) {
  const now = useNow(30_000);
  const client = useQueryClient();
  const viewer = useCan("infra", "viewer");
  const operator = useCan("infra", "operator");
  const chosen = environmentOf(hash);
  const all = useDecisions();
  const q = useDecisions(chosen);
  const envs = useEnvironments();
  const loaded = envs.data?.environments;
  const environments = loaded ?? [];
  const settings = useQuery({ queryKey: DRIFT_KEY, queryFn: () => getJson<DriftSettings>(DRIFT_URL), enabled: viewer, refetchInterval: d => (d.state.data?.checking ? 5_000 : 60_000) });
  const checking = settings.data?.checking ?? false;
  const [done, setDone] = useState<Done[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const was = useRef(checking);
  // The card that was pressed is gone, so the line saying what came of it takes the focus.
  const outcomes = useRef<HTMLUListElement>(null);
  useEffect(() => { (outcomes.current?.lastElementChild as HTMLElement | undefined)?.focus(); }, [done.length]);
  useEffect(() => {
    if (was.current && !checking) for (const key of [DECISIONS_KEY, ["infra", "environments"]]) void client.invalidateQueries({ queryKey: key });
    was.current = checking;
  }, [checking, client]);

  const refresh = () => {
    for (const key of [DECISIONS_KEY, RULES_KEY, ["infra", "environments"], ["infra", "environment"], ["infra", "drift"]]) void client.invalidateQueries({ queryKey: key });
  };
  const onDone = (r: Decided, together: string[]) => {
    setDone(list => [...list, { ...said(r, together), at: data?.checked_at }]);
    refresh();
  };
  const [toast, setToast] = useState<{ text: string; undo(): void } | null>(null);
  const stopHiding = (rule: Rule, after?: () => void) => {
    setNote(null);
    removeRule(rule.id).then(() => {
      after?.();
      refresh();
      setToast({ text: `${rule.field} changes are listed again.`, undo: () => { setToast(null); addRule(rule).then(refresh, err => setNote(failure(err))); } });
    }, err => setNote(failure(err)));
  };
  const [unread, setUnread] = useState<Record<string, string>>({});
  const onLog = useCallback((id: string, why: string | null) => setUnread(all => {
    if (why === null ? !(id in all) : all[id] === why) return all;
    const { [id]: _, ...rest } = all;
    return why === null ? rest : { ...rest, [id]: why };
  }), []);
  const whys = [...new Set(Object.values(unread))];
  const readingLog = useIsFetching({ queryKey: ["infra", "drift-source"] }) > 0;
  const checkNow = () => {
    setNote(null);
    postJson<DriftSettings>(`/api/infra/drift/check`).then(s => client.setQueryData(DRIFT_KEY, s), err => setNote(failure(err)));
  };
  const pick = (id: string | null) => { location.hash = id ? `#/infra/drift?environment=${encodeURIComponent(id)}` : "#/infra/drift"; };

  const data = q.data;
  const items = [...(data?.items ?? [])].filter(d => !done.some(x => (x.id === d.id || x.also.includes(d.id)) && x.at === data?.checked_at)).sort((a, b) => b.found_at.localeCompare(a.found_at));
  // One card for each resource of each environment, the newest change first.
  const groups = items.reduce<Decision[][]>((all, d) => { const at = all.find(g => g[0].environment_id === d.environment_id && g[0].key === d.key); if (at) at.push(d); else all.push([d]); return all; }, []);
  const chips = all.data?.environments ?? [];
  const failed = environments.filter(e => e.drift?.status === "failed" && (!chosen || e.id === chosen));
  // The editor sees drift from the last scan before a check has made a decision of it.
  const unchecked = environments.filter(e => (e.status === "drift" || e.drift?.status === "drifted") && (!chosen || e.id === chosen));
  // Only code written from the cloud, or applied, can be compared with the cloud.
  const comparable = environments.filter(e => (e.from_cloud || e.last_apply_at) && (!chosen || e.id === chosen));
  const compared = comparable.filter(e => e.drift && e.drift.status !== "failed").length;
  const notYet = comparable.filter(e => !e.drift).length;
  const watched = environments.filter(e => comparable.includes(e) || failed.includes(e));
  const gaps: Gap[] = watched.filter(e => !e.drift || e.drift.status === "failed").map(e => ({
    name: `${e.service} / ${e.name}`, kind: e.drift ? "failed" : "never", why: e.drift?.message, href: `#/infra/build/${encodeURIComponent(e.id)}`,
  }));
  const names = (list: typeof environments) => list.map(e => `${e.service} / ${e.name}`).join(", ");

  return (
    <div className={styles.page}>
      <h2 className={styles.heading}>Drift</h2>
      <p className={styles.lede}>The code is the boss. These resources changed in the cloud without a plan. <b>Accept into code</b> updates the code to match; <b>Put it back</b> shows the plan that reverts the change.</p>
      {q.isPending && <p className={shared.hint} role="status">Loading drift…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert"><span><b>Drift could not be loaded.</b> {failure(q.error)}</span><button type="button" className={shared.btn} onClick={() => void q.refetch()}>Try again</button></p>}
      {done.length > 0 && (
        <ul ref={outcomes} className={`${shared.plain} ${styles.done}`} role="status">
          {done.map(x => <li key={x.id} tabIndex={-1}><code>{x.name}</code> {x.text}{x.build && <> <a href={x.build}>open in Build</a></>}{x.rule && operator && <> <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => stopHiding(x.rule!, () => setDone(list => list.filter(y => y !== x)))}>Undo</button></>}</li>)}
        </ul>
      )}
      {data && (
        <>
          <div className={styles.filters} role="group" aria-label="Environment">
            {chips.length > 0 && <button type="button" className="okx-chip" aria-pressed={!chosen} onClick={() => pick(null)}>All ({all.data!.total})</button>}
            {chips.map(e => <button key={e.id} type="button" className="okx-chip" aria-pressed={chosen === e.id} onClick={() => pick(e.id)}>{e.name} ({e.count})</button>)}
          </div>
          {data.expected > 0 && <Expected key={chosen ?? ""} environment={chosen} count={data.expected} onStop={operator ? rule => stopHiding(rule) : undefined} />}
          {whys.length > 0 && (
            <p className={shared.alert} data-tone="warn" role="alert">
              <span><b>The activity log could not be read,</b> so who made some changes is unknown. {whys.join(" ")}</span>
              {/* aria-disabled keeps the focus on the button while the log is read. */}
              <button type="button" className={shared.btn} aria-disabled={readingLog} onClick={() => { if (!readingLog) void client.refetchQueries({ queryKey: ["infra", "drift-source"] }); }}>Check the log again</button>
            </p>
          )}
          {envs.isPending && <p className={shared.hint} role="status">Loading environments…</p>}
          {envs.isError && <Failed error={envs.error} kept={!!loaded} retry={() => void envs.refetch()} />}
          <Coverage total={watched.length} noun="environment" gaps={gaps} when={data.checked_at ? ago(data.checked_at, now) : null} />
          {items.length > 0 ? (
            <ul className={`${shared.plain} ${styles.cards}`}>
              {groups.map(ds => <Card key={ds[0].id} ds={ds} onLog={onLog} now={now} checkedAt={data.checked_at} fromCloud={!!environments.find(e => e.id === ds[0].environment_id)?.from_cloud} service={environments.find(e => e.id === ds[0].environment_id)?.service} onDone={onDone} />)}
            </ul>
          ) : (
            <div className={`${shared.island} ${styles.empty}`}>
              {chosen && (all.data?.total ?? 0) > 0
                ? <p>Nothing to decide in this environment. <a href="#/infra/drift">Show all environments</a></p>
                : loaded && <p>{comparable.length === 0 && unchecked.length === 0 ? <>Nothing to compare yet: no environment has code written from the cloud or has been applied. <a href="#/infra/code">Write the code</a> or <a href="#/infra/build">build one</a>.</>
                  : !data.checked_at ? "No drift to show. No check has run yet."
                  : unchecked.length > 0 ? `Nothing to decide here, but Build still shows ${names(unchecked)} as drifted. A put-back plan changes nothing until you apply it.`
                  : compared === 0 ? "Nothing has been compared yet."
                  : failed.length > 0 || notYet > 0 ? `No drift in what could be checked, as of ${ago(data.checked_at, now)}.`
                  : `No drift. ${compared === 1 ? "1 environment matches its" : `${compared} environments match their`} code as of the last check (${ago(data.checked_at, now)}).`}</p>}
              {operator && <button type="button" className={shared.btn} aria-disabled={checking} onClick={() => { if (!checking) checkNow(); }}>Check now</button>}
              {checking && <p role="status">Checking every environment now.</p>}
            </div>
          )}
        </>
      )}
      {note && <p className={shared.alert} data-tone="bad" role="alert">{note}</p>}
      {toast && <Toast text={toast.text} onUndo={toast.undo} onClose={() => setToast(null)} />}
    </div>
  );
}
