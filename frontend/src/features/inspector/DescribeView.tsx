import { Fragment, useState } from "react";
import { useNow } from "../../hooks/useNow";
import type { Condition, ContainerInfo, EnvVar, EventInfo, Link, OwnerRef, PodDescribe, Volume } from "../../api/types";
import { LinkButton } from "../navigation/navigation";
import { formatAge } from "../territories/model";
import { Status } from "../territories/Status";
import { EventsTable } from "./EventsTable";
import { WhyBanner } from "./WhyBanner";
import s from "./DescribeView.module.css";

const UNKNOWN = "—";

/** "Today at 14:02, 2h ago"; another day reads "Nov 6 at 14:02, 1d ago". Seconds on request. */
function formatWhen(iso: string | null, now: Date, seconds = false): string {
  if (!iso) return UNKNOWN;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso;
  const time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: seconds ? "2-digit" : undefined });
  const sameDay = at.toDateString() === now.toDateString();
  const day = sameDay ? "Today" : at.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return `${day} at ${time}, ${formatAge(iso, now)} ago`;
}

/** "PodScheduled" → "Pod scheduled", "ContainersReady" → "Containers ready". */
function conditionLabel(type: string): string {
  const words = type.replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** The backend writes terminated states as "Terminated: <reason> (exit <code>)", or without the
 * reason when Kubernetes gives none: "Terminated (exit <code>)". */
function failedTermination(state: string | null): boolean {
  if (!state?.startsWith("Terminated")) return false;
  const code = /\(exit (-?\d+)\)/.exec(state);
  return code !== null && Number(code[1]) !== 0;
}

const MARK: Record<string, string> = { True: "✓", False: "✕" };

function ConditionChip({ c }: { c: Condition }) {
  const why = [c.reason, c.message].filter(Boolean).join(": ");
  const failing = c.status !== "True";
  return (
    <li className={`${s.cond}${failing && why ? ` ${s.failing}` : ""}`} data-status={c.status} title={why || `${c.type}: ${c.status}`}>
      <span className={s.mark} aria-hidden="true">{MARK[c.status] ?? "?"}</span>
      <span data-status={c.status}>{conditionLabel(c.type)}</span>
      {failing && why && <span className={s.why}>{why}</span>}
    </li>
  );
}

interface Actions {
  onNodeShell?: (node: string) => void;
  onOwnerLogs?: (owner: OwnerRef) => void;
  /** A container card's own buttons: its logs (the run before the last restart when `previous`) and a shell in it. */
  onContainerLogs?: (container: string, previous?: boolean) => void;
  onContainerShell?: (container: string) => void;
  /** Why the shell is off for this person (a Viewer), shown on the button. */
  shellOff?: string | null;
  /** Jump to an object the pod points at; without it, names are plain text. */
  onLink?: (link: Link) => void;
}

/** `text` as a link to `link` when there is somewhere to go, else as plain text. */
function Linked({ text, link, onLink }: { text: string; link: Link | null | undefined; onLink?: (link: Link) => void }) {
  return link && onLink ? <LinkButton link={link} onLink={onLink}>{text}</LinkButton> : <span>{text}</span>;
}

function Volumes({ volumes, onLink }: { volumes: Volume[]; onLink?: (link: Link) => void }) {
  return (
    <div className={s.vols}>
      <h6 className={s.sub}>Volumes</h6>
      <ul className={s.volList} aria-label="Volumes">
        {volumes.map((v) => (
          <li key={v.name} className={s.vol} data-testid={`volume-${v.name}`}>
            <span className={s.volName}>{v.name}</span>
            <span className={s.volType}>{v.type}</span>
            {v.link && <Linked text={v.link.name} link={v.link} onLink={onLink} />}
          </li>
        ))}
      </ul>
    </div>
  );
}

function PodSection({ data, now, onNodeShell, onOwnerLogs, onLink, shellOff }: { data: PodDescribe; now: Date } & Actions) {
  const { pod } = data;
  const owner = pod.owner;
  const labels = Object.entries(data.labels);
  const annotations = Object.entries(data.annotations);
  return (
    <section className={s.col} aria-label="Pod">
      <h5 className={s.h}>Pod</h5>
      <dl className={s.kv}>
        <dt>Status</dt>
        <dd><Status label={pod.status} cls={pod.status_class} /></dd>
        <dt>Node</dt>
        <dd title={pod.node ?? undefined} className={s.nodeRow}>
          {pod.node ? <Linked text={pod.node} link={pod.node_link} onLink={onLink} /> : <span>{UNKNOWN}</span>}
          {pod.node && onNodeShell && (
            <button type="button" className={s.ctrAct} disabled={!!shellOff} title={shellOff ?? undefined} onClick={() => onNodeShell(pod.node!)}>Node shell</button>
          )}
        </dd>
        <dt>Pod IP</dt>
        <dd className={s.num}>{pod.pod_ip ?? UNKNOWN}</dd>
        <dt>Host IP</dt>
        <dd className={s.num}>{pod.host_ip ?? UNKNOWN}</dd>
        <dt>QoS class</dt>
        <dd>{pod.qos ?? UNKNOWN}</dd>
        <dt>Controlled by</dt>
        <dd title={owner ? `${owner.kind} ${owner.name}` : undefined}>
          {owner ? <Linked text={`${owner.kind} ${owner.name}`} link={owner.link} onLink={onLink} /> : <span>Nothing (a bare pod)</span>}
          {owner?.selector && onOwnerLogs && (
            <button type="button" className={s.link} title={`Logs of every pod matching ${owner.selector}`} onClick={() => onOwnerLogs(owner)}>
              All pods' logs
            </button>
          )}
        </dd>
        <dt>Service account</dt>
        <dd>{pod.service_account ? <Linked text={pod.service_account} link={pod.service_account_link} onLink={onLink} /> : UNKNOWN}</dd>
        <dt>Started</dt>
        <dd title={pod.started_at ?? undefined}>{pod.started_at ? formatWhen(pod.started_at, now) : "Not started"}</dd>
      </dl>
      {data.conditions.length > 0 && (
        <ul className={s.conds} aria-label="Conditions">
          {[...data.conditions].sort((a, b) => Number(a.status === "True") - Number(b.status === "True")).map((c) => <ConditionChip key={c.type} c={c} />)}
        </ul>
      )}
      {data.volumes.length > 0 && <Volumes volumes={data.volumes} onLink={onLink} />}
      {labels.length > 0 && (
        <ul className={s.tags} aria-label="Labels">
          {labels.map(([k, v]) => <li key={k} className={s.tag} title={`${k}=${v}`}>{`${k}=${v}`}</li>)}
        </ul>
      )}
      {annotations.length > 0 && (
        <details className={s.more}>
          <summary>{annotations.length === 1 ? "1 annotation" : `${annotations.length} annotations`}</summary>
          <ul className={s.tags}>
            {annotations.map(([k, v]) => <li key={k} className={`${s.tag} ${s.long}`} title={`${k}=${v}`}>{`${k}=${v}`}</li>)}
          </ul>
        </details>
      )}
    </section>
  );
}

const RESOURCE_LABEL: Record<string, string> = { cpu: "CPU", memory: "Memory" };

function resourceKeys(c: ContainerInfo): string[] {
  const rest = new Set([...Object.keys(c.requests), ...Object.keys(c.limits)]);
  rest.delete("cpu");
  rest.delete("memory");
  return ["cpu", "memory", ...[...rest].sort()];
}

function Resource({ c, k }: { c: ContainerInfo; k: string }) {
  const hit = c.limit_hit.includes(k);
  const name = RESOURCE_LABEL[k] ?? k;
  return (
    <>
      <dt>{name} request</dt>
      <dd className={s.num}>{c.requests[k] ?? "Not set"}</dd>
      <dt>{name} limit</dt>
      <dd className={s.num}>
        <span className={hit ? s.over : undefined} data-tone={hit ? "bad" : undefined} title={hit ? "This container ran into this limit" : undefined}>
          {c.limits[k] ?? "Not set"}
        </span>
      </dd>
    </>
  );
}

function Env({ e, onLink }: { e: EnvVar; onLink?: (link: Link) => void }) {
  return (
    <li className={s.env} data-testid={`env-${e.name}`}>
      <span className={s.envName}>{e.name}</span>
      <span className={s.envDetails}>
        {e.value !== null && (
          <span className={s.envValue} data-testid="env-value" title={e.value}>{e.value === "" ? '""' : e.value}</span>
        )}
        {(e.source !== null || e.value === null) && (
          <span className={s.envSource}>
            from {e.source ? <Linked text={e.source} link={e.link} onLink={onLink} /> : "a reference the console can't name"}
          </span>
        )}
      </span>
    </li>
  );
}

type ContainerKind = "init" | "ephemeral" | null;
const KIND_TAG: Record<Exclude<ContainerKind, null>, string> = { init: "Init", ephemeral: "Ephemeral" };

function ContainerCard({ c, kind, now, onLink, onContainerLogs, onContainerShell, shellOff }: { c: ContainerInfo; kind: ContainerKind; now: Date } & Pick<Actions, "onLink" | "onContainerLogs" | "onContainerShell" | "shellOff">) {
  // Healthy containers start folded to their header, as in the mockup; anything worth a look starts open.
  const troubled = c.state_class === "bad" || c.state_class === "warn" || c.restarts > 0 || c.limit_hit.length > 0;
  const [open, setOpen] = useState(troubled);
  // Old trouble stops shouting once the container runs and is ready again.
  const lastBad = failedTermination(c.last_state) && !(c.state === "Running" && c.ready);
  const probes = Object.entries(c.probes);
  return (
    <article className={`${s.ctr}${open ? "" : ` ${s.mini}`}`} data-testid={`ctr-${c.name}`} aria-label={`Container ${c.name}`}>
      <div className={s.ctrHead}>
        <button type="button" className={s.ctrFold} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          <b className={s.ctrName}>{c.name}</b>
          {kind && <span className={s.kindTag}>{KIND_TAG[kind]}</span>}
          <span className={`${s.img} mono`} title={c.image}>{c.image}</span>
        </button>
        {(onContainerLogs || onContainerShell) && (
          <div className={s.ctrActs}>
            {onContainerLogs && <button type="button" className={s.ctrAct} aria-label={`Logs of ${c.name}`} onClick={() => onContainerLogs(c.name)}>Logs</button>}
            {onContainerLogs && c.restarts > 0 && (
              <button type="button" className={s.ctrAct} aria-label={`Previous logs of ${c.name}`} onClick={() => onContainerLogs(c.name, true)}>Previous logs</button>
            )}
            {onContainerShell && c.state === "Running" && (
              <button type="button" className={s.ctrAct} disabled={!!shellOff} title={shellOff ?? undefined} aria-label={`Shell of ${c.name}`} onClick={() => onContainerShell(c.name)}>Shell</button>
            )}
          </div>
        )}
        <span className={s.ctrState}><Status label={c.state} cls={c.state_class} /></span>
      </div>
      {open && (
        <div className={s.ctrBody}>
          <dl className={`${s.kv} ${s.ctrKv}`}>
            <dt>Last state</dt>
            <dd title={c.last_state ?? undefined}>
              {c.last_state ? (
                <span className={lastBad ? s.over : undefined} data-tone={lastBad ? "bad" : undefined}>{c.last_state}</span>
              ) : "None"}
            </dd>
            {c.last_finished_at && (
              <>
                <dt>Finished</dt>
                <dd title={c.last_finished_at}>{formatWhen(c.last_finished_at, now, true)}</dd>
              </>
            )}
            <dt>Restarts</dt>
            <dd className={s.num}>{c.restarts}</dd>
            <dt>Ready</dt>
            <dd>{c.ready ? "Yes" : "No"}</dd>
            <dt>Ports</dt>
            <dd>{c.ports.length ? c.ports.join(", ") : "None"}</dd>
          </dl>
          <dl className={`${s.kv} ${s.ctrKv}`}>
            {resourceKeys(c).map((k) => <Resource key={k} c={c} k={k} />)}
            {probes.map(([kind, text]) => (
              <Fragment key={kind}>
                <dt>{kind.charAt(0).toUpperCase() + kind.slice(1)}</dt>
                <dd title={text}>{text}</dd>
              </Fragment>
            ))}
          </dl>
          <div className={s.wide}>
            <h6 className={s.sub}>Environment</h6>
            {c.env.length > 0 ? (
              <ul className={s.envs}>{c.env.map((e, i) => <Env key={`${e.name}\u0000${i}`} e={e} onLink={onLink} />)}</ul>
            ) : (
              <p className={s.none}>No environment variables declared</p>
            )}
          </div>
          {c.mounts.length > 0 && (
            <div className={s.wide}>
              <h6 className={s.sub}>Mounts</h6>
              <ul className={s.mounts}>{c.mounts.map((m) => <li key={m} title={m}>{m}</li>)}</ul>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

/**
 * The Describe tab: pod, containers and events side by side, as in the Territories mockup.
 * `onNodeShell` / `onOwnerLogs` add "Node shell" by the node and "All pods' logs" by the owner;
 * `onLink` makes the owner, node, service account, env sources and volumes links.
 */
/** In the pod's details the events read as a story: newest first, the ones without a time last. */
const newestFirst = (events: EventInfo[]) => [...events].sort((a, b) => (b.last_seen ? Date.parse(b.last_seen) : -Infinity) - (a.last_seen ? Date.parse(a.last_seen) : -Infinity));

export function DescribeView({ data, clusterId, onEvents, onNodeShell, onOwnerLogs, onLink, onContainerLogs, onContainerShell, shellOff }: { data: PodDescribe; clusterId: string; onEvents?: () => void } & Actions) {
  const now = useNow(60_000);
  const containers: [ContainerInfo, ContainerKind][] = [
    ...data.init_containers.map((c): [ContainerInfo, ContainerKind] => [c, "init"]),
    ...data.containers.map((c): [ContainerInfo, ContainerKind] => [c, null]),
    ...data.ephemeral_containers.map((c): [ContainerInfo, ContainerKind] => [c, "ephemeral"]),
  ];
  return (
    <>
    {data.why && <WhyBanner why={data.why} clusterId={clusterId} namespace={data.pod.namespace} pod={data.pod.name} onLogs={onContainerLogs} onEvents={onEvents} />}
    <div className={s.desc}>
      <PodSection data={data} now={now} onNodeShell={onNodeShell} onOwnerLogs={onOwnerLogs} onLink={onLink} shellOff={shellOff} />
      <section className={s.col} aria-label="Containers">
        <h5 className={s.h}>Containers</h5>
        {containers.length === 0 ? (
          <p className={s.none}>No containers</p>
        ) : (
          containers.map(([c, kind]) => <ContainerCard key={`${kind ?? "main"}:${c.name}`} c={c} kind={kind} now={now} onLink={onLink} onContainerLogs={onContainerLogs} onContainerShell={onContainerShell} shellOff={shellOff} />)
        )}
      </section>
      <section className={s.col} aria-label="Events">
        <h5 className={s.h}>Events</h5>
        <EventsTable events={newestFirst(data.events)} error={data.events_error} view={JSON.stringify([data.pod.namespace, data.pod.name])} />
      </section>
    </div>
    </>
  );
}
