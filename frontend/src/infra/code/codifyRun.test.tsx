import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";

// The Write-the-code run rows (discovery/CodeView), tested from here.
afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });

it("keeps the raw log behind a toggle and retries one state", async () => {
  const sent: unknown[] = [];
  const state = { id: "s1", name: "shop", kind: "service", regions: ["eu-west-1"], count: 2, sure: "sure", reasons: [], accepted: true, environment_id: "e-s1" };
  const latest = { id: "run1", status: "done", cancel: false, created_at: "2026-12-08T09:00:00Z", finished_at: null,
    states: [{ state_id: "s1", name: "shop", step: "failed", changes_left: null, message: "The provider could not be downloaded.", log: "Client.Timeout exceeded" }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0].replace("/api/infra/", "");
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    if (init?.method === "POST") { sent.push(JSON.parse(String(init.body))); return answer(latest, 201); }
    if (path === "split") return answer({ status: "ready", scan_read_at: null, made_at: "2026-12-08T08:05:00Z", no_clear_home: 0, left_out: 0, states: [state] });
    if (path === "codify") return answer({ run: latest });
    if (path === "questions") return answer([]);
    if (path === "overview") return answer({ accounts: [], has_logins: true, totals: { resources: 2, services: 0, environments: 0, by_provider: { aws: 2 } }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] });
    if (path === "environments") return answer({ environments: [], suggested: [] });
    return answer({ detail: { code: "not_found", message: "No such thing." } }, 404);
  }));
  location.hash = "#/infra/code";
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>);
  const region = await screen.findByRole("region", { name: "Run" });
  expect(within(region).getByText("Show the log").closest("details")!.open).toBe(false);
  expect(screen.getByRole("checkbox", { name: "shop, 2 resources" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry shop" }));
  await waitFor(() => expect(sent).toEqual([{ state_ids: ["s1"] }]));
});
