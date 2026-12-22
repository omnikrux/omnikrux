import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SignedIn, SignedInGrants, type Grant } from "../../api/session";
import type { ResourceRow } from "../../api/types";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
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
