import { useState } from "react";
import { failure } from "../../api/http";
import { Empty, Head } from "../parts";
import { useNotChecked, usePipeline, usePipelines, useRunFindings } from "./api";
import { PipelineDetailPage } from "./PipelineDetailPage";
import { PipelinesPage } from "./PipelinesPage";

const toFinding = (id: string) => { location.hash = `#/secops/finding/${id}`; };

function One({ repoId, name }: { repoId: string; name: string }) {
  const q = usePipeline(repoId, name);
  const back = () => { location.hash = "#/secops/pipelines"; };
  if (q.isPending) return <p role="status">Loading...</p>;
  if (q.error || !q.data) return <Empty title="This pipeline is not available">{failure(q.error)}</Empty>;
  return <PipelineDetailPage data={q.data} onBack={back} onFinding={toFinding} />;
}

/** at: the open pipeline as [repo id, name], from the address. */
export function PipelinesScreen({ at, scanning }: { at?: [string, string]; scanning: boolean }) {
  const [days, setDays] = useState<30 | 90>(30);
  const list = usePipelines(days);
  const gaps = useNotChecked();
  const found = useRunFindings();
  if (at) return <One repoId={at[0]} name={at[1]} />;
  // a read that failed is pending again while it is re-read: keep the page then
  if (list.isPending || (gaps.isPending && !gaps.errorUpdateCount) || (found.isPending && !found.errorUpdateCount)) return <p role="status">Loading...</p>;
  if (list.error || !list.data) return <Empty title="Security did not answer">{failure(list.error)}</Empty>;
  return (
    <>
      <Head title="Pipelines">How your pipelines run: success, flaky jobs, time and minutes. Worst first.</Head>
      {(gaps.errorUpdateCount || found.errorUpdateCount) > 0 && (!gaps.data || !found.data) && <Empty title="Security did not answer">{failure(gaps.error ?? found.error ?? "Part of this page could not be read.")}</Empty>}
      <PipelinesPage data={list.data} days={days} onDays={setDays} scanning={scanning} gaps={gaps.data?.not_checked ?? []}
        findings={found.data?.findings ?? null} onFinding={toFinding}
        onOpen={(r) => { location.hash = `#/secops/pipeline/${encodeURIComponent(r.repo.id)}/${encodeURIComponent(r.pipeline)}`; }} />
    </>
  );
}
