import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SignedIn, SignedInGrants, type Grant } from "../../api/session";
import type { ResourceRow } from "../../api/types";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
import { ActionsProvider } from "../actions/ActionsProvider";
import { toolsFor } from "../actions/tools";
import { useTools } from "./Tools";

afterEach(cleanup);

const pod: ResourceRow = { uid: "u1", cluster_id: "c1", kind: "Pod", namespace: "payments", name: "web-1", created_at: null, labels: {}, columns: {} };
const user = { id: "u1", kind: "user" as const, name: "Pat", email: null, method: "sso" as const, actor: "pat" };

function Details() {
  const tools = useTools({ row: pod, kindKey: "pods", verbs: ["get"], onEditing: () => {} });
  return <div tabIndex={0} onKeyDown={tools.onKey} data-testid="details">{tools.buttons}{tools.strip}</div>;
}

function show(grants: Grant[]) {
  const client = new QueryClient();
  client.setQueryData(CLUSTERS_QUERY_KEY, [{ id: "c1", name: "prod-eu", environment: "production" }]);
  render(<QueryClientProvider client={client}><SignedIn.Provider value={user}><SignedInGrants.Provider value={grants}><Details /></SignedInGrants.Provider></SignedIn.Provider></QueryClientProvider>);
  fireEvent.keyDown(screen.getByTestId("details"), { key: "f" });
}

it("a Viewer pressing a tool's key is told why nothing happens", () => {
  show([{ app: "kubernetes", role: "viewer", scope: null }]);
  expect(screen.getByRole("status").textContent).toBe("You have Viewer on payments in prod-eu. This needs Operator.");
});

it("an off button keeps its label and points at one visible line saying why", () => {
  show([{ app: "kubernetes", role: "viewer", scope: null }]);
  const button = screen.getByRole("button", { name: /Port-forward/ });
  expect((button as HTMLButtonElement).disabled).toBe(true);
  expect(button.textContent).toMatch(/^Port-forward/);
  const why = document.getElementById(button.getAttribute("aria-describedby")!);
  expect(why?.textContent).toBe("You have Viewer on payments in prod-eu. This needs Operator.");
});

it("a pod's tools run port-forward, edit, then the red ones; a pod with no node has no evict", () => {
  const verbs = ["get", "update", "delete"];
  expect(toolsFor("pods", verbs, { ...pod, columns: { node: "w1" } })).toEqual(["portForward", "edit", "evict", "delete"]);
  expect(toolsFor("pods", verbs, { ...pod, columns: {} })).toEqual(["portForward", "edit", "delete"]);
});

it("a CronJob offers the one of Suspend and Resume that applies, then Run now", () => {
  const verbs = ["get", "update", "delete"];
  const cron = { ...pod, kind: "CronJob" };
  expect(toolsFor("cronjobs.batch", verbs, { ...cron, columns: { status: "Scheduled" } })).toEqual(["edit", "suspend", "run_now", "delete"]);
  expect(toolsFor("cronjobs.batch", verbs, { ...cron, columns: { status: "Suspended" } })).toEqual(["edit", "resume", "run_now", "delete"]);
});

it("Argo CD apps and Flux objects offer their own tools only to someone who may patch them", () => {
  const verbs = ["get", "patch"];
  expect(toolsFor("applications.argoproj.io", verbs, pod)).toEqual(["argo_refresh", "argo_sync"]);
  expect(toolsFor("applications.argoproj.io", ["get"], pod)).toEqual([]);
  expect(toolsFor("gitrepositories.source.toolkit.fluxcd.io", verbs, pod)).toEqual(["flux_reconcile"]);
  expect(toolsFor("kustomizations.kustomize.config.k8s.io", verbs, pod)).toEqual([]);
});

it("a change a read-only cluster refused leaves its message only until you unlock", async () => {
  const cluster = { id: "c1", name: "prod-eu", environment: "production", read_only: true, unlocked_until: null as string | null };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (url === "/api/clusters" ? new Response(JSON.stringify([cluster]))
    : new Response(JSON.stringify({ detail: { code: "cluster_locked", message: "prod-eu is read only until someone unlocks it." } }), { status: 423 }))));
  function Pod() {
    const tools = useTools({ row: pod, kindKey: "pods", verbs: ["get", "delete"], onEditing: () => {} });
    return <div>{tools.buttons}{tools.strip}</div>;
  }
  const client = new QueryClient();
  client.setQueryData(CLUSTERS_QUERY_KEY, [cluster]);
  render(<QueryClientProvider client={client}><SignedIn.Provider value={user}><SignedInGrants.Provider value={[{ app: "kubernetes", role: "admin", scope: null }]}><ActionsProvider><Pod /></ActionsProvider></SignedInGrants.Provider></SignedIn.Provider></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: /Delete/ }));
  await screen.findByText(/is read only until/);
  act(() => { client.setQueryData(CLUSTERS_QUERY_KEY, [{ ...cluster, unlocked_until: "2026-12-26T10:30:00Z" }]); });
  await waitFor(() => expect(screen.queryByText(/is read only until/)).toBeNull());
  vi.unstubAllGlobals();
});

it("reads the revisions again when the deployment changes, so Roll back comes on", async () => {
  const revision = (n: number, current = false) => ({ revision: n, current, images: ["web:1"], created_at: null, replicas: 1, change_cause: null, name: `web-${n}` });
  let list = [revision(1, true)];
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(list))));
  const deployment = (version: string, name: string): ResourceRow => ({ ...pod, kind: "Deployment", name, columns: { resource_version: version } });
  function Deployment({ row }: { row: ResourceRow }) {
    const tools = useTools({ row, kindKey: "deployments.apps", verbs: ["get", "update", "patch"], onEditing: () => {} });
    return <div>{tools.buttons}</div>;
  }
  const client = new QueryClient();
  client.setQueryData(CLUSTERS_QUERY_KEY, [{ id: "c1", name: "prod-eu", environment: "production" }]);
  const tree = (version: string, name = "web") => <QueryClientProvider client={client}><SignedIn.Provider value={user}><SignedInGrants.Provider value={[{ app: "kubernetes", role: "admin", scope: null }]}><ActionsProvider><Deployment row={deployment(version, name)} /></ActionsProvider></SignedInGrants.Provider></SignedIn.Provider></QueryClientProvider>;
  const view = render(tree("1"));
  const button = () => screen.getByRole("button", { name: /Roll back/ }) as HTMLButtonElement;
  await waitFor(() => expect(button().disabled).toBe(true));
  // Another deployment is never judged by this one's revisions while its own are being read.
  const answering = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(() => new Promise<Response>(() => {}));
  view.rerender(tree("1", "api"));
  expect(button().disabled).toBe(false);
  vi.mocked(fetch).mockImplementation(answering);
  view.rerender(tree("1"));
  list = [revision(2, true), revision(1)];
  view.rerender(tree("2"));
  await waitFor(() => expect(button().disabled).toBe(false));
  vi.unstubAllGlobals();
});
