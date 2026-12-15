import { useState } from "react";
import { failure } from "../../api/http";
import { useOpenFix } from "../api";
import { Empty } from "../parts";
import s from "../Secops.module.css";
import { ClustersPage } from "./ClustersPage";
import { TurnOnDialog } from "./TurnOnDialog";
import type { KyvSuggestion } from "./model";
import { kyvGap, toClusters, toDetail, toFindings, toKyverno, turnOnBody, useClusterFindings, useClusterGaps, useClusters, useDetail, useKyverno, useTurnOn } from "./api";

export function ClustersScreen({ operator }: { operator: boolean }) {
  const cl = useClusters(), kv = useKyverno(), fs = useClusterFindings(), gp = useClusterGaps();
  const [openId, setOpenId] = useState<string | null>(null);
  const [turning, setTurning] = useState<KyvSuggestion | null>(null);
  const detail = useDetail(openId);
  const fix = useOpenFix();
  const turnOn = useTurnOn();
  const bad = cl.error ?? kv.error ?? fs.error;
  if (cl.isPending || kv.isPending || fs.isPending) return <p role="status" className={s.tiny}>Loading...</p>;
  if (bad || !cl.data || !kv.data || !fs.data) return <Empty title="Security did not answer">{failure(bad)}</Empty>;
  const view = toClusters(cl.data, toFindings(fs.data, cl.data), toKyverno(kv.data, cl.data, kyvGap(gp.data ?? [])), gp.data ?? []);
  return (
    <>
      <ClustersPage view={view} canFix={operator} busy={fix.isPending} error={fix.error ? failure(fix.error) : null}
        detail={id => (id === openId && detail.data ? toDetail(detail.data) : null)} onExpand={id => { fix.reset(); setOpenId(id); }} onOpenFix={fix.mutate}
        onConnectCluster={() => { location.hash = "#/settings/kubernetes"; }} onConnectRepo={() => { location.hash = "#/secops/connections"; }} onTurnOn={k => { turnOn.reset(); setTurning(k); }} />
      {turning && operator && <TurnOnDialog item={turning} view={view.kyverno} busy={turnOn.isPending} error={turnOn.error ? failure(turnOn.error) : null}
        onCancel={() => setTurning(null)} onSave={b => turnOn.mutate(turnOnBody(b, turning, kv.data), { onSuccess: () => setTurning(null) })} />}
    </>
  );
}
