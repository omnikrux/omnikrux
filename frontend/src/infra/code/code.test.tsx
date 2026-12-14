import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FixButton } from "../grade/parts";
import InfraApp from "../InfraApp";
import { forgetDrafts } from "./CodeSpace";
import { setMode } from "./mode";
import ResourceCode, { parseField } from "./ResourceCode";
import { blockRange, conflictLine } from "./text";

const MAIN = `# prod
resource "aws_db_instance" "orders" {
  user_data = <<EOT
  }
EOT
  publicly_accessible = false
  tags = {
    owner = "shop"
  }
}

resource "aws_s3_bucket" "logs" {
  bucket = "logs{1}"
}
`;

let calls: { method: string; url: string; body: any }[];
let routes: Record<string, () => [number, unknown]>;
let editable: boolean;
const env = { id: "e1", service: "shop", name: "prod", status: "drift", from_cloud: true, account_ids: [], snapshots: [], definitions: [], secrets: [], resources: [{ id: "r1", name: "orders", type: "aws_db_instance", address: "aws_db_instance.orders", status: "in_code", exception_reason: null }] };
const decision = { id: "d1", environment_id: "e1", environment_name: "prod", key: "orders", resource_type: "aws_db_instance", provider: "aws", field: "core.publicly_accessible", missing: false, extra: false, sensitive: false, code: false, cloud: true, found_at: new Date().toISOString(), suggestion: "put_back", outcome: "pending", can_accept: true, rule: null, source: null };
let decisions: unknown[];

beforeEach(() => {
  calls = []; routes = {}; decisions = []; editable = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown, status = 200) => { const res = { ok: status < 300, status, json: async () => value, clone: () => res } as unknown as Response; return res; };
    const own = routes[`${method} ${url}`];
    if (own) { const [status, value] = own(); return answer(value, status); }
    const path = url.split("?")[0];
    if (path === "/api/infra/environments/e1/code") return answer({ files: [{ name: "main.tf", text: MAIN }], version: "v1", editable, why_not: editable ? null : "This design has no written code.", updated_at: null });
    if (path === "/api/infra/environments/e1/code/plan") return answer({ id: "p1" }, 201);
    if (path === "/api/infra/environments/e1/resources/aws_db_instance.orders/fields") return answer({
      address: "aws_db_instance.orders", type: "aws_db_instance", resource_id: "r1", version: "v1", fields: [
        { name: "instance_class", value: "db.t3.micro", kind: "string", editable: true, sensitive: false, why_not: null },
        { name: "publicly_accessible", value: false, kind: "bool", editable: true, sensitive: false, why_not: null },
        { name: "password", value: "hunter2", kind: "string", editable: false, sensitive: true, why_not: null },
      ],
    });
    if (path === "/api/infra/environments/e1/resources/aws_db_instance.orders/edit") return answer({ id: "p2" }, 201);
    if (path === "/api/infra/environments/e1") return answer(env);
    if (path === "/api/infra/overview") return answer({ accounts: [], has_logins: true, totals: { resources: 0, services: 0, environments: 0, by_provider: {} }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] });
    if (path === "/api/infra/environments") return answer({ environments: [env], suggested: [] });
    if (path === "/api/infra/drift/decisions") return answer({ items: decisions, total: decisions.length, expected: 0, checked_at: null, environments: decisions.length ? [{ id: "e1", name: "prod", count: decisions.length }] : [] });
    return answer({ detail: { code: "not_found", message: "No such thing." } }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); forgetDrafts(); setMode("interactive"); location.hash = ""; });

const wrap = (node: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);
const posted = () => calls.filter(c => c.method === "POST");
const openCode = () => { setMode("code"); location.hash = "#/infra/build/e1"; wrap(<InfraApp />); };

describe("code text", () => {
  it("finds a block past braces in strings and heredocs, and the line of a field", () => {
    expect(blockRange(MAIN, "aws_db_instance", "orders")).toEqual([1, 9]);
    expect(blockRange(MAIN, "aws_s3_bucket", "logs")).toEqual([11, 13]);
    expect(conflictLine(MAIN, decision)).toBe(5);
    expect(conflictLine(MAIN, { ...decision, field: "extras.tags.owner" })).toBe(7);
    expect(conflictLine(MAIN, { ...decision, key: "gone" })).toBeNull();
    expect(conflictLine(MAIN.replace('"orders"', '"shop_orders__a"'), { ...decision, key: "shop-orders" })).toBe(5);
    expect(conflictLine(MAIN, { ...decision, key: "other", field: "aws_db_instance.orders.publicly_accessible" })).toBe(5);
  });

  it("reads typed values by kind", () => {
    expect(parseField("number", "20")).toEqual({ value: 20 });
    expect(parseField("number", "")).toHaveProperty("wrong");
    expect(parseField("list", '["a"]')).toEqual({ value: ["a"] });
    expect(parseField("map", "[]")).toHaveProperty("wrong");
  });
});

describe("code mode", () => {
  it("plans the edited files with Ctrl+S", async () => {
    openCode();
    const box = await screen.findByRole("textbox", { name: "main.tf" });
    const changed = MAIN.replace("accessible = false", "accessible = true");
    fireEvent.change(box, { target: { value: changed } });
    fireEvent.keyDown(box, { key: "s", ctrlKey: true });
    await waitFor(() => expect(location.hash).toBe("#/infra/build/e1?plan=p1"));
    expect(posted()[0].body).toEqual({ files: [{ name: "main.tf", text: changed }], version: "v1" });
    // The plan may fail or be left: the edit is still there.
    location.hash = "#/infra/build/e1";
    expect((await screen.findByRole("textbox", { name: "main.tf" }) as HTMLTextAreaElement).value).toBe(changed);
  });

  it("drops the draft once its plan is applied, even when the server formatted the code", async () => {
    openCode();
    fireEvent.change(await screen.findByRole("textbox", { name: "main.tf" }), { target: { value: `${MAIN}  \n` } });
    fireEvent.click(screen.getByRole("button", { name: "Make plan" }));
    await waitFor(() => expect(location.hash).toContain("plan=p1"));
    routes["GET /api/infra/environments/e1/code"] = () => [200, { files: [{ name: "main.tf", text: MAIN }], version: "v2", editable: true, why_not: null, updated_at: null }];
    routes["GET /api/infra/plans/p1"] = () => [200, { id: "p1", status: "applied" }];
    cleanup();
    openCode();
    await screen.findByRole("textbox", { name: "main.tf" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Discard edits" })).toBeNull());
    expect(screen.queryByText("Someone else changed this code.")).toBeNull();
  });

  it("names the file and line of code that does not parse", async () => {
    routes["POST /api/infra/environments/e1/code/plan"] = () => [422, { detail: { code: "invalid_code", message: "A closing brace is missing.", file: "main.tf", line: 2 } }];
    openCode();
    fireEvent.change(await screen.findByRole("textbox", { name: "main.tf" }), { target: { value: `${MAIN}{` } });
    fireEvent.click(screen.getByRole("button", { name: "Make plan" }));
    expect(await screen.findByText("main.tf, line 2.")).toBeTruthy();
    expect(screen.getByText(/A closing brace is missing/)).toBeTruthy();
  });

  it("opens the waiting plan, and offers a copy after someone else changed the code", async () => {
    routes["GET /api/infra/environments/e1"] = () => [200, { ...env, plan_id: "p9" }];
    routes["POST /api/infra/environments/e1/code/plan"] = () => [409, { detail: { code: "run_going", message: "A change is running or waiting." } }];
    openCode();
    fireEvent.change(await screen.findByRole("textbox", { name: "main.tf" }), { target: { value: `${MAIN}# mine` } });
    fireEvent.click(screen.getByRole("button", { name: "Make plan" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open the plan" }));
    expect(location.hash).toContain("plan=p9");
    routes["GET /api/infra/environments/e1/code"] = () => [200, { files: [{ name: "main.tf", text: `${MAIN}# theirs` }], version: "v2", editable: true, why_not: null, updated_at: null }];
    cleanup();
    openCode();
    expect(await screen.findByRole("button", { name: "Copy my main.tf" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
  });

  it("shows drift under its line and accepts it", async () => {
    decisions = [decision];
    routes["POST /api/infra/drift/decisions/d1"] = () => [200, { decision, plan: null, rule: null, hidden: 0 }];
    openCode();
    fireEvent.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(posted()[0].body).toEqual({ choice: "accept" }));
    expect(screen.getByRole("textbox", { name: "main.tf, lines 1 to 6" })).toBeTruthy();
  });

  it("lists the other changes an accept takes along, and sends their ids", async () => {
    decisions = [decision, { ...decision, id: "d2", field: "extras.tags.owner" }];
    routes["POST /api/infra/drift/decisions/d1"] = () => [200, { decision, plan: null, rule: null, hidden: 0 }];
    openCode();
    fireEvent.click((await screen.findAllByRole("button", { name: "Accept" }))[0]);
    expect(posted()).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Accept all 2" }));
    await waitFor(() => expect(posted()).toHaveLength(1));
  });

  it("keeps the cursor on a new line typed above a drift note", async () => {
    decisions = [decision];
    openCode();
    await screen.findByRole("button", { name: "Accept" });
    const above = screen.getByRole("textbox", { name: "main.tf, lines 1 to 6" }) as HTMLTextAreaElement;
    above.focus();
    fireEvent.change(above, { target: { value: `${above.value}\n`, selectionStart: above.value.length + 1 } });
    const below = document.activeElement as HTMLTextAreaElement;
    expect(below.getAttribute("aria-label")).toMatch(/lines 7 to/);
    expect(below.selectionStart).toBe(0);
  });

  it("is read only for a design with no written code", async () => {
    editable = false;
    openCode();
    expect((await screen.findByRole("textbox", { name: "main.tf" }) as HTMLTextAreaElement).readOnly).toBe(true);
    expect(screen.queryByRole("button", { name: "Make plan" })).toBeNull();
    expect(screen.getByRole("button", { name: "Edit it in the form" })).toBeTruthy();
  });
});

describe("resource form and fix", () => {
  it("sends only what changed and never shows a sensitive value", async () => {
    wrap(<ResourceCode environmentId="e1" resourceId="r1" />);
    const field = await screen.findByLabelText("instance_class");
    expect(screen.queryByText("hunter2")).toBeNull();
    const save = screen.getByRole("button", { name: "Save as a plan" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(field, { target: { value: "db.t3.small" } });
    fireEvent.click(save);
    await waitFor(() => expect(location.hash).toBe("#/infra/build/e1?plan=p2"));
    expect(posted()[0].body).toEqual({ set: { instance_class: "db.t3.small" }, version: "v1" });
  });

  it("makes the fix's plan in the resource's state", async () => {
    routes["POST /api/infra/grade/findings/f1/fix"] = () => [201, { plan: { id: "p3" }, environment_id: "e1" }];
    wrap(<FixButton id="f1" title="Public bucket" />);
    fireEvent.click(screen.getByRole("button", { name: "Fix: Public bucket" }));
    await waitFor(() => expect(location.hash).toBe("#/infra/build/e1?plan=p3"));
  });
});
