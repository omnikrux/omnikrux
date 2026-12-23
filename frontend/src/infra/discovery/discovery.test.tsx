import { shortId } from "../api";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";
import { cellText, valueOf } from "./cells";
import { FOLD } from "./MapView";
import { missedReads } from "./api";

const iso = (min = 1) => new Date(Date.now() - min * 60_000).toISOString();
const account = (over: object = {}) => ({
  id: "a1", provider: "aws", name: "AWS 1234", state: "ok", phase: null, updated_at: iso(), tried_at: iso(), current: true, resources: 2, scopes: 1,
  error: null, notices: [], problems: [], ...over,
});
const own = { status: "cloud_made", reason: "A root volume attached to web-1.", parent_id: "r9", environment_id: null };
const inventory = {
  read_at: iso(), scanning: false, totals: { resources: 3, types: 2, ownership: { codable: 2, cloud_made: 1, elsewhere: 0, omnikrux: 0 } },
  categories: [{ name: "Serverless", types: [{ type: "lambda:function", label: "Lambda functions", count: 1, problems: 0, typed: false }] },
    { name: "Compute", types: [{ type: "ec2:instance", label: "Virtual machines", count: 2, problems: 1, typed: true }] }],
};
const row = (id: string, name: string) => ({
  id, name, native_id: `i-${id}`, region: "eu-west-1", account_id: "a1", state: "running", tags: { env: "prod" }, created_at: null, ownership: own,
  looks: [{ code: "admin_ports", text: "SSH open to the internet", tone: "bad" }], cells: { size: "t3.small", public: null, region: "eu-west-1" },
});
const table = { type: "ec2:instance", label: "Virtual machines", category: "Compute", read_at: iso(), columns: [{ key: "size", label: "Size" }, { key: "public", label: "Public" }, { key: "region", label: "Region" }], rows: [row("r1", "web-1"), row("r2", "web-2")], total: 2, next: null };
const resource = {
  resource: { ...row("r1", "web-1"), kind: "vm", type: "ec2:instance", provider: "aws", account: "AWS 1234", scope: "1234", service: null, environment: null, ips: [], current: true, first_seen: iso(), last_seen: iso(),
    related: [{ id: "r9", name: "web-asg", type: "autoscaling:group", relation: "parent" }] },
  properties: { Runtime: "python3.12", Environment: { Variables: { DB_PASSWORD: "[removed]" } } }, properties_read_at: iso(5),
};
const tile = (i: number) => ({ id: `t${i}`, name: `queue-${i}`, type: "sqs:queue", kind: null, state: null, ownership: { ...own, status: "codable" }, looks: [] });
const map = { read_at: iso(), regions: ["eu-west-1"], territories: [{ service: "orders", env: "prod", region: "eu-west-1", protected: true, tiles: Array.from({ length: FOLD + 1 }, (_, i) => tile(i)) }], fog: { cloud_made: [], elsewhere: [], no_service: [] } };
const coverage = { accounts: [{ id: "a1", name: "AWS 1234", read_at: iso(), next_scan_at: new Date(Date.now() + 10 * 60_000).toISOString(), regions: [{ region: "eu-west-1", enabled: true }, { region: "ap-east-1", enabled: false }],
  services: [{ service: "sqs", region: "eu-west-1", status: "read", count: 4, action: null, message: null }, { service: "kms", region: "eu-west-1", status: "denied", count: null, action: "kms:ListKeys", message: null }] }] };
const scan0 = { running: true, started_at: iso(2), finished_at: null, steps: [{ service: "sqs", region: "eu-west-1", status: "done", count: 4 }, { service: "kms", region: "eu-west-1", status: "reading", count: null }] };

const stamp = "2026-01-02T03:04:05+00:00";
const detail = { fields: [{ label: "Launched", value: stamp }], sections: [], fetched_at: iso(), error: null, rich: true };
let scan: object = scan0;
let accounts: object[];
let det: object = detail;
let inv: object;
let resourceFor = "r1";
const asked: string[] = [];
beforeEach(() => {
  scan = scan0; accounts = [account()]; det = detail; inv = inventory; resourceFor = "r1"; asked.length = 0; sessionStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    asked.push(url);
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    const path = url.split("?")[0].replace("/api/infra/", "");
    const all: Record<string, unknown> = {
      overview: { accounts, has_logins: true, totals: { resources: 3, services: 0, environments: 0, by_provider: {} }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] },
      [`resources/${resourceFor}`]: resource, [`resources/${resourceFor}/detail`]: det, inventory: inv, "inventory/ec2%3Ainstance": table, "inventory/rds%3Ainstance": { ...table, columns: [{ key: "age", label: "Age" }] }, "inventory/s3%3Abucket": { ...table, type: "s3:bucket", columns: [{ key: "region", label: "Region" }], rows: [{ ...row("b1", "assets"), region: null, cells: {} }] }, "inventory/sqs%3Aqueue": { ...table, columns: [{ key: "retention", label: "Retention" }], rows: [] }, coverage, scan, map,
    };
    return path in all ? answer(all[path]) : answer({ code: "not_found", message: "Not found." }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });
const show = (hash: string) => { location.hash = hash; return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>); };

describe("Cloud discovery", () => {
  it("lists the types by category and focuses its filter with /", async () => {
    show("#/infra/inventory");
    const nav = await screen.findByRole("navigation", { name: "Resource types found" });
    expect(within(nav).getByRole("link", { name: /Virtual machines/ }).getAttribute("href")).toBe("#/infra/inventory/ec2%3Ainstance");
    fireEvent.keyDown(window, { key: "/" });
    expect(document.activeElement).toBe(screen.getByRole("searchbox", { name: "Filter the types" }));
  });

  it("says so when the type filter matches no type", async () => {
    show("#/infra/inventory");
    const box = await screen.findByRole("searchbox", { name: "Filter the types" });
    fireEvent.change(box, { target: { value: "zzzzqq" } });
    expect(await screen.findByText("No type matches. Clear the filter to see every type.")).toBeTruthy();
  });

  it("counts only the matching types while the type filter is on", async () => {
    show("#/infra/inventory");
    const box = await screen.findByRole("searchbox", { name: "Filter the types" });
    expect(screen.queryByText(/match the filter/)).toBeNull();
    fireEvent.change(box, { target: { value: "bucket" } });
    expect(await screen.findByText(/match the filter/)).toBeTruthy();
  });

  it("heads each region and group of the map with a heading", async () => {
    show("#/infra/map");
    await screen.findByRole("region", { name: "orders prod, protected" });
    expect(screen.getAllByRole("heading", { level: 3 }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("heading", { level: 2 }).length).toBeGreaterThan(0);
  });

  it("says nothing was found instead of an empty grid", async () => {
    inv = { ...inventory, totals: { resources: 0, types: 0, ownership: {} }, categories: [] };
    show("#/infra/inventory");
    expect(await screen.findByText("Nothing found in this account")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open coverage" })).toBeTruthy();
  });

  it("opens a typed row in the Inspector with its properties, ownership and parent, and Escape closes it", async () => {
    show("#/infra/inventory/ec2%3Ainstance");
    fireEvent.click(await screen.findByRole("button", { name: "web-1" }));
    const panel = await screen.findByRole("complementary", { name: "Resource web-1" });
    expect(await within(panel).findByText("t3.small")).toBeTruthy();
    expect(within(panel).getByText("python3.12")).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Copy all properties" })).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "Variables" }));
    expect(within(panel).getByText("[removed]")).toBeTruthy();
    fireEvent.keyDown(within(panel).getByRole("tab", { name: "Details" }), { key: "End" });
    expect(within(panel).getByText("A root volume attached to web-1.")).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "web-asg" })).toBeTruthy();
    fireEvent.keyDown(panel, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("complementary")).toBeNull());
    expect(location.hash).toBe("#/infra/inventory/ec2%3Ainstance");
    // The click left the focus on the page: it still comes back to the row.
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "web-1" })));
  });

  it("leaves an unread cell blank and says global only where that is true", () => {
    expect(cellText(null)).toBe("");
    expect(cellText(false)).toBe("No");
    expect(valueOf("iam:role", "region", null)).toBe("global");
    expect(valueOf("s3:bucket", "region", null)).toBeNull();
    expect(valueOf("ec2:instance", "age", 1)).toBe("1 day");
  });

  it("warns that a failed or refused read leaves the lists incomplete", async () => {
    show("#/infra/inventory");
    expect(await screen.findByText(/1 read failed or was refused/)).toBeTruthy();
  });

  it("shows typed fields for a resource opened without its table", async () => {
    const was = resource.resource.cells;
    resource.resource.cells = { ...was, size: "m5.large" };
    show("#/infra/map");
    const land = await screen.findByRole("region", { name: "orders prod, protected" });
    fireEvent.click(within(land).getByRole("button", { name: /sqs:queue/ }));
    resourceFor = "t0";
    fireEvent.click(within(land).getByRole("button", { name: "queue-0, sqs:queue" }));
    expect(await screen.findByText("m5.large")).toBeTruthy();
    resource.resource.cells = was;
  });

  it("shows the exact missing action and the next scan in coverage", async () => {
    show("#/infra/coverage");
    expect(await screen.findByText("kms:ListKeys")).toBeTruthy();
    expect(screen.getByText(/Next scan in \d+ min/)).toBeTruthy();
    expect(screen.getByText(/not enabled in this account.*ap-east-1/)).toBeTruthy();
  });

  it("keeps the last good data of a failed account, with the error and its time", async () => {
    accounts = [account({ state: "failed", updated_at: iso(90), error: { code: "auth", message: "Sign in again." } })];
    show("#/infra/inventory");
    expect(await screen.findByText(/Sign in again\. What you see of it was read 2 h ago/)).toBeTruthy();
    expect(await screen.findByRole("navigation", { name: "Resource types found" })).toBeTruthy();
  });

  it("leaves / alone in Build and jumps to the search from the map", async () => {
    show("#/infra/build");
    fireEvent.keyDown(window, { key: "/" });
    expect(location.hash).toBe("#/infra/build");
    cleanup();
    show("#/infra/map");
    await screen.findByRole("region", { name: "orders prod, protected" });
    fireEvent.keyDown(window, { key: "/" });
    expect(location.hash).toBe("#/infra");
  });

  it("opens the first scan by itself once, with its live steps", async () => {
    accounts = [account({ state: "syncing", updated_at: null })];
    show("#/infra");
    expect(await screen.findByRole("heading", { name: "First scan of AWS 1234" })).toBeTruthy();
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("50");
    expect(location.hash).toBe("#/infra/scan");
    expect(sessionStorage.getItem("okx.infra.scan.a1")).toBe("1");
  });

  it("says nothing was read when every read was denied or failed", async () => {
    scan = { running: false, started_at: iso(2), finished_at: iso(1), steps: [{ service: "sqs", region: "eu-west-1", status: "failed", count: null }, { service: "kms", region: "eu-west-1", status: "denied", count: null }] };
    show("#/infra/scan");
    expect(await screen.findByText("Nothing was read: every read was denied or failed.")).toBeTruthy();
  });

  it("does not call a finished scan plain when a read failed", async () => {
    scan = { running: false, started_at: iso(2), finished_at: iso(1), steps: [{ service: "sqs", region: "eu-west-1", status: "done", count: 4 }] };
    show("#/infra/scan");
    expect(await screen.findByText(/Finished .*, 1 read failed/)).toBeTruthy();
  });

  it("folds a full territory by type and opens a tile", async () => {
    show("#/infra/map");
    const land = await screen.findByRole("region", { name: "orders prod, protected" });
    expect(within(land).queryByRole("button", { name: /queue-0/ })).toBeNull();
    fireEvent.click(within(land).getByRole("button", { name: /sqs:queue/ }));
    fireEvent.click(within(land).getByRole("button", { name: "queue-0, sqs:queue" }));
    expect(await screen.findByRole("complementary")).toBeTruthy();
    expect(asked).toContain("/api/infra/resources/t0");
  });

  it("sorts on the server from the header and keeps the choice in the address", async () => {
    show("#/infra/inventory/ec2%3Ainstance");
    const name = await screen.findByRole("columnheader", { name: /^Name/ });
    expect(name.getAttribute("aria-sort")).toBe("ascending");
    fireEvent.click(within(name).getByRole("button"));
    expect(location.hash).toBe("#/infra/inventory/ec2%3Ainstance?sort=name&dir=desc");
    await waitFor(() => expect(asked.some(u => u.includes("sort=name") && u.includes("dir=desc"))).toBe(true));
    expect((await screen.findByRole("columnheader", { name: /^Name/ })).getAttribute("aria-sort")).toBe("descending");
  });

  it("keeps the focus on the header that was sorted", async () => {
    show("#/infra/inventory/ec2%3Ainstance");
    const header = within(await screen.findByRole("columnheader", { name: /^Name/ })).getByRole("button");
    header.focus();
    fireEvent.click(header);
    await waitFor(() => expect(location.hash).toContain("dir=desc"));
    await waitFor(() => expect(screen.getByRole("columnheader", { name: /^Name/ }).getAttribute("aria-sort")).toBe("descending"));
    expect(document.activeElement?.textContent).toContain("Name");
    expect(document.activeElement?.tagName).toBe("BUTTON");
  });

  it("sorts Age the opposite way to the created date", async () => {
    show("#/infra/inventory/rds%3Ainstance");
    const header = within(await screen.findByRole("columnheader", { name: /^Age/ })).getByRole("button");
    fireEvent.click(header);
    await waitFor(() => expect(location.hash).toContain("sort=created"));
    expect(location.hash).toContain("dir=desc");
    await waitFor(() => expect(screen.getByRole("columnheader", { name: /^Age/ }).getAttribute("aria-sort")).toBe("ascending"));
  });

  it("drills into a group with a breadcrumb and goes back", async () => {
    show("#/infra/map?group=orders%20prod");
    const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "All" })).toBeTruthy();
    expect(crumbs.textContent).toContain("orders");
    expect(within(crumbs).getByRole("link", { name: "All" }).getAttribute("href")).toBe("#/infra/map");
  });

  it("links a resource to its cloud console in a new tab and to the map", async () => {
    show("#/infra/inventory/ec2%3Ainstance");
    fireEvent.click(await screen.findByRole("button", { name: "web-1" }));
    const panel = await screen.findByRole("complementary", { name: "Resource web-1" });
    const console = await within(panel).findByRole("link", { name: "Open in the AWS console" });
    expect(console.getAttribute("target")).toBe("_blank");
    expect(console.getAttribute("rel")).toBe("noopener noreferrer");
    expect(within(panel).getByRole("link", { name: "Show on map" }).getAttribute("href")).toBe("#/infra/map?focus=r1");
  });

  it("reads the live detail on opening, shows it with local dates and reads the table again", async () => {
    show("#/infra/inventory/ec2%3Ainstance");
    fireEvent.click(await screen.findByRole("button", { name: "web-1" }));
    const panel = await screen.findByRole("complementary", { name: "Resource web-1" });
    expect(await within(panel).findByText(new Date(stamp).toLocaleString())).toBeTruthy();
    expect(within(panel).getByRole("heading", { name: /^Read from the cloud/ })).toBeTruthy();
    expect(asked).toContain("/api/infra/resources/r1/detail");
    await waitFor(() => expect(asked.filter(u => u.startsWith("/api/infra/inventory/ec2%3Ainstance")).length).toBeGreaterThan(1));
  });

  it("closes the panel with Escape pressed on the map", async () => {
    show("#/infra/map?focus=t0");
    resourceFor = "t0";
    const tile = await screen.findByRole("button", { name: "queue-0, sqs:queue" });
    await screen.findByRole("complementary");
    fireEvent.keyDown(tile, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("complementary")).toBeNull());
  });

  it("writes the tile names out inside a single group", async () => {
    show("#/infra/map?group=orders%20prod");
    fireEvent.click(await screen.findByRole("button", { name: /sqs:queue/ }));
    expect(screen.getByText("queue-0").closest("[aria-hidden]")?.textContent).toContain("sqs:queue");
  });

  it("counts a type's problems and its warnings apart", async () => {
    inv = { ...inventory, categories: [{ name: "Compute", types: [{ type: "ec2:instance", label: "Virtual machines", count: 24, problems: 24, bad: 1, warn: 23, typed: true }] }] };
    show("#/infra/inventory");
    const nav = await screen.findByRole("navigation", { name: "Resource types found" });
    expect(nav.querySelector('[data-tone="bad"]')?.getAttribute("aria-label")).toBe("1 problem");
    expect(nav.querySelector('[data-tone="warn"]')?.getAttribute("aria-label")).toBe("23 warnings");
  });

  it("marks a type with only warnings as a warning, not a failure", async () => {
    inv = { ...inventory, categories: [{ name: "Compute", types: [{ type: "ec2:instance", label: "Virtual machines", count: 2, problems: 1, bad: 0, warn: 1, typed: true }] }] };
    show("#/infra/inventory");
    const nav = await screen.findByRole("navigation", { name: "Resource types found" });
    expect(nav.querySelector('[data-tone="warn"]')).toBeTruthy();
    expect(nav.querySelector('[data-tone="bad"]')).toBeNull();
  });

  it("says how many global resources a region filter leaves out", async () => {
    inv = { ...inventory, left_out: { "sqs:queue": 2 } };
    show("#/infra/inventory/sqs%3Aqueue");
    await screen.findByRole("option", { name: /Ireland|eu-west-1/ });
    fireEvent.change(screen.getByRole("combobox", { name: "Region" }), { target: { value: "eu-west-1" } });
    expect(await screen.findByText(/The region filter leaves out 2 resources that are global or have no region/)).toBeTruthy();
  });

  it("lists a fact once when the live read holds it, and drops an empty bucket Region column", async () => {
    det = { ...detail, fields: [{ label: "Size", value: "t3.large" }] };
    show("#/infra/inventory/ec2%3Ainstance");
    fireEvent.click(await screen.findByRole("button", { name: "web-1" }));
    await screen.findByText("t3.large");
    const panel = screen.getByRole("complementary");
    expect(within(panel).getAllByText("Size")).toHaveLength(1);
    cleanup();
    show("#/infra/inventory/s3%3Abucket");
    await screen.findByRole("button", { name: "assets" });
    expect(screen.queryByRole("columnheader", { name: /Region/ })).toBeNull();
  });
});

it("tells rows with the same name apart by the end of the native id, or the scope", () => {
  expect(shortId({ native_id: "sg-0abc", name: "default", scope: "111" })).toBe("sg-0abc");
  expect(shortId({ native_id: "/subscriptions/x/networkSecurityGroups/default", name: "default", scope: "rg-web" })).toBe("rg-web");
});

describe("missedReads (X121)", () => {
  it("counts failed and denied reads only, and is 0 with no account", () => {
    const svc = (status: string) => ({ status }) as never;
    expect(missedReads({ services: [svc("ok"), svc("failed"), svc("denied"), svc("partial")] } as never)).toBe(2);
    expect(missedReads(undefined)).toBe(0);
  });
});
