import { useState } from "react";
import { failure } from "../../api/http";
import { useOpenFix } from "../api";
import { toDetail, useClusters, useDetail } from "../clusters/api";
import { Empty } from "../parts";
import s from "../Secops.module.css";
import { ExposurePage } from "./ExposurePage";
import { FixFirst } from "./FixFirst";
import e from "./Exposure.module.css";
import { useExposure, useFixFirst, useMarkPublic } from "./api";

const HASH = { repo: "#/secops/connections", cluster: "#/settings/clusters", cloud: "#/infra" } as const;

export function ExposureScreen({ operator }: { operator: boolean }) {
  const q = useExposure();
  const mark = useMarkPublic();
  if (q.isPending) return <p role="status" className={s.tiny}>Loading...</p>;
  if (q.error || !q.data) return <Empty title="Security did not answer">{failure(q.error)}</Empty>;
  return <ExposurePage data={q.data} canMark={operator} busy={mark.isPending} error={mark.error ? failure(mark.error) : null}
    onPublic={(id, reason, done) => mark.mutate({ id, reason }, { onSuccess: done })} onConnect={w => { location.hash = HASH[w]; }} />;
}

/** Overview's block. While loading it shows a frame; a failed read says so and never leaves an old list standing. */
export function FixFirstBlock({ operator }: { operator: boolean }) {
  const q = useFixFirst(), ex = useExposure();
  const [openId, setOpenId] = useState<string | null>(null);
  const detail = useDetail(openId);
  const fix = useOpenFix();
  const names = new Map(useClusters().data?.clusters?.map(c => [c.id, c.name]));
  const src = ex.data?.sources;
  if (q.isPending) return <section className={e.fh} aria-label="Fix first" aria-busy="true"><div className={e.hd}><h3>Fix first</h3><span role="status">Reading...</span></div></section>;
  if (q.error) return <p className={s.err} role="alert">Fix first is not available: {failure(q.error)}</p>;
  if (!q.data?.items) return null;
  if (!src || (!q.data.items.length && !src.repos.read && !src.clusters.length && !src.clouds.length)) return null; // nothing read: no "nothing found"
  const read = `Read: ${src.repos.read} repos, ${src.clusters.filter(x => x.read).length} clusters, ${src.clouds.filter(x => x.read).length} cloud accounts.`;
  return <FixFirst data={q.data} read={read} canFix={operator} names={names} busy={fix.isPending} error={fix.error ? failure(fix.error) : null}
    detail={id => (id === openId && detail.data ? toDetail(detail.data) : null)} onExpand={id => { fix.reset(); setOpenId(id); }} onOpenFix={fix.mutate} />;
}
