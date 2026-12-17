import { useId, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, postJson } from "../../api/http";
import type { Plan } from "../../api/types";
import { DrainProgress } from "../actions/DrainProgress";
import s from "./ApprovalRequests.module.css";

export interface ChangeRequest {
  id: string; action: string; title: string; summary: string[]; target: Plan["target"]; kind: string; cluster: Plan["cluster"];
  diff: Plan["diff"]; requester: string; requester_reason: string | null; requested_at: string; expires_at: string;
  status: "waiting" | "deciding" | "approved" | "rejected" | "withdrawn" | "expired" | "failed";
  decided_by: string | null; reason: string | null; message: string | null; mine: boolean; can_decide: boolean;
  break_glass: boolean; job_id: string | null; // job_id: the approved change's progress, for its requester and approver
}

const KEY = ["actions", "requests"] as const;
const url = (id: string, verb: string) => `/api/actions/requests/${encodeURIComponent(id)}/${verb}`;

function outcome(r: ChangeRequest): string | null {
  const why = `${r.break_glass ? " signed in as the local administrator" : ""}${r.reason ? `: ${r.reason}` : ""}`;
  switch (r.status) {
    case "approved": return `Approved by ${r.decided_by ?? "someone"}${why}`;
    case "rejected": return `Rejected by ${r.decided_by ?? "someone"}${why}`;
    case "withdrawn": return "Withdrawn";
    case "expired": return "Expired";
    case "failed": return `Failed${r.message ? `: ${r.message}` : ""}`;
    default: return null;
  }
}

function asked(iso: string, now: Date): string {
  const minutes = Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 60_000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  return minutes < 1440 ? `${Math.floor(minutes / 60)} h ago` : `${Math.floor(minutes / 1440)} days ago`;
}

function Row({ r, now }: { r: ChangeRequest; now: Date }) {
  const client = useQueryClient();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [following, setFollowing] = useState(true);
  const field = useId();
  const act = useMutation({
    mutationFn: (call: () => Promise<unknown>) => call(),
    onSettled: () => client.invalidateQueries({ queryKey: KEY }),
  });
  const run = (verb: string, body: unknown) => act.mutate(() => postJson(url(r.id, verb), body));
  const done = outcome(r);
  const waiting = r.status === "waiting";
  return <li className={s.request}>
    <div><b>{r.title}</b> <span className={s.requestMeta}>{r.cluster.name} / {r.target.namespace ?? "no namespace"}</span></div>
    <div className={s.requestMeta}>{r.requester} asked {asked(r.requested_at, now)}</div>
    {r.requester_reason && <p>Their reason: {r.requester_reason}</p>}
    {r.summary.length > 0 && <ul>{r.summary.map(line => <li key={line}>{line}</li>)}</ul>}
    {r.diff && <details><summary>Show change</summary><div className={s.diff}><pre aria-label="Before">{r.diff.before}</pre><pre aria-label="After">{r.diff.after}</pre></div></details>}
    {done && <p className={s.requestMeta} role="status">{done}</p>}
    {r.job_id && following && <DrainProgress jobId={r.job_id} readOnly onClose={() => setFollowing(false)} />}
    {act.isError && <p role="alert" className={s.notice}>{failure(act.error)}</p>}
    {waiting && <div className={s.requestButtons}>
      {r.can_decide && <button type="button" disabled={act.isPending} onClick={() => run("approve", {})}>Approve</button>}
      {r.can_decide && !rejecting && <button type="button" onClick={() => setRejecting(true)}>Reject</button>}
      {r.mine && <button type="button" disabled={act.isPending} onClick={() => run("withdraw", {})}>Withdraw</button>}
    </div>}
    {waiting && r.can_decide && rejecting && <div className={s.requestButtons}>
      <label htmlFor={field}>Reason for rejecting</label>
      <input id={field} value={reason} maxLength={500} autoComplete="off" onChange={e => setReason(e.target.value)} />
      <button type="button" disabled={act.isPending || reason.trim() === ""} onClick={() => run("reject", { reason: reason.trim() })}>Reject</button>
    </div>}
  </li>;
}

/** Changes waiting for a second person, above the clusters; nothing shows when there are none. */
export function ApprovalRequests({ now }: { now: Date }) {
  const requests = useQuery({ queryKey: KEY, queryFn: ({ signal }) => getJson<ChangeRequest[]>("/api/actions/requests", signal), refetchInterval: 30_000 });
  const id = useId();
  if (!Array.isArray(requests.data) || requests.data.length === 0) return null;
  return <section aria-labelledby={id}>
    <h2 id={id}>Waiting for approval</h2>
    <ul className={s.requests}>{requests.data.map(r => <Row key={r.id} r={r} now={now} />)}</ul>
  </section>;
}
