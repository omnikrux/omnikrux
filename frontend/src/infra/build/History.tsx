import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { failure } from "../../api/http";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";
import { countsText, getHistoryItem, useHistory, type HistoryRow } from "./api";
import { Fields } from "./Fields";
import { madeBy } from "../../features/people/OwnerPicker";

const KIND: Record<HistoryRow["kind"], string> = { plan: "Plan", apply: "Apply", drift: "Drift check", decision: "Drift decision", move: "State move" };
const when = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
export const historyItemId = (id: string) => `history-${id}`;

/** What the line says happened, and its tone. */
export function outcome(r: HistoryRow): [string, "ok" | "warn" | "bad" | "info"] {
  if (r.result === "failed") return [r.kind === "drift" ? "Could not check" : "Failed", "bad"];
  if (r.result === "cancelled") return ["Cancelled", "info"];
  if (r.kind === "decision") return [r.message ?? "Decided", "info"]; // what was decided, never a check result
  if (r.kind === "drift") return r.added + r.changed + r.removed ? [`Drifted: ${countsText(r).toLowerCase()}`, "warn"] : ["No drift", "ok"];
  if (r.kind === "move") return [r.message ?? "Moved", "ok"];
  if (r.kind === "apply") return [`Applied: ${countsText(r, true).toLowerCase()}`, "ok"];
  return [countsText(r), "info"];
}

function Opened({ row, jump, onJumped }: { row: HistoryRow; jump: boolean; onJumped(): void }) {
  const id = row.id;
  const q = useQuery({ queryKey: ["infra", "history", id], queryFn: () => getHistoryItem(id), staleTime: Infinity });
  // Opened from the banner: only once the table is there can the line be scrolled to the top.
  useEffect(() => {
    if (!jump || q.isPending) return;
    document.getElementById(historyItemId(id))?.scrollIntoView?.({ block: "start" });
    onJumped();
  }, [jump, q.isPending]); // eslint-disable-line react-hooks/exhaustive-deps
  if (q.isPending) return <p className={shared.hint} role="status">Loading the output…</p>;
  if (q.isError) return <p className={shared.alert} data-tone="bad" role="alert"><span>{failure(q.error)}</span><button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => void q.refetch()}>Try again</button></p>;
  const item = q.data;
  return (
    <>
      <p className={shared.hint}>Started {when(row.started_at)}, finished {when(row.finished_at)}.</p>
      {item.message && <p className={styles.historyMessage}>{item.message}</p>}
      {item.changes.length > 0 && (
        <table className={shared.table}>
          <thead><tr><th scope="col">Resource</th><th scope="col">Change</th><th scope="col">Fields</th></tr></thead>
          <tbody>{item.changes.map(c => <tr key={c.key}><td>{c.key}</td><td>{c.action}</td><td>{c.fields.length ? <Fields fields={c.fields} short destroyed={c.action === "delete"} /> : c.note ?? ""}</td></tr>)}</tbody>
        </table>
      )}
      {item.output.length > 0
        ? <pre className={`${styles.code} ${styles.historyOutput}`} tabIndex={0} aria-label="Output">{item.output.map((line, i) => <span key={i}>{line || " "}</span>)}</pre>
        : row.kind !== "move" && <p className={shared.hint}>No output: it ended before OpenTofu ran.</p>}
    </>
  );
}

/** Every plan, apply and drift check of the environment, newest first; one line opens at a time. */
export default function History({ envId, open, onOpen, jump, onJumped }: { envId: string; open: string | null; onOpen(id: string | null): void; jump: string | null; onJumped(): void }) {
  const q = useHistory(envId);
  const rows = q.data?.items ?? [];
  return (
    <section className={`${shared.island} ${styles.history}`} aria-label="History">
      <h2 className={styles.finalsHead}>History</h2>
      {q.isPending ? <p className={shared.hint} role="status">Loading the history…</p>
        : q.isError ? <p className={shared.alert} data-tone="bad" role="alert"><span>{failure(q.error)}</span><button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => void q.refetch()}>Try again</button></p>
        : rows.length === 0 ? <p className={shared.hint}>Nothing planned or applied yet.</p>
        : (
          <ol className={styles.historyList}>
            {rows.map(r => {
              const [text, tone] = outcome(r);
              const isOpen = open === r.id;
              return (
                <li key={r.id} id={historyItemId(r.id)}>
                  <button type="button" className={styles.historyLine} aria-expanded={isOpen} aria-controls={`${historyItemId(r.id)}-body`} onClick={() => onOpen(isOpen ? null : r.id)}>
                    <b>{KIND[r.kind]}</b>
                    <span data-tone={tone}>{text}</span>
                    <span className={styles.historyWho}>{r.actor === "local" ? "You" : madeBy(r.actor)}</span>
                    <time dateTime={r.finished_at}>{when(r.finished_at)}</time>
                  </button>
                  {isOpen && <div id={`${historyItemId(r.id)}-body`} className={styles.historyBody}><Opened row={r} jump={jump === r.id} onJumped={onJumped} /></div>}
                </li>
              );
            })}
          </ol>
        )}
    </section>
  );
}
