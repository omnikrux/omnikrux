import { describe, expect, it } from "vitest";
import { renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { SignedIn, SignedInGrants, type Grant } from "../../api/session";
import type { ResourceRow } from "../../api/types";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
import { useCanChangeAnywhere, useOperatorDenied } from "./access";
import { rowActions } from "./tools";

const user = { id: "u1", kind: "user" as const, name: "Pat", email: null, method: "sso" as const, actor: "pat" };

function denied(grants: Grant[], signedIn = true) {
  const client = new QueryClient();
  client.setQueryData(CLUSTERS_QUERY_KEY, [{ id: "c-prod", name: "prod-eu", environment: "production" }, { id: "c-stage", name: "staging-eu", environment: "staging" }]);
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}><SignedIn.Provider value={signedIn ? user : null}><SignedInGrants.Provider value={grants}>{children}</SignedInGrants.Provider></SignedIn.Provider></QueryClientProvider>
  );
  return renderHook(() => useOperatorDenied(), { wrapper }).result.current;
}

describe("useOperatorDenied", () => {
  it("lets anyone try outside the sign-in gate: the backend still decides", () => {
    expect(denied([], false)("c-prod", "demo")).toBeNull();
  });

  it("says where Operator is missing, as the backend does", () => {
    const viewer = denied([{ role: "viewer", app: "kubernetes", scope: { cluster: "c-stage" } }]);
    expect(viewer("c-stage", "demo")).toBe("You have Viewer on demo in staging-eu. This needs Operator.");
    expect(viewer("c-prod", null)).toBe("You have no role on prod-eu. This needs Operator.");
  });

  it("an Operator on a namespace acts there only, never on the whole cluster", () => {
    const op = denied([{ role: "operator", app: "kubernetes", scope: { cluster: "c-stage", namespace: "demo" } }]);
    expect(op("c-stage", "demo")).toBeNull();
    expect(op("c-stage", "web")).toBe("Your Operator role doesn't cover web in staging-eu.");
    expect(op("c-stage", null)).toBe("Your Operator role doesn't cover staging-eu.");
    expect(denied([{ role: "admin", app: "kubernetes", scope: null }])("c-prod", null)).toBeNull();
    expect(denied([{ role: "operator", app: "monitoring", scope: null }])("c-prod", "demo")).not.toBeNull();
  });
});

describe("useOperatorDenied, more roles and scopes", () => {
  it("an Operator on the staging environment acts on staging clusters only", () => {
    const op = denied([{ role: "operator", app: "kubernetes", scope: { environment: "staging" } }]);
    expect(op("c-stage", "demo")).toBeNull();
    expect(op("c-prod", "demo")).toBe("You have no role on demo in prod-eu. This needs Operator.");
  });

  it("names Auditor, and says an Admin's own role does not cover a cluster only when a grant is scoped away", () => {
    expect(denied([{ role: "auditor", app: "kubernetes", scope: null }])("c-prod", "demo")).toBe("You have Auditor on demo in prod-eu. This needs Operator.");
    expect(denied([{ role: "admin", app: "kubernetes", scope: { cluster: "c-stage", namespace: "demo" } }])("c-stage", "web")).toBe("Your Admin role doesn't cover web in staging-eu.");
  });
});

function mayChange(grants: Grant[], clusters: { id: string; environment: string }[]) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <SignedIn.Provider value={user}><SignedInGrants.Provider value={grants}>{children}</SignedInGrants.Provider></SignedIn.Provider>
  );
  return renderHook(() => useCanChangeAnywhere(clusters as never), { wrapper }).result.current;
}

describe("useCanChangeAnywhere (New stays on or goes off)", () => {
  const stage = [{ id: "c-stage", environment: "staging" }];
  it("a namespace-scoped Operator keeps New on", () => {
    expect(mayChange([{ role: "operator", app: "kubernetes", scope: { cluster: "c-stage", namespace: "demo" } }], stage)).toBe(true);
  });
  it("a Viewer, an Operator elsewhere or on another environment turn New off", () => {
    expect(mayChange([{ role: "viewer", app: "kubernetes", scope: null }], stage)).toBe(false);
    expect(mayChange([{ role: "operator", app: "kubernetes", scope: { cluster: "c-prod" } }], stage)).toBe(false);
    expect(mayChange([{ role: "operator", app: "kubernetes", scope: { environment: "production" } }], stage)).toBe(false);
    expect(mayChange([{ role: "operator", app: "monitoring", scope: null }], stage)).toBe(false);
  });
});

describe("rowActions without Operator", () => {
  it("keeps reading (details, YAML, logs, a Secret's keys) and drops shells and change tools", () => {
    const pod = { cluster_id: "c-stage", namespace: "demo", name: "web-1", uid: "u", kind: "Pod", columns: {} } as unknown as ResourceRow;
    const can = { change: true, logs: true, shell: true, workloadLogs: true, operator: false };
    expect(rowActions("pods", ["get", "update", "delete"], pod, can)).toEqual(["details", "yaml", "logs", "pinLogs", "previousLogs"]);
    expect(rowActions("pods", ["get", "update", "delete"], pod, { ...can, operator: true })).toContain("shell");
  });
});
