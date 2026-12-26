import { readFileSync } from "node:fs";
import path from "node:path";
import { FILE_CLUSTER_METADATA } from "../../test/clusters";
// frontend/src/features/audit/audit.test.tsx
import { useReducer } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { AuditChain, AuditRecord, Cluster } from "../../api/types";
import { AuditView } from "./AuditView";
import { ACTION_GROUPS, ACTION_LABELS, beforeNow, changeOf, outcomeOf, recordActionLabel, sentenceOf, whatOf } from "./labels";
import { fakeColumnLayout } from "../../test/layout";
import { defaultWorkspace, workspaceReducer } from "../shell/workspace";

beforeEach(() => {
  // jsdom has no layout; give everything a size so the virtualizer renders rows.
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1200);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1200);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(
    { x: 0, y: 0, top: 0, left: 0, right: 1200, bottom: 600, width: 1200, height: 600, toJSON: () => ({}) } as DOMRect);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));

const cluster = (id: string, name: string, provider: Cluster["provider"]): Cluster => ({
  id, name, context_name: name, server: "https://x", ...FILE_CLUSTER_METADATA, original_server: null, provider, region: null,
  environment: "development", state: "ready", message: null,
});
const CLUSTERS = [cluster("c1", "prod-gke", "gke"), cluster("c2", "dev-aks", "aks")];

const record = (id: number, over: Partial<AuditRecord> = {}): AuditRecord => ({
  id, started_at: "2026-11-07T10:00:00Z", finished_at: "2026-11-07T10:00:01Z", actor: "local", action: "scale", app: "kubernetes",
  cluster_id: "c1", cluster_name: "prod-gke", provider: "gke", namespace: "payments", kind: "deployments.apps",
  name: `web-${id}`, outcome: "succeeded", message: "Scaled to 3 replicas.", diff: null, details: null, chained: true, ...over,
});

const INTACT: AuditChain = { intact: true, broken_id: null, broken_at: null, checked_at: new Date().toISOString() };

function serve(pages: (url: URL) => { records: AuditRecord[]; next_before: number | null }, chain: AuditChain = INTACT, total = 0) {
  const urls: URL[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (url === "/api/clusters") return json(CLUSTERS);
    if (url === "/api/audit/chain") return json(chain);
    if (url === "/api/audit/clusters") return json([]);
    if (url === "/api/audit/actors") return json(["ann (password)", "local"]);
    if (url === "/api/audit/size") return json({ records: total });
    if (url === "/api/hub/me") return json({ setup: false, user: { id: "u", name: "Ann" }, grants: [{ role: "auditor", app: "omnikrux" }], sso: false });
    const u = new URL(url, "http://x");
    urls.push(u);
    return json(pages(u));
  }));
  return urls;
}

function AuditFixture({ View }: { View: typeof AuditView }) {
  const [workspace, dispatch] = useReducer(workspaceReducer, undefined, defaultWorkspace);
  return <View filters={workspace.audit.filters} onFilters={(filters) => dispatch({ type: "auditFilters", filters })} />;
}

function show(View = AuditView) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><AuditFixture View={View} /></QueryClientProvider>);
}


/**
 * The audit grid as Chrome draws a column `column` px wide: its label needs 80, and each row's cell
 * what `byRow` says for the first key found in that row's text.
 */
function auditWidths(byRow: Record<string, number>, column = 80) {
  fakeColumnLayout({
    box: (el) => el.matches('[role="columnheader"], [role="gridcell"]') ? column : el.matches("[data-column-label]") ? 80 : undefined,
    content: (el) => {
      if (el.matches("[data-column-label]")) return 80;
      const text = el.closest('[role="row"]')?.textContent ?? "";
      return Object.entries(byRow).find(([key]) => text.includes(key))?.[1];
    },
  });
}

describe("audit view", () => {
  it("asks the server for one person and the reader's own days, and clears it all again", async () => {
    const urls = serve(() => ({ records: [], next_before: null }));
    show();
    await screen.findByRole("option", { name: "local" });
    fireEvent.change(screen.getByLabelText("Who"), { target: { value: "local" } });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-11-07" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-11-08" } });
    await waitFor(() => expect(urls.at(-1)?.searchParams.get("until")).toBe(new Date(2026, 10, 9).toISOString()));
    expect(urls.at(-1)?.searchParams.get("since")).toBe(new Date(2026, 10, 7).toISOString());
    expect(urls.at(-1)?.searchParams.get("who")).toBe("local");
    fireEvent.click(await screen.findByRole("button", { name: "Clear filters" }));
    await screen.findByText("Nothing has been changed from OmniKrux yet.");
    expect((screen.getByLabelText("From") as HTMLInputElement).value).toBe("");
  });

  it("shows an Email or Calendar record with its app name in Where, not a cluster", async () => {
    const event = record(1, { app: "calendar", action: "calendar_event_add", kind: "event", name: "Work", cluster_id: null as never,
      cluster_name: null as never, provider: null as never, namespace: null, message: null });
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      if (url === "/api/clusters") return json(CLUSTERS);
      if (url === "/api/audit/clusters") return json([]);
      return json({ records: [event], next_before: null });
    }));
    render(<QueryClientProvider client={new QueryClient()}><AuditFixture View={AuditView} /></QueryClientProvider>);
    const row = (await screen.findByText("Added the event Work")).closest("[role=row]") as HTMLElement;
    expect(within(row).getByText("Calendar")).toBeTruthy();
    expect(within(row).queryByLabelText("Calendar")).toBeNull();
    expect(row.textContent).not.toContain("K8S");
  });

  it("shows a Cloud record as Cloud, says what the apply planned and links to Build", async () => {
    const cloud = record(1, { app: "infra", action: "infra_apply", kind: "environment", name: "shop/dev", cluster_id: null as never,
      cluster_name: null as never, provider: null as never, namespace: null, message: null, details: { plan: "p1", changes: { create: 1, update: 2 } } });
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      if (url === "/api/clusters") return json(CLUSTERS);
      if (url === "/api/audit/clusters") return json([]);
      if (url === "/api/infra/environments") return json({ environments: [{ id: "e1", service: "shop", name: "dev" }] });
      return json({ records: [cloud], next_before: null });
    }));
    render(<QueryClientProvider client={new QueryClient()}><AuditFixture View={AuditView} /></QueryClientProvider>);
    const name = await screen.findByText("Applied the cloud change shop/dev");
    const row = name.closest("[role=row]") as HTMLElement;
    expect(within(row).getByText("Cloud")).toBeTruthy();
    expect(row.textContent).not.toContain("K8S");
    fireEvent.click(row);
    expect(await screen.findByText("The plan: 1 to add, 2 to change.")).toBeTruthy();
    expect((await screen.findByRole("link", { name: "Open shop/dev in Build" })).getAttribute("href")).toBe("#/infra/build/e1");
    const groups = Array.from(screen.getByRole("combobox", { name: "Action" }).querySelectorAll("optgroup"), g => g.label);
    expect(groups).toEqual(["Kubernetes", "Cloud accounts", "Monitoring", "Email", "Calendar", "Console", "Sign-in", "Cloud", "Compliance", "Security", "OmniKrux assistant"]);
    expect(ACTION_GROUPS.at(-3)!.actions.every(([a]) => a.startsWith("compliance_")) && ACTION_GROUPS.at(-2)!.actions.every(([a]) => a.startsWith("secops_")) && ACTION_GROUPS.at(-1)!.actions.every(([a]) => a.startsWith("assistant_") || a.startsWith("agents_") || a === "app_remove")).toBe(true);
  });

  it("reads an apply cancelled in its wait as Cancelled, not as done work", () => {
    expect(outcomeOf("ended", "Cancelled before it started.")).toEqual({ label: "Cancelled", cls: "done" });
    expect(outcomeOf("ended", null)).toEqual({ label: "Ended", cls: "ok" });
    expect(whatOf({ app: "infra", action: "infra_codify", kind: "codify", name: "Write the code", details: null }).kind).toBe("Code");
  });

  it("resizes and resets all five columns without moving row focus or toggling details", async () => {
    serve(() => ({ records: [record(2, { outcome: "failed", details: { replicas: 3 } }), record(1)], next_before: null }));
    show();
    const row = await screen.findByRole("row", { name: /web-2/ });
    fireEvent.click(row);
    const grid = screen.getByRole("grid");
    const template = () => grid.style.getPropertyValue("--audit-cols");
    const defaults = template();
    const tracks = / (?![^()]*\))/;
    const labels = ["When", "Who", "What happened", "Where", "Outcome"];
    for (const [index, label] of labels.entries()) {
      const header = within(grid).getByRole("columnheader", { name: label });
      const handle = within(header).getByRole("separator", { name: `Resize ${label}` });
      const measure = vi.spyOn(header, "getBoundingClientRect").mockReturnValue({ width: 200 } as DOMRect);
      act(() => handle.focus());
      expect(handle.getAttribute("aria-valuemin")).toBe({ Who: "48", "What happened": "120" }[label] ?? "64");
      fireEvent.keyDown(handle, { key: "ArrowRight" });
      const expectedTracks = defaults.split(tracks);
      expectedTracks[index] = "208px";
      expect(template()).toBe(expectedTracks.join(" "));
      if (label === "Outcome") {
        measure.mockReturnValue({ width: 70 } as DOMRect);
        fireEvent.keyDown(handle, { key: "ArrowLeft" });
        expect(template().split(tracks)[index]).toBe("64px");
        expect(within(row).getByTitle("Failed")).toBeTruthy();
      }
      fireEvent.keyDown(handle, { key: "ArrowDown" });
      fireEvent.keyDown(handle, { key: " " });
      fireEvent.keyDown(handle, { key: "Enter" });
      expect(template()).toBe(defaults);
      expect(document.activeElement).toBe(handle);
      expect(row.tabIndex).toBe(0);
      expect(row.getAttribute("aria-expanded")).toBe("true");
    }
    expect(screen.getByLabelText("Details").textContent).toContain('"replicas": 3');
  });

  it("the audit log removes its guide on release", async () => {
    serve(() => ({ records: [record(1)], next_before: null }));
    show();
    await screen.findByRole("row", { name: /web-1/ });
    const handle = screen.getByRole("separator", { name: "Resize What happened" });
    vi.spyOn(handle.closest("[role=columnheader]")!, "getBoundingClientRect").mockReturnValue({ width: 200 } as DOMRect);
    const press = (type: string, clientX: number) =>
      fireEvent(handle, Object.assign(new MouseEvent(type, { bubbles: true, cancelable: true, clientX }), { pointerId: 1 }));
    press("pointerdown", 100);
    expect(document.querySelectorAll("[data-resize-guide],[data-resize-tip]")).toHaveLength(2);
    press("pointerup", 140);
    expect(document.querySelectorAll("[data-resize-guide],[data-resize-tip]")).toHaveLength(0);
    expect(screen.getByRole("grid").style.getPropertyValue("--audit-cols").split(/ (?![^()]*\))/)[2]).toBe("240px");
    fireEvent.keyDown(handle, { key: "Enter" });
  });

  it("a mouse drag on the audit log returns focus to its row", async () => {
    serve(() => ({ records: [record(1)], next_before: null }));
    show();
    const row = await screen.findByRole("row", { name: /web-1/ });
    const handle = screen.getByRole("separator", { name: "Resize What happened" });
    vi.spyOn(handle.closest("[role=columnheader]")!, "getBoundingClientRect").mockReturnValue({ width: 200 } as DOMRect);
    const press = (type: string, clientX: number) =>
      fireEvent(handle, Object.assign(new MouseEvent(type, { bubbles: true, cancelable: true, clientX }), { pointerId: 1 }));
    act(() => row.focus());
    press("pointerdown", 100);
    act(() => handle.focus());
    press("pointerup", 140);
    expect(document.activeElement).toBe(row);
    fireEvent.keyDown(handle, { key: "Enter" });
  });

  it("double-click fits an audit column to its content", async () => {
    serve(() => ({ records: [record(2), record(1)], next_before: null }));
    show();
    await screen.findByRole("row", { name: /web-1/ });
    const grid = screen.getByRole("grid");
    const defaults = grid.style.getPropertyValue("--audit-cols");
    // The header measures 80; the two rows' cells 150 and 210, so the widest cell must win.
    auditWidths({ "web-2": 210, "web-1": 150 });
    const handle = within(grid).getByRole("separator", { name: "Resize What happened" });
    fireEvent.doubleClick(handle);
    expect(grid.style.getPropertyValue("--audit-cols").split(/ (?![^()]*\))/)[2]).toBe("210px");
    fireEvent.keyDown(handle, { key: "Enter" });
    expect(grid.style.getPropertyValue("--audit-cols")).toBe(defaults);
  });

  it("fit shrinks a wide audit column to its header and cells", async () => {
    serve(() => ({ records: [record(2), record(1)], next_before: null }));
    show();
    await screen.findByRole("row", { name: /web-1/ });
    const grid = screen.getByRole("grid");
    // A 400px column whose cells need 120 and 90: the header's free space is not content.
    auditWidths({ "web-2": 120, "web-1": 90 }, 400);
    const handle = within(grid).getByRole("separator", { name: "Resize What happened" });
    fireEvent.doubleClick(handle);
    expect(grid.style.getPropertyValue("--audit-cols").split(/ (?![^()]*\))/)[2]).toBe("120px");
    fireEvent.keyDown(handle, { key: "Enter" });
  });

  it("persists the Outcome width from a drag while keeping filters, details, and the page cursor", async () => {
    const key = "omnikrux.tableColumnWidths";
    localStorage.removeItem(key);
    vi.resetModules();
    const { AuditView: InitialView } = await import("./AuditView");
    const urls = serve((url) => url.searchParams.has("before")
      ? { records: [record(1)], next_before: null }
      : { records: [record(2, { diff: "+replicas: 3" })], next_before: 2 });
    const initial = show(InitialView);
    await screen.findByRole("row", { name: /web-2/ });
    fireEvent.change(screen.getByRole("combobox", { name: "Action" }), { target: { value: "scale" } });
    await waitFor(() => expect(urls.at(-1)!.searchParams.get("action")).toBe("scale"));
    const row = await screen.findByRole("row", { name: /web-2/ });
    fireEvent.click(row);
    const handle = screen.getByRole("separator", { name: "Resize Outcome" });
    vi.spyOn(handle.closest("[role=columnheader]")!, "getBoundingClientRect")
      .mockReturnValue({ width: 240 } as DOMRect);
    const pointer = (type: string, clientX: number) => {
      fireEvent(handle, Object.assign(new MouseEvent(type, { bubbles: true, cancelable: true, clientX }), { pointerId: 1 }));
    };
    const grid = screen.getByRole("grid");
    const requestCount = urls.length;
    pointer("pointerdown", 0);
    pointer("pointermove", 60);
    await waitFor(() => expect(grid.style.getPropertyValue("--audit-cols")).toMatch(/ 300px$/));
    expect(localStorage.getItem(key)).toBeNull();
    expect(screen.getByText("+replicas: 3")).toBeTruthy();
    pointer("pointerup", 80);
    expect(grid.style.getPropertyValue("--audit-cols")).toMatch(/ 320px$/);
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ version: 1, tables: { audit: { outcome: 320 } } });
    expect(urls).toHaveLength(requestCount);
    expect(screen.getByText("+replicas: 3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Load older" }));
    expect(await screen.findByRole("row", { name: /web-1/ })).toBeTruthy();
    expect(urls.at(-1)!.searchParams.get("before")).toBe("2");
    expect(urls.at(-1)!.searchParams.get("action")).toBe("scale");
    initial.unmount();

    vi.resetModules();
    const { AuditView: ReloadedView } = await import("./AuditView");
    show(ReloadedView);
    const reloaded = await screen.findByRole("grid");
    expect(reloaded.style.getPropertyValue("--audit-cols")).toMatch(/ 320px$/);
    fireEvent.keyDown(within(reloaded).getByRole("separator", { name: "Resize Outcome" }), { key: "Enter" });
    expect(reloaded.style.getPropertyValue("--audit-cols")).toMatch(/ 110px$/);
    localStorage.removeItem(key);
  });

  it("audit view lists newest first with one sentence and the cluster in Where", async () => {
    serve(() => ({ records: [record(3, { action: "restart" }), record(2, { cluster_id: "c2", cluster_name: "dev-aks", provider: "aks", action: "rollback" }), record(1)], next_before: null }));
    show();
    const rows = await screen.findAllByRole("row", { name: /web-/ });
    expect(rows.map((r) => /web-(\d)/.exec(r.textContent!)![1])).toEqual(["3", "2", "1"]);
    expect(within(rows[0]).getByText("Restarted deployment web-3")).toBeTruthy();
    expect(within(rows[1]).getByText("Rolled back deployment web-2")).toBeTruthy();
    expect(within(rows[0]).queryByText("GKE")).toBeNull();
    expect(within(rows[1]).queryByText("AKS")).toBeNull();
    expect(within(rows[0]).getByText("prod-gke / payments")).toBeTruthy();
    expect(within(rows[1]).getByText("dev-aks / payments")).toBeTruthy();
    expect(within(rows[0]).getByText("Done")).toBeTruthy();
  });

  it("outcomes: ended reads as ok, failed in words with its message, started as a ring, succeeded as Done", async () => {
    serve(() => ({
      records: [
        record(4, { outcome: "ended", action: "shell", message: null }),
        record(3, { outcome: "failed", message: "Nothing was changed." }),
        record(2, { outcome: "started", finished_at: null, message: null }),
        record(1, { outcome: "unknown", message: "The console stopped before this finished." }),
        record(0, { outcome: "succeeded" }),
      ],
      next_before: null,
    }));
    show();
    const rows = await screen.findAllByRole("row", { name: /web-/ });
    const shape = (r: HTMLElement) => r.querySelector("[data-shape]")?.getAttribute("data-shape") ?? null;
    // Failed and succeeded are plain words, not pills.
    expect(rows.map(shape)).toEqual(["dot", null, "ring", "ring", null]);
    expect(within(rows[1]).getByText("Failed")).toBeTruthy();
    expect(within(rows[1]).getByText("Nothing was changed.")).toBeTruthy();
    expect(within(rows[4]).getByText("Done")).toBeTruthy();
    expect(within(rows[0]).getByText("Ended")).toBeTruthy();
    // Only a failure shows its message in the row; the others say it in the detail.
    expect(within(rows[3]).queryByText("The console stopped before this finished.")).toBeNull();
    fireEvent.click(rows[3]);
    expect(await screen.findByText("The console stopped before this finished.")).toBeTruthy();
  });

  it("node shell rows show the node", async () => {
    serve(() => ({ records: [record(1, { action: "node_shell", kind: "pods", name: "node-shell-x", details: { node: "kind-worker" } })], next_before: null }));
    show();
    const row = await screen.findByRole("row", { name: /Started the node shell: Node kind-worker/ });
    expect(within(row).getByText("Started the node shell: Node kind-worker")).toBeTruthy();
  });

  it("audit row expands to diff", async () => {
    serve(() => ({
      records: [record(1, { diff: "--- a\n+++ b\n-replicas: 2\n+replicas: 3\n context", details: { replicas: 3 } })],
      next_before: null,
    }));
    show();
    const row = await screen.findByRole("row", { name: /web-1/ });
    fireEvent.click(row);
    const added = await screen.findByText("+replicas: 3");
    const removed = screen.getByText("-replicas: 2");
    expect(added.getAttribute("data-line")).toBe("add");
    expect(removed.getAttribute("data-line")).toBe("remove");
    expect(screen.getByText(/"replicas": 3/)).toBeTruthy();
    expect(row.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(row);
    expect(screen.queryByText("+replicas: 3")).toBeNull();
  });

  it("leaves alt, ctrl and cmd arrows on a row to the page (alt+down goes into the logs)", async () => {
    serve(() => ({ records: [record(2), record(1)], next_before: null }));
    show();
    const [first, second] = await screen.findAllByRole("row", { name: /web-/ });
    act(() => first.focus());
    for (const init of [{ altKey: true }, { ctrlKey: true }, { metaKey: true }]) {
      expect(fireEvent.keyDown(first, { key: "ArrowDown", ...init })).toBe(true);
    }
    expect(document.activeElement).toBe(first);
    expect(fireEvent.keyDown(first, { key: "ArrowDown" })).toBe(false);
    await waitFor(() => expect(document.activeElement).toBe(second));
  });

  it("only the two header lines are diff headers", async () => {
    // A removed line whose own text starts with "--" is still a removed line.
    serve(() => ({
      records: [record(1, { diff: "--- before\n+++ after\n@@ -1,2 +1,2 @@\n--- yaml\n+++ added\n context" })],
      next_before: null,
    }));
    show();
    fireEvent.click(await screen.findByRole("row", { name: /web-1/ }));
    expect((await screen.findByText("--- before")).getAttribute("data-line")).toBe("meta");
    expect(screen.getByText("+++ after").getAttribute("data-line")).toBe("meta");
    expect(screen.getByText("--- yaml").getAttribute("data-line")).toBe("remove");
    expect(screen.getByText("+++ added").getAttribute("data-line")).toBe("add");
  });

  it("tells a person without Auditor who to ask, reads nothing and offers no Try again", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      asked.push(url);
      return url === "/api/hub/me"
        ? json({ setup: false, user: { id: "u", name: "Ann" }, grants: [{ role: "viewer", app: "omnikrux" }], sso: false })
        : json({ records: [], next_before: null });
    }));
    show();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "You have Viewer on OmniKrux. This needs Auditor. Ask an administrator for Auditor on OmniKrux.");
    expect(asked.some((u) => u.startsWith("/api/audit"))).toBe(false);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("load older pages with before cursor", async () => {
    const urls = serve((u) =>
      u.searchParams.get("before") === "5"
        ? { records: [record(4), record(3)], next_before: null }
        : { records: [record(6), record(5)], next_before: 5 },
    );
    show();
    await screen.findByRole("row", { name: /web-6/ });
    expect(urls[0].searchParams.get("before")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Load older" }));
    await screen.findByRole("row", { name: /web-3/ });
    expect(urls[1].searchParams.get("before")).toBe("5");
    // Nothing older: the button goes.
    expect(screen.queryByRole("button", { name: "Load older" })).toBeNull();
  });

  it("audit filters by cluster and action", async () => {
    const urls = serve(() => ({ records: [record(1)], next_before: null }));
    show();
    await screen.findByRole("row", { name: /web-1/ });
    fireEvent.change(screen.getByLabelText("Cluster"), { target: { value: "c2" } });
    await waitFor(() => expect(urls.at(-1)!.searchParams.get("cluster")).toBe("c2"));
    fireEvent.change(screen.getByRole("combobox", { name: "Action" }), { target: { value: "scale" } });
    await waitFor(() => expect(urls.at(-1)!.searchParams.get("action")).toBe("scale"));
    expect(urls.at(-1)!.searchParams.get("cluster")).toBe("c2");
  });

  it("Failed only starts at page one with the existing filters", async () => {
    const failed = (id: number) => record(id, { outcome: "failed" });
    const urls = serve(({ searchParams }) => {
      const outcome = searchParams.get("outcome");
      const before = searchParams.get("before");
      if (outcome === "failed") {
        return before === "6"
          ? { records: [failed(4)], next_before: null }
          : { records: [failed(6)], next_before: 6 };
      }
      return before === "9"
        ? { records: [record(8)], next_before: null }
        : { records: [record(9)], next_before: 9 };
    });
    show();
    await screen.findByRole("row", { name: /web-9/ });
    fireEvent.change(screen.getByLabelText("Cluster"), { target: { value: "c2" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Action" }), { target: { value: "scale" } });
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "web" } });
    await waitFor(() => expect(urls.at(-1)!.searchParams.get("q")).toBe("web"));
    fireEvent.click(await screen.findByRole("button", { name: "Load older" }));
    fireEvent.click(await screen.findByRole("row", { name: /web-8/ }));
    expect(screen.getByRole("row", { name: "Change details" })).toBeTruthy();

    const failedOnly = screen.getByRole("button", { name: "Failed only", pressed: false });
    const all = screen.getByRole("button", { name: "All activity", pressed: true });
    const activate = (button: HTMLElement) => {
      act(() => button.focus());
      fireEvent.click(button);
    };
    const params = () => Object.fromEntries(urls.at(-1)!.searchParams);
    const filters = { cluster: "c2", action: "scale", q: "web", limit: "100" };

    activate(failedOnly);
    await screen.findByRole("row", { name: /web-6/ });
    expect(params()).toEqual({ ...filters, outcome: "failed" });
    expect(document.activeElement).toBe(failedOnly);
    expect(screen.queryByRole("row", { name: /web-[89]/ })).toBeNull();
    expect(screen.queryByRole("row", { name: "Change details" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Load older" }));
    await screen.findByRole("row", { name: /web-4/ });
    expect(params()).toEqual({ ...filters, outcome: "failed", before: "6" });

    activate(all);
    await screen.findByRole("row", { name: /web-9/ });
    expect(params()).toEqual(filters);
    expect(document.activeElement).toBe(all);
    expect(screen.queryByRole("row", { name: /web-[468]/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Load older" }));
    await screen.findByRole("row", { name: /web-8/ });
    expect(params()).toEqual({ ...filters, before: "9" });

    activate(failedOnly);
    await screen.findByRole("row", { name: /web-6/ });
    expect(params()).toEqual({ ...filters, outcome: "failed" });
    expect(screen.queryByRole("row", { name: /web-4/ })).toBeNull();
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "pending search" } });
    activate(all);
    await screen.findByRole("row", { name: /web-9/ });
    expect(params()).toEqual({ ...filters, q: "pending search" });
    expect(document.activeElement).toBe(all);
  });

  it("empty Failed only has the filtered empty message", async () => {
    serve(({ searchParams }) => ({
      records: searchParams.has("outcome") ? [] : [record(1)],
      next_before: null,
    }));
    show();
    await screen.findByRole("row", { name: /web-1/ });
    fireEvent.click(screen.getByRole("button", { name: "Failed only" }));
    expect(await screen.findByText("No records match these filters.")).toBeTruthy();
  });

  it("keeps a late older page in its own outcome and resets only the destination", async () => {
    let finishOlder!: (response: Response) => void;
    let olderSignal: AbortSignal | undefined;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (url === "/api/clusters") return json(CLUSTERS);
      if (url === "/api/audit/clusters") return json([]);
      const params = new URL(url, "http://x").searchParams;
      if (params.get("before") === "9") {
        olderSignal = init?.signal ?? undefined;
        return new Promise<Response>((resolve) => { finishOlder = resolve; });
      }
      return json(params.has("outcome")
        ? { records: [record(6, { outcome: "failed" })], next_before: null }
        : { records: [record(9)], next_before: 9 });
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const other = ["audit", "other-cluster", "", "", ""] as const;
    const otherPages = { pages: [{ records: [record(50)], next_before: 50 }, { records: [record(49)], next_before: null }], pageParams: [undefined, 50] };
    render(<QueryClientProvider client={client}><AuditFixture View={AuditView} /></QueryClientProvider>);
    await screen.findByRole("row", { name: /web-9/ });
    client.setQueryData(other, otherPages);
    fireEvent.click(screen.getByRole("button", { name: "Load older" }));
    await waitFor(() => expect(finishOlder).toBeTypeOf("function"));
    const failedOnly = screen.getByRole("button", { name: "Failed only" });
    act(() => failedOnly.focus());
    fireEvent.click(failedOnly);
    await screen.findByRole("row", { name: /web-6/ });
    expect(olderSignal?.aborted).toBe(true);
    await act(async () => { finishOlder(await json({ records: [record(8)], next_before: null })); });
    expect(screen.queryByRole("row", { name: /web-[89]/ })).toBeNull();
    expect(document.activeElement).toBe(failedOnly);
    fireEvent.click(screen.getByRole("button", { name: "All activity" }));
    await screen.findByRole("row", { name: /web-9/ });
    expect(screen.queryByRole("row", { name: /web-8/ })).toBeNull();
    expect(client.getQueryData(other)).toEqual(otherPages);
  });

  it("filters by text", async () => {
    const urls = serve(() => ({ records: [record(1)], next_before: null }));
    show();
    await screen.findByRole("row", { name: /web-1/ });
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "web" } });
    await waitFor(() => expect(urls.at(-1)!.searchParams.get("q")).toBe("web"));
  });

  it("empty state", async () => {
    serve(() => ({ records: [], next_before: null }));
    show();
    expect(await screen.findByText("Nothing has been changed from OmniKrux yet.")).toBeTruthy();
  });

  it("a failed read says why and offers a retry", async () => {
    vi.stubGlobal("fetch", vi.fn((url: string) =>
      url === "/api/clusters" ? json(CLUSTERS) : json({ detail: "The audit log can't be read right now. Try again." }, 503)));
    show();
    expect((await screen.findByRole("alert")).textContent).toContain("The audit log can't be read right now. Try again.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

it("audit shows cluster and account verbs", async () => {
  serve(() => ({ records: [
    record(4, { action: "cloud_account_remove", cluster_id: "", cluster_name: "Engineering", provider: "eks", namespace: null, kind: "cloud-account", name: "Engineering", message: null }),
    record(3, { action: "cloud_account_add", cluster_id: "", cluster_name: "Engineering", provider: "eks", namespace: null, kind: "cloud-account", name: "Engineering", message: null }),
    record(2, { action: "cluster_remove", provider: "eks", namespace: null, kind: "clusters", name: "prod-gke", message: null }),
    record(1, { action: "cluster_add", cluster_id: "", namespace: null, kind: "clusters", name: "prod-gke", message: null }),
  ], next_before: null }));
  show();

  for (const sentence of ["Added the cluster prod-gke", "Removed the cluster prod-gke", "Connected the cloud account Engineering", "Removed the cloud account Engineering"]) {
    expect(await screen.findByRole("row", { name: new RegExp(sentence) })).toBeTruthy();
  }
  const connected = await screen.findByRole("row", { name: /Connected the cloud account Engineering/ });
  // Where is plain words: the account's name, with no provider badge.
  expect(within(connected).getByText("Engineering")).toBeTruthy();
  expect(within(connected).queryByText("AWS")).toBeNull();
  expect(within(connected).queryByText("EKS")).toBeNull();
  expect(within(screen.getByRole("row", { name: /Removed the cluster/ })).queryByText("EKS")).toBeNull();
});

describe("monitoring entries", () => {
  const monitoring = (over: Partial<AuditRecord> = {}) => record(7, {
    app: "monitoring", action: "source_add", cluster_id: "", cluster_name: "", provider: "", namespace: null,
    kind: "sources", name: "Prometheus main", message: null, ...over,
  });

  it("a monitoring entry reads as Monitoring", async () => {
    serve(() => ({ records: [monitoring()], next_before: null }));
    show();
    const row = await screen.findByRole("row", { name: /Added the source: Prometheus main/ });
    expect(within(row).getAllByText("Monitoring")).toHaveLength(1);
    expect(within(row).queryByLabelText("monitoring")).toBeNull();
    expect(within(row).queryByText("K8S")).toBeNull();
  });

  it("a Monitoring record says what changed in words", async () => {
    serve(() => ({ records: [
      monitoring({ id: 3, action: "project_change", kind: "project", name: "Shop", details: { linked: "Metrics", filter: "", change: "Linked Metrics with no filter." } }),
      monitoring({ id: 2, action: "grafana_remove", kind: "grafana", name: "Main", details: { dashboards_imported: 2, handed_to: "Backup" } }),
      monitoring({ id: 1, action: "source_add", kind: "source", name: "Metrics", details: { type: "prometheus" } }),
    ], next_before: null }));
    show();
    fireEvent.click(await screen.findByRole("row", { name: /Added the source: Metrics/ }));
    expect(await screen.findByText("Nothing stored to compare. The details below say what changed.")).toBeTruthy();
    fireEvent.click(screen.getByRole("row", { name: /Removed the Grafana connection: Main/ }));
    expect(await screen.findByText("Its imported dashboards were handed to Backup.")).toBeTruthy();
    fireEvent.click(screen.getByRole("row", { name: /Changed the project Shop/ }));
    expect(await screen.findByText("Linked Metrics with no filter.")).toBeTruthy();
  });

  it("Monitoring rows name their kind in words", () => {
    const kinds = { source: "Source", project: "Project", group: "Group", dashboard: "Dashboard", alert_rule: "Alert rule",
      contact_point: "Contact point", silence: "Silence", loki_rule: "Loki rule", grafana: "Grafana connection" };
    for (const [kind, word] of Object.entries(kinds)) {
      expect(whatOf({ app: "monitoring", action: "x", kind, name: "n", details: null })).toEqual({ kind: word, name: "n" });
    }
  });

  it("Kubernetes rows read as before", () => {
    expect(whatOf({ app: "kubernetes", action: "scale", kind: "deployments.apps", name: "web", details: null })).toEqual({ kind: "deployment", name: "web" });
    expect(whatOf({ app: "kubernetes", action: "scale", kind: "sources", name: "web", details: null })).toEqual({ kind: "source", name: "web" });
  });

  it("Kubernetes rows are unchanged", async () => {
    serve(() => ({ records: [record(1, { app: "kubernetes" })], next_before: null }));
    show();
    const row = await screen.findByRole("row", { name: /web-1/ });
    expect(within(row).queryByText("GKE")).toBeNull();
    expect(within(row).getByText("prod-gke / payments")).toBeTruthy();
    expect(within(row).queryByText("Monitoring")).toBeNull();
    expect(row.className).toMatch(/gke/);
  });

  it("audit shows dashboard actions in words", async () => {
    serve(() => ({ records: [
      monitoring({ id: 4, action: "dashboard_restore", kind: "dashboard", name: "API latency" }),
      monitoring({ id: 3, action: "dashboard_remove", kind: "dashboard", name: "Errors" }),
      monitoring({ id: 2, action: "dashboard_save", kind: "dashboard", name: "API latency" }),
      monitoring({ id: 1, action: "dashboard_add", kind: "dashboard", name: "Errors" }),
    ], next_before: null }));
    show();
    for (const sentence of ["Restored the dashboard version: API latency", "Removed the dashboard Errors",
      "Saved the dashboard API latency", "Added the dashboard Errors"]) {
      const row = await screen.findByRole("row", { name: new RegExp(sentence) });
      expect(within(row).getByText(sentence)).toBeTruthy();
      expect(within(row).getByText("Monitoring")).toBeTruthy();
    }
    const select = screen.getByRole("combobox", { name: "Action" }) as HTMLSelectElement;
    const labels = Array.from(select.options).map((o) => o.textContent);
    for (const l of ["Added a dashboard", "Saved a dashboard", "Removed a dashboard", "Restored a dashboard version"]) expect(labels).toContain(l);
  });

  it("audit shows alert actions in words", async () => {
    const pairs: [string, string, string][] = [
      ["alert_rule_add", "alert_rule", "Added an alert rule"], ["alert_rule_change", "alert_rule", "Changed an alert rule"],
      ["alert_rule_remove", "alert_rule", "Removed an alert rule"], ["contact_point_add", "contact_point", "Added a contact point"],
      ["contact_point_change", "contact_point", "Changed a contact point"], ["contact_point_remove", "contact_point", "Removed a contact point"],
      ["contact_point_test", "contact_point", "Sent a test message"], ["silence_add", "silence", "Added a silence"],
      ["silence_remove", "silence", "Expired a silence"], ["loki_rule_write", "loki_rule", "Wrote a Loki rule"],
      ["loki_rule_remove", "loki_rule", "Removed a Loki rule"],
    ];
    serve(() => ({ records: pairs.map(([action, kind], i) => monitoring({ id: i + 1, action, kind, name: `Thing ${i + 1}` })), next_before: null }));
    show();
    for (const [i, [, , label]] of pairs.entries()) {
      expect(await screen.findByRole("row", { name: new RegExp(`${label.replace(/ an? /, " the ")} Thing ${i + 1}`) })).toBeTruthy();
    }
    const select = screen.getByRole("combobox", { name: "Action" }) as HTMLSelectElement;
    const labels = Array.from(select.options).map((o) => o.textContent);
    for (const [, , label] of pairs) expect(labels).toContain(label);
  });

  it("a Monitoring kind named like an inherited property reads as its own word", async () => {
    serve(() => ({ records: [monitoring({ id: 3, action: "silence_add", kind: "constructor", name: "odd" })], next_before: null }));
    show();
    const row = await screen.findByRole("row", { name: /odd/ });
    expect(within(row).getByText("Added the silence odd")).toBeTruthy();
    expect(whatOf({ app: "monitoring", action: "silence_add", kind: "constructor", name: "odd", details: null })).toEqual({ kind: "constructor", name: "odd" });
  });

  it("removing an expired silence has its own words", async () => {
    serve(() => ({ records: [
      monitoring({ id: 2, action: "silence_remove", kind: "silence", name: 'alertname="a"', details: { removed_expired: true, matchers: 'alertname="a"' } }),
      monitoring({ id: 1, action: "silence_remove", kind: "silence", name: 'alertname="b"', details: { matchers: 'alertname="b"' } }),
    ], next_before: null }));
    show();
    const removed = await screen.findByRole("row", { name: /Removed the expired silence alertname="a"/ });
    expect(within(removed).getByText('Removed the expired silence alertname="a"')).toBeTruthy();
    const expired = screen.getByRole("row", { name: /Expired the silence alertname="b"/ });
    expect(within(expired).getByText('Expired the silence alertname="b"')).toBeTruthy();
  });

  it("install and uninstall read in words", async () => {
    serve(() => ({ records: [
      record(2, { action: "uninstall", namespace: null, kind: "namespaces", name: "monitoring", cluster_name: "kind-dev", provider: "kind", message: null }),
      record(1, { action: "install", namespace: null, kind: "namespaces", name: "monitoring", cluster_name: "kind-dev", provider: "kind", message: null }),
    ], next_before: null }));
    show();
    expect(await screen.findByRole("row", { name: /Uninstalled namespace monitoring/ })).toBeTruthy();
    const installed = screen.getAllByRole("row").filter((r) => /Installed/.test(r.textContent ?? "") && !/Uninstalled/.test(r.textContent ?? ""));
    expect(installed).toHaveLength(1);
    expect(within(installed[0]).getByText("Installed namespace monitoring")).toBeTruthy();
    expect(within(installed[0]).getByText("kind-dev")).toBeTruthy();
    const select = screen.getByRole("combobox", { name: "Action" }) as HTMLSelectElement;
    const labels = Array.from(select.options).map((o) => o.textContent);
    expect(labels.slice(labels.indexOf("Created"), labels.indexOf("Created") + 4)).toEqual(["Created", "Installed", "Uninstalled", "Deleted"]);
  });

  it("import and export entries read in words", async () => {
    // [action, kind, name, the action's label, the sentence the row reads]
    const rows: [string, string, string, string, string][] = [
      ["dashboard_import", "dashboard", "Node overview", "Imported a dashboard", "Imported the dashboard Node overview"],
      ["dashboard_update", "dashboard", "API latency", "Updated a dashboard from its source", "Updated the dashboard from its source: API latency"],
      ["monitoring_export", "project", "shop", "Exported from Monitoring", "Exported from Monitoring: shop"],
      ["grafana_add", "grafana", "Team Grafana", "Connected a Grafana", "Connected the Grafana Team Grafana"],
      ["grafana_change", "grafana", "Ops Grafana", "Changed a Grafana connection", "Changed the Grafana connection: Ops Grafana"],
      ["grafana_remove", "grafana", "Old Grafana", "Removed a Grafana connection", "Removed the Grafana connection: Old Grafana"],
    ];
    serve(() => ({ records: rows.map(([action, kind, name], i) => monitoring({ id: i + 1, action, kind, name })), next_before: null }));
    show();
    for (const [, , , , sentence] of rows) {
      const row = await screen.findByRole("row", { name: new RegExp(sentence) });
      expect(within(row).getByText(sentence)).toBeTruthy();
    }
    const exported = screen.getAllByRole("row").filter((r) => /Exported from Monitoring/.test(r.textContent ?? ""));
    expect(exported).toHaveLength(1);
    const select = screen.getByRole("combobox", { name: "Action" }) as HTMLSelectElement;
    const labels = Array.from(select.options).map((o) => o.textContent);
    for (const [, , , label] of rows) expect(labels).toContain(label);
  });

  it("the action filter offers the monitoring actions", async () => {
    serve(() => ({ records: [record(1)], next_before: null }));
    show();
    const select = (await screen.findByLabelText("Action")) as HTMLSelectElement;
    const labels = Array.from(select.options).map((o) => o.textContent);
    for (const l of ["Added a source", "Changed a source", "Removed a source", "Added a project", "Changed a project",
      "Removed a project", "Added a group", "Changed a group", "Removed a group"]) expect(labels).toContain(l);
  });
});

describe("cloud account edit label", () => {
  it("names the fields that changed, never values", () => {
    const label = recordActionLabel({ app: "kubernetes", action: "cloud_account_edit", details: { name: "New", regions: ["eu-west-1"] } });
    expect(label).toBe("Edited a cloud account (name, regions)");
    expect(recordActionLabel({ app: "kubernetes", action: "cloud_account_edit", details: { regions: ["x"] } })).toBe("Edited a cloud account (regions)");
  });
});

describe("audit as proof", () => {
  it("says the chain is intact and when it was checked", async () => {
    serve(() => ({ records: [record(1)], next_before: null }));
    show();
    expect(await screen.findByText("Chain intact")).toBeTruthy();
    expect(screen.getByText(/^checked .* ago$/)).toBeTruthy();
  });

  it("says where the chain breaks", async () => {
    serve(() => ({ records: [record(1)], next_before: null }), { ...INTACT, intact: false, broken_id: 18204, broken_at: "2026-12-03T10:00:00Z" });
    show();
    expect(await screen.findByText(/^Chain broken at record 18,204, /)).toBeTruthy();
  });

  it("exports a date range as CSV or JSON from the hub", async () => {
    serve(() => ({ records: [record(1)], next_before: null }));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Export" }));
    const panel = within(screen.getByRole("group", { name: "Export the audit log" }));
    fireEvent.change(panel.getByLabelText("From"), { target: { value: "2026-11-01" } });
    fireEvent.change(panel.getByLabelText("To"), { target: { value: "2026-11-30" } });
    expect(panel.getByRole("link", { name: "Download CSV" }).getAttribute("href")).toBe("/api/audit/export?start=2026-11-01&end=2026-11-30&format=csv");
    fireEvent.change(panel.getByLabelText("Format"), { target: { value: "json" } });
    expect(panel.getByRole("link", { name: "Download JSON" }).getAttribute("href")).toContain("format=json");
    fireEvent.change(panel.getByLabelText("From"), { target: { value: "2026-12-01" } });
    expect(panel.queryByRole("link")).toBeNull();
    expect((panel.getByRole("button", { name: "Download JSON" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("marks records written before the chain, and names OmniKrux for its own records", async () => {
    serve(() => ({
      records: [
        record(2, { app: "hub", action: "audit_chain_start", cluster_id: "", cluster_name: "", provider: "", namespace: null, kind: "Audit trail", name: null, message: "Tamper evidence started." }),
        record(1, { chained: false }),
      ],
      next_before: null,
    }));
    show();
    const row = await screen.findByRole("row", { name: /Started the audit chain/ });
    expect(within(row).getByText("OmniKrux")).toBeTruthy();
    expect(within(row).queryByLabelText("OmniKrux")).toBeNull();
    fireEvent.click(screen.getByText("Scaled deployment web-1"));
    expect(await screen.findByText(/Record 1, before the chain/)).toBeTruthy();
  });
});

describe("audit sentences and layout", () => {
  it("every action the backend writes has a label", () => {
    const source = readFileSync(path.resolve(__dirname, "../../../../backend/omnikrux/audit/store.py"), "utf-8");
    const block = /Action = Literal\[([\s\S]*?)\n\]/.exec(source)?.[1] ?? "";
    const actions = Array.from(block.matchAll(/"([a-z0-9_]+)"/g), (m) => m[1]);
    expect(actions.length).toBeGreaterThan(50);
    const labelled = new Set(ACTION_LABELS.map(([a]) => a));
    expect(actions.filter((a) => !labelled.has(a))).toEqual([]);
  });

  it("sentenceOf reads each case as one sentence", () => {
    const base = { app: "kubernetes" as const, kind: "x", name: "", details: null };
    expect(sentenceOf({ ...base, action: "sign_in", name: "Ann" })).toBe("Ann signed in");
    expect(sentenceOf({ ...base, action: "sign_in" })).toBe("Signed in");
    expect(sentenceOf({ ...base, action: "invite_accept", name: "Bo" })).toBe("Bo joined from an invite");
    expect(sentenceOf({ ...base, action: "invite_accept" })).toBe("Joined from an invite");
    expect(sentenceOf({ ...base, action: "audit_keep_change", details: { days: 0, was: 90 } })).toBe("Changed how long the audit log keeps records to for ever");
    expect(sentenceOf({ ...base, action: "audit_keep_change", details: { days: 30 } })).toBe("Changed how long the audit log keeps records to 30 days");
    expect(sentenceOf({ ...base, action: "secops_connection_remove", name: "GitHub main" })).toBe("Removed the code platform connection: GitHub main");
    expect(sentenceOf({ ...base, action: "scale", kind: "deployments.apps", name: "web" })).toBe("Scaled deployment web");
    expect(sentenceOf({ ...base, action: "secops_connection_remove" })).toBe("Removed a code platform connection");
  });

  it("says who became the owner of a finding, and the due date", () => {
    const b = { app: "secops" as const, kind: "finding", action: "secops_owner_set", name: "Public bucket" };
    expect(sentenceOf({ ...b, details: { owner: "Ann", due: "2027-01-05" } })).toBe("Set the owner of the finding Public bucket to Ann, due 2027-01-05");
    expect(sentenceOf({ ...b, details: { owner: null, due: null } })).toBe("Set the owner of the finding Public bucket to nobody");
    expect(sentenceOf({ ...b, details: { was: "Ann", owner: null, due: null } })).toBe("Removed Ann from the finding Public bucket");
    expect(sentenceOf({ ...b, details: { was: "Ann", owner: "Bo", due: null } })).toBe("Changed the owner of the finding Public bucket from Ann to Bo");
  });

  it("tells the odd labels as a person would, and never tells a failure as done", () => {
    const b = { app: "hub" as const, kind: "x", details: null };
    const s = (action: string, name = "N", extra = {}) => sentenceOf({ ...b, action, name, ...extra });
    expect(s("cluster_environment")).toMatch(/^Set the cluster's environment: N$/);
    expect(s("compliance_scan", "scan_17ff24ad2414")).toBe("Ran the compliance scan");
    expect(s("assistant_setting_change", "personal_keys,retention_days,team_instructions")).toBe("Changed the OmniKrux assistant settings: personal keys, retention days and team instructions");
    expect(s("sign_in", "reviewer", { actor: "reviewer (password)" })).toBe("Signed in");
    expect(s("sign_in", "Ann", { actor: "reviewer", outcome: "failed" })).toBe("Ann could not sign in");
    expect(s("sign_in", "", { outcome: "FAILED" })).toBe("Could not sign in");
    for (const [action, label] of ACTION_LABELS) {
      const told = s(action);
      for (const app of ["hub", "kubernetes"] as const) {
        const failed = sentenceOf({ ...b, app, action, name: "N", outcome: "failed" });
        if (action === "sign_in" || action === "invite_accept") continue;
        expect(failed, `${action} (${label})`).toMatch(/^Could not /);
        expect(failed).not.toBe(told);
      }
    }
  });

  it("a read only switch says on or off, and an unlock says why", () => {
    const b = { app: "kubernetes", kind: "clusters", name: "prod" } as const;
    expect(sentenceOf({ ...b, action: "cluster_read_only", details: { on: true } })).toBe("Turned on read only for cluster prod");
    expect(sentenceOf({ ...b, action: "cluster_read_only", details: { on: false }, outcome: "failed" })).toBe("Could not turn off read only for cluster prod");
    expect(changeOf({ ...b, action: "cluster_unlock", details: { reason: "Roll back web" } })).toBe("Reason: Roll back web");
  });

  it("beforeNow says days 0 as for ever, and only for the retention change", () => {
    expect(beforeNow({ action: "audit_keep_change", details: { days: 30, was: 0 } })).toEqual({ before: "for ever", now: "30 days" });
    expect(beforeNow({ action: "audit_keep_change", details: { days: 0, was: 400 } })).toEqual({ before: "400 days", now: "for ever" });
    expect(beforeNow({ action: "scale", details: { days: 1, was: 2 } })).toBeNull();
  });

  it("shows who by name only, and the sign-in in the detail", async () => {
    serve(() => ({ records: [record(1, { actor: "ann@example.test (password)" })], next_before: null }));
    show();
    const row = await screen.findByRole("row", { name: /web-1/ });
    expect(within(row).getByText("ann@example.test")).toBeTruthy();
    fireEvent.click(row);
    expect(await screen.findByText(/^Signed in as ann@example.test \(password\)\. Started/)).toBeTruthy();
  });

  it("separates days and counts the whole log in the footer", async () => {
    serve(() => ({ records: [record(2, { started_at: "2026-11-08T10:00:00Z" }), record(1)], next_before: null }), INTACT, 500);
    show();
    await screen.findByRole("row", { name: /web-2/ });
    expect(screen.getAllByRole("presentation").filter((el) => el.querySelector("[class*=day]")).length).toBe(2);
    expect(await screen.findByText("2 of 500 records")).toBeTruthy();
  });

  it("explains a record with a before and now sentence and keeps the raw record folded", async () => {
    serve(() => ({ records: [record(1, { action: "audit_keep_change", kind: "Setting", name: "Audit", app: "hub", details: { days: 0, was: 400 } })], next_before: null }));
    show();
    fireEvent.click(await screen.findByRole("row", { name: /Changed how long the audit log keeps records to for ever/ }));
    expect(await screen.findByText("Before: 400 days. Now: for ever.")).toBeTruthy();
    expect(screen.getByText("Show the raw record").closest("details")!.open).toBe(false);
    expect(screen.queryByText(/This record has no diff/)).toBeNull();
  });
});
