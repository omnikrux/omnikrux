import { useMutation, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useCan } from "../../api/useCan";
import { ago, refresh, type Account } from "../api";
import { OWN_LABEL, type Look, type OwnStatus } from "./api";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

export const num = (n: number) => n.toLocaleString();
export const plural = (n: number, one: string, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;
export const regionLabel = (r: string | null) => r ?? "global";
export const typeHash = (type: string) => `#/infra/inventory/${encodeURIComponent(type)}`;

export const Own = ({ status }: { status: OwnStatus }) => <span className={styles.own} data-own={status}>{OWN_LABEL[status] ?? status}</span>;
export const CODE_LABEL = { not_yet: "Not in code yet", in_code: "In code", exceptions: "In code with exceptions", needs_you: "Needs you" } as const;
export type CodeStatus = keyof typeof CODE_LABEL;
const CODE_TONE = { in_code: "ok", needs_you: "warn" } as Partial<Record<CodeStatus, string>>;
export const Coded = ({ status }: { status: CodeStatus }) => <span className={status === "not_yet" ? styles.own : base.badge} data-tone={CODE_TONE[status]}>{CODE_LABEL[status]}</span>;
/** One vocabulary: for what can be coded, the code status says it better than "not in code yet" twice. */
export const Ownership = ({ own, code }: { own: OwnStatus; code?: CodeStatus | null }) => (
  <>
    {!(code && own === "codable") && <Own status={own} />}
    {code && (own === "codable" || code !== "not_yet") && <> <Coded status={code} /></>}
  </>
);
export const Looks = ({ looks }: { looks: Look[] }) => <>{looks.map(l => <span key={l.code} className={base.badge} data-tone={l.tone}>{l.text}</span>)}</>;

/** Every view says how old what it shows is. */
export const ReadAt = ({ at, now, scanning }: { at: string | null; now: Date; scanning?: boolean }) => {
  const viewer = useCan("infra", "viewer");
  return (
    <span className={base.hint} role="status">
      {at ? <>Read <time dateTime={at} title={new Date(at).toLocaleString()}>{ago(at, now)}</time></> : "Not read yet"}
      {scanning && <>, {viewer ? <a href="#/infra/scan">a scan is running</a> : "a scan is running"}</>}
    </span>
  );
};

export const Skeleton = ({ what, lines = 6 }: { what: string; lines?: number }) => (
  <div className={styles.skel} role="status" aria-label={`Loading ${what}`}>{Array.from({ length: lines }, (_, i) => <i key={i} />)}</div>
);

export function useRescan() {
  const client = useQueryClient();
  return useMutation({ mutationFn: (account: string) => refresh(account), onSettled: () => client.invalidateQueries({ queryKey: ["infra"] }) });
}

export function ScanFailed({ a, now }: { a: Account; now: Date }) {
  const job = useRescan();
  const operator = useCan("infra", "operator");
  return (
    <p className={base.alert} data-tone="warn" role="alert">
      <span><b>{a.name} could not be scanned.</b> {a.error!.message} {a.updated_at ? `What you see of it was read ${ago(a.updated_at, now)}.` : "Nothing was read from it yet."}{job.isError && ` ${failure(job.error)}`}</span>
      {operator && <button type="button" className={base.btn} disabled={job.isPending} onClick={() => job.mutate(a.id)}>Try again</button>}
    </p>
  );
}

/** A failed read says why; an earlier answer, when kept, stays on screen under it. */
export const Failed = ({ error, kept, retry }: { error: unknown; kept: boolean; retry(): void }) => (
  <p className={base.alert} data-tone={kept ? "warn" : "bad"} role="alert">
    <span>{failure(error)}{kept ? " What you see is the last answer that arrived." : ""}</span>
    <button type="button" className={base.btn} onClick={retry}>Try again</button>
  </p>
);
