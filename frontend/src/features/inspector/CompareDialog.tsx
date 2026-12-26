import { useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import { failure, getJson } from "../../api/http";
import type { Provider, ResourceRow } from "../../api/types";
import { useClusters } from "../../api/useClusters";
import { useWatch } from "../../api/useWatch";
import ad from "../actions/ActionDialog.module.css";
import { DiffView } from "../actions/DiffView";
import cd from "../dock/ConfirmDialog.module.css";
import { DialogShell } from "../dock/ConfirmDialog";
import { rowTitle } from "../territories/model";
import { knownProvider, ProviderBadge } from "../territories/ProviderBadge";
import { leaveOut } from "./leaveOut";
import { podPath } from "./useDescribe";
import { resourcePath } from "./useResourceDescribe";
import s from "./CompareDialog.module.css";

/** What every Secret value reads as in the server's YAML: two of them can't be told apart. */
const HIDDEN = "•••••• (";

function useYaml(kindKey: string, cluster: string, ns: string | null, name: string) {
  return useQuery({
    queryKey: ["compare-yaml", cluster, kindKey, ns, name],
    queryFn: async () => {
      const path = kindKey === "pods" ? `${podPath(cluster, ns ?? "", name)}/yaml` : resourcePath(cluster, kindKey, ns, name, "yaml");
      return (await getJson<{ yaml: string }>(path)).yaml;
    },
    enabled: name !== "",
    retry: false,
  });
}

/**
 * This object's YAML beside another object's of the same kind, from any connected cluster. Read
 * only. The namespaces and names on offer are the ones the lists watch, so nothing new is asked of
 * a cluster until an object is picked.
 */
export default function CompareDialog({ row, kindKey, provider, onClose }: { row: ResourceRow; kindKey: string; provider: Provider; onClose: () => void }) {
  const id = useId();
  const first = useRef<HTMLSelectElement>(null);
  const clusters = useClusters().data ?? [];
  const watch = useWatch(kindKey);
  const [cluster, setCluster] = useState(row.cluster_id);
  const [pickedNs, setNs] = useState<string | null>(null);
  const [pickedName, setName] = useState<string | null>(null);
  const [all, setAll] = useState(false);

  const scoped = row.namespace !== null;
  const rows = [...(watch.rows[cluster]?.values() ?? [])].filter((r) => !(cluster === row.cluster_id && r.namespace === row.namespace && r.name === row.name));
  const namespaces = [...new Set(rows.map((r) => r.namespace ?? ""))].sort();
  // Until picked: the namespace holding an object of the same name, another one than this first.
  const same = rows.filter((r) => r.name === row.name).map((r) => r.namespace ?? "");
  const suggestedNs = same.find((n) => n !== row.namespace) ?? same[0] ?? (namespaces.includes(row.namespace ?? "") ? row.namespace! : namespaces[0] ?? "");
  const ns = scoped ? (pickedNs !== null && namespaces.includes(pickedNs) ? pickedNs : suggestedNs) : null;
  const inNs = rows
    .filter((r) => !scoped || r.namespace === ns)
    .sort((a, b) => Number(b.name === row.name) - Number(a.name === row.name) || rowTitle(a).localeCompare(rowTitle(b)));
  const name = inNs.some((r) => r.name === pickedName) ? pickedName! : inNs.find((r) => r.name === row.name)?.name ?? "";
  const other = inNs.find((r) => r.name === name);

  const nameOfCluster = (c: string) => clusters.find((x) => x.id === c)?.name ?? c;
  const label = (c: string, n: string | null, title: string) => [nameOfCluster(c), n, title].filter(Boolean).join(" / ");
  const mine = label(row.cluster_id, row.namespace, rowTitle(row));
  const theirs = other ? label(cluster, ns, rowTitle(other)) : "";

  const left = useYaml(kindKey, row.cluster_id, row.namespace, row.name);
  const right = useYaml(kindKey, cluster, ns, name);
  const state = watch.clusters[cluster];
  const unreachable = state?.state === "error" || state?.state === "absent";

  const both = left.data !== undefined && right.data !== undefined && name !== "" && !left.isError && !right.isError;
  const before = both ? (all ? left.data : leaveOut(left.data)) : "";
  const after = both ? (all ? right.data : leaveOut(right.data)) : "";
  const hidden = both && (before.includes(HIDDEN) || after.includes(HIDDEN));

  return createPortal(
    <DialogShell provider={provider} role="dialog" busy={false} onCancel={onClose} first={first} labelledBy={`${id}-title`} className={`${ad.dialog} ${s.dialog}`}>
      <div className={cd.where}>
        <ProviderBadge provider={knownProvider(provider)} />
        <span className={ad.path}>{mine}</span>
      </div>
      <h2 id={`${id}-title`} className={cd.title}>Compare with another {row.kind}</h2>
      <div className={ad.scroll}>
        <div className={s.fields}>
          <label>Cluster
            <select ref={first} className={ad.input} value={cluster} onChange={(e) => { setCluster(e.target.value); setNs(null); setName(null); }}>
              {clusters.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          {scoped && <label>Namespace
            <select className={ad.input} value={ns ?? ""} onChange={(e) => { setNs(e.target.value); setName(null); }}>
              {namespaces.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>}
          <label>Name
            <select className={ad.input} value={name} onChange={(e) => setName(e.target.value)}>
              <option value="" disabled>{inNs.length === 0 ? "Nothing to pick" : "Choose one"}</option>
              {inNs.map((r) => <option key={r.name} value={r.name}>{rowTitle(r)}</option>)}
            </select>
          </label>
        </div>
        {unreachable && <p className={cd.error} role="alert">{nameOfCluster(cluster)} can't be read: {state.message ?? "the cluster is not reachable"}</p>}
        {!unreachable && state?.state !== "ready" && <p className={s.note} role="status">Loading {nameOfCluster(cluster)}…</p>}
        {left.isError && <p className={cd.error} role="alert">Couldn't read {mine}: {failure(left.error)}</p>}
        {right.isError && <p className={cd.error} role="alert">Couldn't read {theirs || name}: {failure(right.error)}</p>}
        {name !== "" && !both && !left.isError && !right.isError && <p className={s.note} role="status">Loading the YAML…</p>}
        {both && <>
          <label className={s.all}>
            <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
            Show status and the other fields the cluster fills in
          </label>
          {hidden && <p className={s.note}>Secret values are hidden, so they can't be compared.</p>}
          {before === after && <p className={s.note} role="status">
            {hidden ? "Apart from the hidden values, no differences show" : "No differences"}{all ? "." : " in what is compared."}
          </p>}
          <DiffView before={before} after={after} heads={[mine, theirs]} />
        </>}
      </div>
      <div className={ad.actions}>
        <button type="button" className={ad.btn} onClick={onClose}>Close</button>
      </div>
    </DialogShell>,
    document.body,
  );
}
