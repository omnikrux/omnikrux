import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Cluster, Plan } from "../../api/types";
import { SignedIn, SignedInGrants, type Grant } from "../../api/session";
import { CLUSTERS_QUERY_KEY, useClusters } from "../../api/useClusters";
import { FILE_CLUSTER_METADATA } from "../../test/clusters";
import { ActionDialog } from "./ActionDialog";
import { ClusterLock } from "./ClusterLock";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const LOCKED = "prod is read only until someone unlocks it. Unlock it for yourself, then try again.";

/** A hub with one read-only cluster: `unlocked` is what it holds for this person. */
function hub(unlocked = false) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  const cluster = (): Cluster => ({
    ...FILE_CLUSTER_METADATA, id: "c1", name: "prod", provider: "aks", region: null, environment: "production", state: "ready", message: null,
    read_only: true, unlocked_until: unlocked ? "2026-12-26T10:30:00Z" : null,
  } as unknown as Cluster);
  const json = (body: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(body), { status });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(init.body as string) : undefined });
    if (url === "/api/clusters") return json([cluster()]);
    if (url === "/api/clusters/c1/unlock") {
      unlocked = method === "POST";
      return unlocked ? json({ unlocked_until: "2026-12-26T10:30:00Z" }) : json(null, 204);
    }
    if (url === "/api/actions/p1/apply")
      return unlocked ? json({ outcome: "succeeded", message: "Restarting.", job_id: null, audit_id: 1 }) : json({ detail: { code: "cluster_locked", message: LOCKED } }, 423);
    return json({ detail: `no route for ${url}` }, 500);
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(CLUSTERS_QUERY_KEY, [cluster()]);
  return { calls, client };
}

const as = (role: Grant["role"], client: QueryClient, ui: React.ReactNode) => render(
  <QueryClientProvider client={client}>
    <SignedIn.Provider value={{ id: "u1", name: "Ana" } as never}>
      <SignedInGrants.Provider value={[{ app: "kubernetes", role, scope: {} }]}>{ui}</SignedInGrants.Provider>
    </SignedIn.Provider>
  </QueryClientProvider>,
);

function Shown() {
  return <>{useClusters(false).data?.map((c) => <ClusterLock key={c.id} cluster={c} />)}</>;
}

it("a person unlocks with a reason, then locks again", async () => {
  const { calls, client } = hub();
  as("operator", client, <Shown />);
  expect(screen.getByText("Read only")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Unlock: prod" }));
  const dialog = await screen.findByRole("dialog", { name: "Unlock prod" });
  const reason = within(dialog).getByLabelText("Reason");
  expect(document.activeElement).toBe(reason);
  const go = within(dialog).getByRole("button", { name: "Unlock" }) as HTMLButtonElement;
  expect(go.disabled).toBe(true);
  fireEvent.change(reason, { target: { value: "Roll back web" } });
  fireEvent.click(go);
  const again = await screen.findByRole("button", { name: "Lock again: prod" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls).toContainEqual({ method: "POST", url: "/api/clusters/c1/unlock", body: { reason: "Roll back web" } });
  expect(document.activeElement).toBe(again);
  fireEvent.click(again);
  await screen.findByRole("button", { name: "Unlock: prod" });
  expect(calls.some((c) => c.method === "DELETE")).toBe(true);
});

it("a viewer sees that it is read only and gets no way to unlock it", () => {
  const { client } = hub();
  as("viewer", client, <Shown />);
  expect(screen.getByText("Read only")).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
});

it("a refused change is unlocked from its own review, then applied", async () => {
  const { client } = hub();
  const onDone = vi.fn();
  const plan = {
    plan_id: "p1", action: "restart", kind: "Deployment", title: "Restart web", apply_label: "Restart",
    cluster: { id: "c1", name: "prod", provider: "aks", environment: "production" },
    target: { kind_key: "deployments.apps", namespace: "shop", name: "web" },
    summary: [], warnings: [], blocked: [], confirm_text: null, diff: null,
  } as unknown as Plan;
  as("operator", client, <ActionDialog plan={plan} onDone={onDone} onReview={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Restart" }));
  await screen.findByText(LOCKED);
  fireEvent.click(screen.getByRole("button", { name: "Unlock" }));
  const unlock = await screen.findByRole("dialog", { name: "Unlock prod" });
  fireEvent.change(within(unlock).getByLabelText("Reason"), { target: { value: "Restart web" } });
  fireEvent.click(within(unlock).getByRole("button", { name: "Unlock" }));
  await waitFor(() => expect(screen.queryByText(LOCKED)).toBeNull());
  expect(document.activeElement).toBe(screen.getByRole("dialog"));
  fireEvent.click(screen.getByRole("button", { name: "Restart" }));
  await waitFor(() => expect(onDone).toHaveBeenCalled());
});
