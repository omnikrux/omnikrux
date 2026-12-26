import { useCan } from "../../api/useCan";
import { useEffect, useRef } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useInstalled } from "../../features/shell/installedApps";
import type { Cluster } from "../../api/types";
import { DOT } from "../sidebar/Sidebar";
import s from "./MonitoringHome.module.css";

interface Props {
  clusters: UseQueryResult<Cluster[]>;
  /** Whether the keyboard is free for the first button as it appears. */
  mayFocus(): boolean;
  onSetup(clusterId?: string): void;
  onOpenSettings(): void;
  /** A server that reports itself needs no project: a way in for someone with nothing connected. */
  onAddServer(): void;
}

/** No project yet: a way to make the first one, from a known cluster in one click. */
export function FirstUse({ clusters, mayFocus, onSetup, onOpenSettings, onAddServer }: Props) {
  const first = useRef<HTMLButtonElement>(null);
  const list = clusters.data;
  const admin = useCan("monitoring", "admin");
  // Without the Kubernetes app, and no cluster added in Settings, nothing here speaks of clusters.
  // shortcut: plain also shows while the clusters load, so a cluster added in Settings can flash the plain text once; upgrade if it is noticed.
  const plain = !useInstalled().has("kubernetes") && !list?.length;
  useEffect(() => { if (mayFocus()) first.current?.focus(); }, [mayFocus, list?.length]);

  return (
    <section className={s.first} aria-labelledby="monitoring-first-title">
      <h1 id="monitoring-first-title" className={s.title}>Set up your first project</h1>
      <p className={s.lede}>{plain ? "A project gathers the sources for one thing you run, like a server, a Docker host or an app." : "A project gathers the sources for one thing you run, like a cluster, and shows only its own data."}</p>
      {!admin && <p className={s.note}>Setting one up needs the Admin role in Monitoring.</p>}
      {admin && !plain && clusters.isPending && <p className={s.note} role="status">Loading clusters…</p>}
      {admin && !plain && clusters.isError && !list && (
        <div className={s.note} role="alert">
          <p>{failure(clusters.error, "try again")}</p>
          <div className={s.actions}>
            <button ref={first} type="button" className={s.secondary} onClick={() => void clusters.refetch()}>Try again</button>
            <button type="button" className={s.primary} onClick={() => onSetup()}>Set up a project</button>
          </div>
        </div>
      )}
      {admin && list && list.length > 0 && (
        <div className={s.starts}>
          {list.map((c, i) => (
            <button key={c.id} ref={i === 0 ? first : undefined} type="button" className={s.start} onClick={() => onSetup(c.id)}>
              <i className={s.dot} style={{ background: c.provider in DOT ? DOT[c.provider] : DOT.custom }} aria-hidden="true" />
              <span className={s.startName}>{c.name}</span>
              <span className={s.startSub}>Kubernetes cluster</span>
            </button>
          ))}
          <button type="button" className={`${s.start} ${s.startOther}`} onClick={() => onSetup()}>Something else…</button>
        </div>
      )}
      {admin && plain && (
        <div className={s.actions}>
          <button ref={first} type="button" className={s.primary} onClick={() => onSetup()}>Set up a project</button>
        </div>
      )}
      {admin && !plain && list && list.length === 0 && (
        <div className={s.note}>
          <p>No Kubernetes clusters are connected yet. Add one in Settings, or set up a project for anything else.</p>
          <div className={s.actions}>
            <button ref={first} type="button" className={s.secondary} onClick={onOpenSettings}>Open Settings</button>
            <button type="button" className={s.primary} onClick={() => onSetup()}>Set up a project</button>
          </div>
        </div>
      )}
      {admin && (
        <div className={s.note}>
          <p>Only want to watch a server? It needs no project.</p>
          <div className={s.actions}>
            <button type="button" className={s.secondary} onClick={onAddServer}>Add a server</button>
          </div>
        </div>
      )}
    </section>
  );
}
