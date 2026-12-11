import { useEffect, useRef, useState } from "react";
import { STATE_SERVICE } from "../roles";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, postJson } from "../../api/http";
import { useCan } from "../../api/useCan";
import { useNow } from "../../hooks/useNow";
import { ago } from "../api";
import { useEnvironments } from "../build/api";
import { plural } from "../discovery/parts";
import { DRIFT_KEY, DRIFT_URL, type DriftSettings } from "../CloudSettings";
import shared from "../Infra.module.css";
import { decide, DECISIONS_KEY, getSource, RULES_KEY, useDecisions, type Choice, type Decided, type Decision, type Source } from "./api";
import styles from "./Drift.module.css";

const NO_EVENT = "No activity-log event explains this change. It may be older than 90 days, or logging was off when it happened.";

/** Plain sentences for the settings people care most about; anything else is named after its field. */
const HEADLINE: Record<string, string> = {
  publicly_accessible: "Public access setting changed", block_public_access: "Public access block changed", public_network_access_enabled: "Public network access setting changed",
  ingress: "Incoming traffic rules changed", egress: "Outgoing traffic rules changed", network_rules: "Network rules changed",
  encrypted: "Encryption setting changed", storage_encrypted: "Encryption setting changed", kms_key_id: "Encryption key changed", policy: "Access policy changed",
  instance_type: "Instance size changed", instance_class: "Instance size changed", size: "Size changed", desired_capacity: "Number of instances changed",
};
export function headline(d: Pick<Decision, "field" | "missing" | "extra">): string {
  if (d.missing) return "Gone from the cloud";
  if (d.extra) return "In the cloud but not in your code";
  const parts = (d.field ?? "").replace(/^(core|extras)\./, "").split(".");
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

function SourceLine({ d, now, seen }: { d: Decision; now: Date; seen: boolean }) {
  const q = useQuery({
    // A changed cloud value is another change, so it is looked up again.
    queryKey: ["infra", "drift-source", d.id, JSON.stringify(d.cloud)], queryFn: () => getSource(d.id),
    enabled: seen && !d.source, staleTime: Infinity, retry: false,
  });
  const s: Source | undefined = d.source ?? q.data;
  const again = <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={q.isFetching} onClick={() => void q.refetch()}>Try again</button>;
  if (q.isError && !s) return <p className={styles.why} role="alert">The activity log could not be read. {failure(q.error)} {again}</p>;
  if (!s) return <p className={styles.nolog} role="status">Looking in the activity log</p>;
  if (s.status === "unavailable") return <p className={styles.why}>The activity log could not be read. {s.message} {again}</p>;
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

function Card({ d, now, checkedAt, fromCloud, service, onDone }: { d: Decision; now: Date; checkedAt: string | null; fromCloud: boolean; service?: string; onDone(r: Decided): void }) {
  const [ref, seen] = useSeen<HTMLLIElement>();
  const operator = useCan("infra", service === STATE_SERVICE ? "admin" : "operator", { environment: d.environment_id });
  const viewer = useCan("infra", "viewer");
  const everywhere = useCan("infra", "operator");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const choose = (choice: Choice) => {
    setBusy(true);
    setError(null);
    decide(d.id, choice).then(onDone, err => setError(failure(err))).finally(() => setBusy(false));
  };
  const hot = d.suggestion === "put_back";
  const button = (choice: "put_back" | "accept", label: string) => (
    <button key={choice} type="button" className={`${shared.btn} ${d.suggestion === choice ? shared.btnPrimary : ""}`} disabled={busy} onClick={() => choose(choice)}>{label}</button>
  );
  // The server refuses to accept these: there is no live value to write into the code.
  const canAccept = d.can_accept && !d.missing && !d.extra && !d.sensitive;
  const buttons = [button("put_back", "Put it back"), canAccept && button("accept", "Accept into code")];
  if (d.suggestion === "accept") buttons.reverse();
  const title = `drift-${d.id}`;
  return (
    <li ref={ref} className={`${shared.island} ${styles.card}`} data-tone={hot ? "bad" : "warn"} aria-labelledby={title}>
      <div className={styles.head}>
        <div className={styles.title}>
          <h2 id={title}>{headline(d)}</h2>
          <p>in <b>{d.environment_name}</b>{checkedAt && `, read ${ago(checkedAt, now)}`}</p>
          <code>{resourceName(d)}</code>
        </div>
        <time className={styles.found} dateTime={d.found_at}>found {clock(d.found_at, now)}</time>
      </div>
      {d.field && <code className={styles.field}>{d.field}</code>}
      <dl className={styles.diff}>
        <div><dt>In your code</dt><dd className={d.sensitive || d.missing || d.extra ? undefined : styles.old}>{value(d, "code")}</dd></div>
        <div className={styles.now}><dt>In the cloud now</dt><dd>{value(d, "cloud")}</dd></div>
      </dl>
      <div className={styles.source}><SourceLine d={d} now={now} seen={seen} /></div>
      <div className={styles.acts}>
        {operator && buttons}
        {viewer && !d.can_accept && fromCloud && <a className={shared.btn} href="#/infra/code">Write the code again to take the cloud's values</a>}
        {operator && d.suggestion && (hot || canAccept) && <span className={shared.hint}>
          {d.missing ? "Suggested: Put it back, it is gone from the cloud" : hot ? "Suggested: Put it back, a security setting" : "Suggested: Accept into code, not a security setting"}
        </span>}
        {everywhere && d.field && <button type="button" className={`${shared.btn} ${shared.btnGhost} ${shared.push}`} disabled={busy} onClick={() => choose("expect")}>Always expect this kind of change</button>}
      </div>
      {error && <p className={`${shared.alert} ${styles.error}`} data-tone="bad" role="alert">{error}</p>}
    </li>
  );
}

function Expected({ environment, count }: { environment: string | null; count: number }) {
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
              {d.rule && <small className={shared.hint}>Hidden by {d.rule.source === "builtin" ? "a built-in rule" : `a rule ${d.rule.created_by ?? "someone"} added`}: {d.rule.resource_type}, {d.rule.field}</small>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface Done { id: string; name: string; text: string; build?: string; at?: string | null }
function said(r: Decided): Done {
  const d = r.decision;
  const id = d.id, name = [resourceName(d), d.field].filter(Boolean).join(" ");
  if (r.rule) return { id, name, text: `Hidden: ${plural(r.hidden, "change")} like this ${r.hidden === 1 ? "is" : "are"} now expected` };
  if (r.plan) return { id, name, text: "Put-back plan ready,", build: `#/infra/build/${encodeURIComponent(d.environment_id)}?plan=${encodeURIComponent(r.plan.id)}` };
  return { id, name, text: "Accepted into code" };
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
  const loaded = useEnvironments().data?.environments;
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

  const onDone = (r: Decided) => {
    setDone(list => [...list, { ...said(r), at: data?.checked_at }]);
    for (const key of [DECISIONS_KEY, RULES_KEY, ["infra", "environments"], ["infra", "environment"], ["infra", "drift"]]) void client.invalidateQueries({ queryKey: key });
  };
  const checkNow = () => {
    setNote(null);
    postJson<DriftSettings>(`/api/infra/drift/check`).then(s => client.setQueryData(DRIFT_KEY, s), err => setNote(failure(err)));
  };
  const pick = (id: string | null) => { location.hash = id ? `#/infra/drift?environment=${encodeURIComponent(id)}` : "#/infra/drift"; };

  const data = q.data;
  const items = [...(data?.items ?? [])].filter(d => !done.some(x => x.id === d.id && x.at === data?.checked_at)).sort((a, b) => b.found_at.localeCompare(a.found_at));
  const chips = all.data?.environments ?? [];
  const failed = environments.filter(e => e.drift?.status === "failed" && (!chosen || e.id === chosen));
  // The editor sees drift from the last scan before a check has made a decision of it.
  const unchecked = environments.filter(e => (e.status === "drift" || e.drift?.status === "drifted") && (!chosen || e.id === chosen));
  const names = (list: typeof environments) => list.map(e => `${e.service} / ${e.name}`).join(", ");

  return (
    <div className={styles.page}>
      <h2 className={styles.heading}>Drift</h2>
      <p className={styles.lede}>The code is the boss. These resources changed in the cloud without a plan. <b>Accept into code</b> updates the code to match; <b>Put it back</b> shows the plan that reverts the change.</p>
      {q.isPending && <p className={shared.hint} role="status">Loading drift…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert"><span><b>Drift could not be loaded.</b> {failure(q.error)}</span><button type="button" className={shared.btn} onClick={() => void q.refetch()}>Try again</button></p>}
      {done.length > 0 && (
        <ul ref={outcomes} className={`${shared.plain} ${styles.done}`} role="status">
          {done.map(x => <li key={x.id} tabIndex={-1}><code>{x.name}</code> {x.text}{x.build && <> <a href={x.build}>open in Build</a></>}</li>)}
        </ul>
      )}
      {data && (
        <>
          <div className={styles.filters} role="group" aria-label="Environment">
            {chips.length > 0 && <button type="button" className="okx-chip" aria-pressed={!chosen} onClick={() => pick(null)}>All ({all.data!.total})</button>}
            {chips.map(e => <button key={e.id} type="button" className="okx-chip" aria-pressed={chosen === e.id} onClick={() => pick(e.id)}>{e.name} ({e.count})</button>)}
          </div>
          {data.expected > 0 && <Expected key={chosen ?? ""} environment={chosen} count={data.expected} />}
          {failed.length > 0 && <p className={shared.alert} data-tone="warn"><span><b>Could not check</b> {names(failed)}, so changes there may be missing from this page.</span></p>}
          {items.length > 0 ? (
            <ul className={`${shared.plain} ${styles.cards}`}>
              {items.map(d => <Card key={d.id} d={d} now={now} checkedAt={data.checked_at} fromCloud={!!environments.find(e => e.id === d.environment_id)?.from_cloud} service={environments.find(e => e.id === d.environment_id)?.service} onDone={onDone} />)}
            </ul>
          ) : (
            <div className={`${shared.island} ${styles.empty}`}>
              {chosen && (all.data?.total ?? 0) > 0
                ? <p>Nothing to decide in this environment. <a href="#/infra/drift">Show all environments</a></p>
                : <p>{!data.checked_at ? "No drift to show. No check has run yet."
                  : !loaded ? "Nothing to decide."
                  : unchecked.length > 0 ? `Nothing to decide here, but Build still shows ${names(unchecked)} as drifted. A put-back plan changes nothing until you apply it.`
                  : failed.length > 0 ? `No drift in what could be checked, as of ${ago(data.checked_at, now)}.`
                  : `No drift. Every environment matches its code as of the last check (${ago(data.checked_at, now)}).`}</p>}
              {operator && <button type="button" className={shared.btn} aria-disabled={checking} onClick={() => { if (!checking) checkNow(); }}>Check now</button>}
              {checking && <p role="status">Checking every environment now.</p>}
              {note && <p className={shared.alert} data-tone="bad" role="alert">{note}</p>}
            </div>
          )}
        </>
      )}
    </div>
  );
}
