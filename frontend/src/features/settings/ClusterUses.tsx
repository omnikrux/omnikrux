import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import { useHubApps } from "../shell/hubApps";

interface Uses {
  uses: { app: string; title: string; items: { kind: string; name: string; detail?: string }[] }[];
  /** Apps that did not answer in time. */
  unanswered: string[];
}

/** `A`, `A and B`, `A, B and C`. */
const names = (list: string[]) => (list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`);

/**
 * Shown in a cluster's removal review: what each running app keeps on the cluster, from the hub
 * (`GET /api/clusters/{id}/uses`), and which apps could not be asked. An app that is not installed is absent.
 */
export function ClusterUses({ clusterId }: { clusterId: string }) {
  const hub = useHubApps();
  const answer = useQuery({
    queryKey: ["cluster-uses", clusterId],
    gcTime: 0,
    queryFn: () => getJson<Uses>(`/api/clusters/${encodeURIComponent(clusterId)}/uses`),
    retry: false,
  });
  if (answer.isError) return <p>The apps could not be asked what they keep on this cluster.</p>;
  if (!answer.data) return null;
  const { uses, unanswered } = answer.data;
  const titleOf = (id: string) => hub.data?.apps.find(app => app.id === id)?.title ?? id;
  const used = uses.filter(use => use.items.length > 0);
  return (
    <>
      {used.map(use => (
        <div key={use.app}>
          <p>{use.title} uses this cluster:</p>
          <ul>
            {use.items.map(item => <li key={`${item.kind}/${item.name}`}>{item.kind} {item.name}{item.detail ? `: ${item.detail}` : ""}</li>)}
          </ul>
          <p>They stay in {use.title}, but their data can't be read any more. Adding the cluster again doesn't reconnect them.</p>
        </div>
      ))}
      {unanswered.length > 0 && <p>Could not check {names(unanswered.map(titleOf))}, so {unanswered.length === 1 ? "it" : "they"} may use this cluster too.</p>}
    </>
  );
}
