import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterRemoval, installStaysWords, MonitoringClusterUses } from "./ClusterUses";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

describe("the cluster removal review", () => {
  it("the removal paragraph names the projects to link again", async () => {
    const tail = "Adding the cluster again doesn't reconnect them: their sources need setting up again and linking to";
    expect(afterRemoval(["Shop"], 2)).toBe(`They stay, but their data can't be read any more. ${tail} Shop again.`);
    expect(afterRemoval(["A", "B"], 1)).toBe(`They stay, but their data can't be read any more. ${tail} A and B again.`);
    expect(afterRemoval(["A", "B", "C"], 4)).toBe(`They stay, but their data can't be read any more. ${tail} A, B and C again.`);
    // The other sentences read as before.
    expect(afterRemoval([], 1)).toBe("It stays, but its data can't be read any more. Adding the cluster again doesn't reconnect it: it needs setting up again.");
    expect(afterRemoval(["Shop"], 0)).toBe("It stays, without a cluster: adding the cluster again doesn't reconnect it.");
    expect(afterRemoval(["A", "B"], 0)).toBe("They stay, without a cluster: adding the cluster again doesn't reconnect them.");

    vi.stubGlobal("fetch", vi.fn(async (path: string) => {
      if (path === "/api/monitoring/clusters/c1/uses") {
        return json({ projects: ["kind-omnikrux-dev", "M6 walkthrough dev", "M6 walkthrough second"], sources: ["Prometheus", "Loki"] });
      }
      throw new Error(`Unexpected request to ${path}`);
    }));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MonitoringClusterUses clusterId="c1" />
      </QueryClientProvider>,
    );
    expect(await screen.findByText(
      "Monitoring uses this cluster: 3 projects (kind-omnikrux-dev, M6 walkthrough dev, M6 walkthrough second) and 2 sources (Prometheus, Loki). "
      + `They stay, but their data can't be read any more. ${tail} kind-omnikrux-dev, M6 walkthrough dev and M6 walkthrough second again.`,
    )).toBeTruthy();
    expect(screen.queryByText(/this project|these projects/)).toBeNull();
  });

  it("names the Grafana connections inside it and the tools OmniKrux installed there", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ projects: [], sources: [], grafana: ["Grafana · dev"], install_namespace: "monitoring" })));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MonitoringClusterUses clusterId="c1" />
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/^Monitoring uses this cluster: 1 Grafana connection \(Grafana · dev\)\./)).toBeTruthy();
    expect(screen.getByText(installStaysWords("monitoring"))).toBeTruthy();
  });
});
