import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { AlertChangeOut } from "../api";
import { GROUP_RULE_WORDS, OwnerRuleLines } from "./OwnerRuleLines";
import { ToolReviewsContext, type ToolReviews } from "./useToolReviews";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const blocked = [{ id: "r1", name: "Slow checkout" }];
const own = { id: "r1", name: "Slow checkout", scope: { kind: "project", id: "p1", name: "Shop" }, removing: false, targets: [] };

function show(reviews?: Partial<ToolReviews>) {
  const queue: ToolReviews = { enqueue: vi.fn(), reviewTarget: vi.fn(() => Promise.resolve("applied" as const)), pending: 0, ...reviews };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ToolReviewsContext.Provider value={queue}>
        <OwnerRuleLines alertRules={undefined} clusterRules={blocked} owner={{ kind: "project", id: "p1" }} clusterOf={() => "kind-dev"}
          fallbackCluster="its cluster" onOpenRule={() => {}} onReviewed={() => Promise.resolve()} />
      </ToolReviewsContext.Provider>
    </QueryClientProvider>,
  );
  return queue;
}

describe("owner rule lines", () => {
  it("while the rules are being read it doesn't call the project's own rules a group's", () => {
    vi.stubGlobal("fetch", () => new Promise(() => {}));
    show();
    expect(screen.getByText("Slow checkout")).toBeTruthy();
    expect(screen.getByText("Reading the rules…")).toBeTruthy();
    expect(screen.queryByText(GROUP_RULE_WORDS)).toBeNull();
    expect(screen.queryByRole("button", { name: /Open rule/ })).toBeNull();
  });

  it("a failed read says so and can be tried again", async () => {
    const user = userEvent.setup();
    let ok = false;
    vi.stubGlobal("fetch", () => Promise.resolve(ok ? json([own]) : json({ detail: "no" }, 500)));
    show();
    expect(await screen.findByText(/The rules couldn't be read/)).toBeTruthy();
    expect(screen.queryByText(GROUP_RULE_WORDS)).toBeNull();
    ok = true;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Review Slow checkout" })).toBeTruthy();
    expect(screen.queryByText(GROUP_RULE_WORDS)).toBeNull();
  });

  it("removing a rule queues the contact points review its answer brings", async () => {
    const user = userEvent.setup();
    const contacts: AlertChangeOut = {
      target_id: "", rule_id: "r1", rule_name: "Slow checkout", project_id: "p1", project_name: "Shop", kind: "contacts", message: null, cluster_id: "c1",
    };
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      const u = String(url);
      if (init?.method === "DELETE") return Promise.resolve(json({ changes: [contacts] }));
      if (u.endsWith("/delete-review")) return Promise.resolve(json({ id: "r1", name: "Slow checkout", token: "tok", cluster_removals: [], loki_removals: [] }));
      if (u.endsWith("/rules/r1")) return Promise.resolve(json(own));
      return Promise.resolve(json([own]));
    });
    const queue = show();
    await user.click(await screen.findByRole("button", { name: "Review Slow checkout" }));
    await waitFor(() => expect(queue.enqueue).toHaveBeenCalledWith([contacts]));
  });
});
