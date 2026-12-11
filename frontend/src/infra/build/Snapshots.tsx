import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { failure } from "../../api/http";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";
import { keepSnapshot, type Snapshot } from "./api";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const taken = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const google = (s: Snapshot) => s.type === "cloud_sql";

function state(s: Snapshot): [string, "ok" | "warn" | "bad" | "info"] {
  if (s.status === "removed") return ["Removed", "ok"];
  if (s.status === "removing") return ["Removing", "info"];
  if (s.status === "kept") return ["Kept by you", "info"];
  if (s.status === "failed" || s.status === "left") return ["Could not remove", "bad"];
  const days = Math.round((Date.parse(s.remove_after) - Date.parse(s.taken_at)) / 86_400_000);
  return [`Kept ${days} days${google(s) ? " by Google Cloud" : ""}`, "info"];
}

function removesOn(s: Snapshot): string {
  if (s.status === "removed") return s.removed_at ? day(s.removed_at) : day(s.remove_after);
  if (s.status === "kept" || s.status === "left") return "Not by OmniKrux";
  return day(s.remove_after);
}

/** The snapshots taken before a delete in this environment; hidden while there are none. */
export default function FinalSnapshots({ envId, rows, canKeep }: { envId: string; rows: Snapshot[]; canKeep: boolean }) {
  const client = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const cells = useRef<Record<string, HTMLTableCellElement | null>>({});
  if (rows.length === 0) return null;
  const keep = (id: string) => {
    setBusy(id); setError(null);
    keepSnapshot(id).then(
      () => {
        // The button goes away with the new state, so the row keeps the focus.
        cells.current[id]?.focus();
        return Promise.all([
          client.invalidateQueries({ queryKey: ["infra", "environments"] }),
          client.invalidateQueries({ queryKey: ["infra", "environment", envId] }),
        ]);
      },
      err => setError(failure(err)),
    ).finally(() => setBusy(null));
  };
  return (
    <section className={`${shared.island} ${styles.finals}`} aria-label="Final snapshots">
      <h2 className={styles.finalsHead}>Final snapshots</h2>
      {error && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
      <table className={shared.table}>
        <thead><tr><th>Name</th><th>What it was</th><th>Taken</th><th>Removes on</th><th>State</th><th><span className={shared.sr}>Actions</span></th></tr></thead>
        <tbody>
          {rows.map(s => {
            const [label, tone] = state(s);
            const keepable = !google(s) && (s.status === "waiting" || s.status === "failed" || s.status === "left");
            return (
              <tr key={s.id}>
                <td tabIndex={-1} ref={el => { cells.current[s.id] = el; }}>{s.name ?? "Not found in the cloud yet"}</td>
                <td>{s.kind === "database" ? "Database" : "Disk"} {s.source}</td>
                <td>{taken(s.taken_at)}</td>
                <td>{removesOn(s)}</td>
                <td><span className={shared.badge} data-tone={tone}>{label}</span>{s.reason && <small className={styles.finalsNote}>{s.reason}</small>}</td>
                <td>{canKeep && keepable && <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={busy !== null} onBlur={() => setAsking(null)}
                  onClick={() => { if (asking === s.id) { setAsking(null); keep(s.id); } else setAsking(s.id); }}>
                  {asking === s.id ? "Press again to keep. It costs money until you remove it in your cloud console." : "Keep"}
                </button>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
