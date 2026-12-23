// "Created by <name>" on the page of something a person made in Monitoring. Older things have no
// note and show nothing, never a guess. Names only: no email address is ever shown here.

import { useQuery } from "@tanstack/react-query";
import { getJson } from "../api/http";
import styles from "./MadeBy.module.css";

export type MadeKind = "rule" | "dashboard" | "contact_point" | "project" | "group" | "source" | "grafana";

interface MadeOut { made_by: string | null; made_at: string | null; automatic?: boolean }

export function MadeBy({ kind, id }: { kind: MadeKind; id: string }) {
  const { data } = useQuery({
    queryKey: ["monitoring", "made", kind, id],
    queryFn: () => getJson<MadeOut>(`/api/monitoring/made/${kind}/${encodeURIComponent(id)}`),
    staleTime: 60_000,
    retry: false,
  });
  if (data?.automatic) return <span className={styles.made}>Made by OmniKrux automatically</span>;
  if (!data?.made_by) return null;
  const when = data.made_at ? new Date(data.made_at).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : null;
  return <span className={styles.made}>{`Created by ${data.made_by}${when ? `, ${when}` : ""}`}</span>;
}
