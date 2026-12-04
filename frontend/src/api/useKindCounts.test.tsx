import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useKindCounts } from "./useKindCounts";

afterEach(() => vi.unstubAllGlobals());

function Counts({ ids }: { ids: string[] }) {
  const c = useKindCounts(ids, ["pods", "jobs"]);
  return <p>pods {String(c.pods)} jobs {String(c.jobs)}</p>;
}

it("sums the clusters, and shows no number for a kind a cluster could not count", async () => {
  const answers: Record<string, Record<string, number | null>> = { a: { pods: 3, jobs: 0 }, b: { pods: 4, jobs: null } };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(answers[/clusters\/(\w+)\//.exec(url)![1]]), { headers: { "content-type": "application/json" } })));
  render(<QueryClientProvider client={new QueryClient()}><Counts ids={["a", "b"]} /></QueryClientProvider>);
  await waitFor(() => expect(screen.getByText("pods 7 jobs null")).toBeTruthy());
});
