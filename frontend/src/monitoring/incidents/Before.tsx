// What changed in the hour before an incident opened, from the hub's change timeline (X244). A hub
// too old to keep one answers 404: then this is the audit log, for people who may read it, which
// knows only changes made through OmniKrux and says so (M24).

import { useQuery } from "@tanstack/react-query";
import { useCan } from "../../api/useCan";
import { UNREADABLE_ANSWER } from "../api/query";
import { sentenceOf } from "../../features/audit/labels";
import type { AuditPage } from "../../api/types";
import { ChangeTimeline } from "../../features/changes/ChangeTimeline";
import { changesHash } from "../../features/changes/words";
import { clockTime } from "../alerts/page/words";
import v from "../alerts/silences/Silences.module.css";
import s from "./Incidents.module.css";

export const NONE_BEFORE = "No change made through OmniKrux in the hour before.";
export const ONLY_AUDITORS = "Only people with the Auditor role can see the changes made before an incident.";
export const ONLY_OMNIKRUX = "This lists only changes made through OmniKrux. A change made anywhere else is not in it.";
const HOUR = 3_600_000;
const LIMIT = 20;

async function read(openedAt: string, signal?: AbortSignal): Promise<AuditPage> {
  const end = new Date(openedAt).getTime();
  const q = new URLSearchParams({ changes: "true", since: new Date(end - HOUR).toISOString(), until: new Date(end).toISOString(), limit: String(LIMIT) });
  const res = await fetch(`/api/audit?${q}`, signal ? { signal } : {});
  if (!res.ok) throw new Error(UNREADABLE_ANSWER);
  return (await res.json()) as AuditPage;
}

export function ChangesBefore({ openedAt }: { openedAt: string }) {
  const end = new Date(openedAt).getTime();
  const window = { since: new Date(end - HOUR).toISOString(), until: new Date(end).toISOString() };
  return (
    <div className={s.section}>
      <h3 className={s.sectionTitle}>Changed just before</h3>
      <ChangeTimeline {...window} limit={LIMIT} seeMore={changesHash(window)} older={<FromAuditLog openedAt={openedAt} />} />
    </div>
  );
}

function FromAuditLog({ openedAt }: { openedAt: string }) {
  const auditor = useCan("omnikrux", "auditor");
  const query = useQuery<AuditPage, Error>({
    queryKey: ["monitoring", "incidents", "before", openedAt], queryFn: ({ signal }) => read(openedAt, signal), enabled: auditor, retry: false, staleTime: 60_000,
  });
  let body;
  if (!auditor) body = <p className={v.empty}>{ONLY_AUDITORS}</p>;
  else if (query.isError) body = <p className={v.formError} role="alert">The changes couldn't be read. <button type="button" className={v.small} onClick={() => void query.refetch()}>Try again</button></p>;
  else if (!query.data) body = <p className={v.empty} role="status">Loading…</p>;
  else if (query.data.records.length === 0) body = <p className={v.empty}>{NONE_BEFORE}</p>;
  else body = (
    <ul className={s.timeline} aria-label="Changes before">
      {query.data.records.map((r) => (
        <li key={r.id} className={s.event}>
          <p className={s.eventText}>{sentenceOf(r)}</p>
          <p className={s.eventWhen}>{r.actor}, {clockTime(r.started_at)}</p>
        </li>
      ))}
    </ul>
  );
  return (
    <>
      {body}
      {query.data?.next_before != null && <p className={s.reason}>The list stops at {LIMIT} changes. <a href="#/audit">More in the audit log</a>.</p>}
      <p className={s.reason}>{ONLY_OMNIKRUX}</p>
    </>
  );
}
