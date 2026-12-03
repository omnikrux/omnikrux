import { useQuery } from "@tanstack/react-query";
import { failure, getJson } from "../../api/http";
import { formatMemory } from "../metrics/format";
import s from "./CloudSettings.module.css";
import settings from "./SettingsView.module.css";

interface AuditSize { records: number; bytes: number; keep_days: number }

/** How much the audit log holds and how long it keeps finished records (0: for ever). */
export function AuditLogSection() {
  const size = useQuery({ queryKey: ["audit-size"], queryFn: () => getJson<AuditSize>("/api/audit/size") });
  // An answer of another shape (an older hub) shows nothing rather than breaking Settings.
  const data = typeof size.data?.records === "number" ? size.data : undefined;

  return <section className={settings.section} id="audit-log" aria-labelledby="audit-log-heading">
    <div className={settings.sh}><h2 id="audit-log-heading">Audit log</h2></div>
    {size.isPending && <p className={s.muted}>Loading the audit log size…</p>}
    {size.isError && <p className={s.warning} role="alert">{failure(size.error)} <button type="button" onClick={() => void size.refetch()}>Retry audit log size</button></p>}
    {data && <div className={settings.group}><div className={settings.line}>
      <span className={settings.lab}>
        {`${data.records.toLocaleString()} ${data.records === 1 ? "record" : "records"}, about ${formatMemory(data.bytes)} of text. `}
        {data.keep_days > 0
          ? `Finished records older than ${data.keep_days} days are deleted once a day (OMNIKRUX_AUDIT_KEEP_DAYS).`
          : "Kept for ever. Set OMNIKRUX_AUDIT_KEEP_DAYS to delete finished records older than that many days."}
      </span>
    </div></div>}
  </section>;
}
