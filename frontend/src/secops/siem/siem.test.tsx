import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SiemPage } from "./SiemPage";
import { SiemSettings } from "./SiemSettings";
import { agentPlan, dest, hosts, sources, status } from "./fixtures";
import { hubApp, hubFixture } from "../../test/hubApps";

let answers: Record<string, unknown> = {}, calls: { key: string; body: unknown }[] = [];
beforeEach(() => {
  calls = []; answers = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.split("?")[0]}`;
    calls.push({ key, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const a = answers[key];
    if (a === undefined) return { ok: false, status: 404, json: async () => ({ detail: "nope" }), text: async () => "nope" } as Response;
    return { ok: true, status: 200, json: async () => a } as Response;
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);

describe("Wazuh found in a cluster", () => {
  const none = status({ mode: "none", wazuh: null, coverage: null, sources: null });
  const one = { cluster_id: "c1", cluster: "kind", namespace: "wazuh-test", manager_service: "wazuh", indexer_service: "idx" };
  it("says where it runs, links it with one press and names a cluster it could not look at", async () => {
    answers["GET /api/secops/siem"] = none;
    answers["GET /api/secops/siem/found"] = { items: [one], not_checked: [{ cluster_id: "c2", cluster: "old", reason: "It did not answer in time." }] };
    answers["POST /api/secops/siem/link/found"] = { linked: true, link: {} };
    wrap(<SiemPage admin />);
    expect(await screen.findByText("Wazuh is running in kind, namespace wazuh-test")).toBeTruthy();
    expect(screen.getByText(/A SIEM collects security events/)).toBeTruthy();
    expect(screen.getByText(/Could not look at old/)).toBeTruthy();
    expect(screen.getByText("No Wazuh yet? Install it")).toBeTruthy();
    fireEvent.click(screen.getByText("Link it"));
    await waitFor(() => expect(calls.find(c => c.key === "POST /api/secops/siem/link/found")?.body).toEqual({ cluster_id: "c1", namespace: "wazuh-test" }));
  });

  it("without the Kubernetes app it offers no install", async () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("secops")], available: [] };
    answers["GET /api/secops/siem"] = none;
    answers["GET /api/secops/siem/found"] = { items: [], not_checked: [] };
    wrap(<SiemPage admin />);
    expect(await screen.findByText(/Link a Wazuh server you already run/)).toBeTruthy();
    expect(screen.queryByText("No Wazuh yet? Install it")).toBeNull();
    expect(screen.queryByText("Install Wazuh")).toBeNull();
  });

  it("asks only for the part that could not be read and never shows a stored value", async () => {
    answers["GET /api/secops/siem"] = none;
    answers["GET /api/secops/siem/found"] = { items: [one], not_checked: [] };
    answers["POST /api/secops/siem/link/found"] = { linked: false, problem: "Wazuh is here, but the manager password could not be read from its Secrets.", missing: ["the manager password"], known: { cluster: "kind", namespace: "wazuh-test" } };
    wrap(<SiemPage admin />);
    fireEvent.click(await screen.findByText("Link it"));
    expect(await screen.findByText(/manager password could not be read/)).toBeTruthy();
    expect(screen.queryByLabelText("Indexer password")).toBeNull();
    expect(screen.queryByLabelText(/Certificate authority/)).toBeNull();
    const go = screen.getByText("Link it", { selector: "button[type=submit]" }) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("API password"), { target: { value: "typed-1" } });
    expect(go.disabled).toBe(false);
  });

  it("lists every Wazuh found and keeps Link it for an Admin", async () => {
    answers["GET /api/secops/siem"] = none;
    answers["GET /api/secops/siem/found"] = { items: [one, { ...one, cluster_id: "c2", cluster: "prod" }], not_checked: [] };
    wrap(<SiemPage admin={false} />);
    expect(await screen.findByText("Wazuh is running in prod, namespace wazuh-test")).toBeTruthy();
    expect(screen.getAllByText("Link it").every(b => (b as HTMLButtonElement).disabled)).toBe(true);
  });

  it("shows nothing made up when none is found", async () => {
    answers["GET /api/secops/siem"] = none;
    answers["GET /api/secops/siem/found"] = { items: [], not_checked: [] };
    wrap(<SiemPage admin />);
    expect(await screen.findByText("No Wazuh was found in the clusters you can read.")).toBeTruthy();
  });
});

describe("SIEM page", () => {
  it("offers to link or install when no SIEM is set up, for admins only", async () => {
    answers["GET /api/secops/siem"] = status({ mode: "none", wazuh: null, coverage: null, sources: null });
    wrap(<SiemPage admin={false} />);
    expect(await screen.findByText("No SIEM linked")).toBeTruthy();
    expect((screen.getByText("Link my Wazuh") as HTMLButtonElement).disabled).toBe(true);
  });

  it("keeps the install plan open when creating it flips the status to installing", async () => {
    answers["GET /api/secops/siem"] = status({ mode: "none", wazuh: null, coverage: null, sources: null });
    answers["GET /api/clusters"] = [{ id: "c1", name: "dev", status: "ready" }];
    answers["POST /api/secops/siem/install/check"] = { ok: true, needs: [], existing: null };
    answers["POST /api/secops/siem/install/plan"] = { plan_id: "p1", title: "Install Wazuh in dev", summary: ["Adds a namespace"], warnings: [], blocked: [], diff: null, confirm_text: null, apply_label: "Install", expires_at: "2026-12-15T11:00:00Z" };
    wrap(<SiemPage admin />);
    fireEvent.click(await screen.findByText("Install Wazuh"));
    fireEvent.change(await screen.findByRole("combobox", { name: "Cluster" }), { target: { value: "c1" } });
    const go = await screen.findByText("Show the plan");
    await waitFor(() => expect((go as HTMLButtonElement).disabled).toBe(false));
    answers["GET /api/secops/siem"] = status({ mode: "installing", wazuh: { version: null, place: null, status: "installing", error: null, last_read: null }, coverage: null, sources: null });
    fireEvent.click(go);
    expect(await screen.findByText("Install Wazuh in dev")).toBeTruthy();
    expect(screen.getByText("Wazuh is installing")).toBeTruthy();
    // Cancel before apply takes the half made link away.
    answers["DELETE /api/secops/siem/link"] = {};
    fireEvent.click(screen.getByText("Cancel"));
    await waitFor(() => expect(calls.some(c => c.key === "DELETE /api/secops/siem/link")).toBe(true));
  });

  it("shows coverage, filters machines and opens a row to its alerts", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/hosts"] = hosts;
    answers["GET /api/secops/siem/hosts/vm1/alerts"] = { items: [{ id: "a1", timestamp: "2026-12-15T09:00:00Z", level: 12, rule_id: "5712", description: "SSH brute force", agent: "web-1", location: "/var/log/auth.log" }] };
    wrap(<SiemPage admin />);
    expect(await screen.findByText("web-1")).toBeTruthy();
    expect(screen.getByText("Not checked: Azure: no read access to account b")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "No agent" }));
    expect(screen.queryByText("web-1")).toBeNull();
    expect(screen.getByText("db-1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "All machines" }));
    fireEvent.click(screen.getByText("web-1"));
    expect(await screen.findByText(/SSH brute force/)).toBeTruthy();
  });

  it("explains why an agent cannot be installed in one click, and blocks non admins", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/hosts"] = hosts;
    wrap(<SiemPage admin={false} />);
    fireEvent.click(await screen.findByText("gcp-1"));
    expect(screen.getByText("Needs the guest agent turned on.")).toBeTruthy();
    fireEvent.click(screen.getByText("db-1"));
    expect((screen.getByText("Install agent") as HTMLButtonElement).disabled).toBe(true);
  });

  it("plans, applies and follows an agent install", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/hosts"] = hosts;
    answers["POST /api/secops/siem/agents/plan"] = agentPlan;
    answers["POST /api/infra/agents/ap1/apply"] = {};
    answers["GET /api/infra/agents/ap1"] = { status: "done", machines: [{ id: "vm2", status: "done", message: null }] };
    wrap(<SiemPage admin />);
    fireEvent.click(await screen.findByText("db-1"));
    fireEvent.click(screen.getByText("Install agent"));
    expect(await screen.findByText(/install.sh --password \*\*\*\*/)).toBeTruthy();
    expect(screen.getByText(/Run it yourself/)).toBeTruthy();
    fireEvent.click(screen.getByText("Install agent", { selector: "dialog button, [role=dialog] button" }));
    expect(await screen.findByText(/Agent installed/)).toBeTruthy();
    expect(calls.find(c => c.key === "POST /api/secops/siem/agents/plan")?.body).toEqual({ machine_ids: ["vm2"], agent_group: "default" });
  });

  it("says alerts were not read when the indexer is down, and keeps showing agents", async () => {
    answers["GET /api/secops/siem"] = status({ wazuh: { version: "4.14.1", place: null, status: "error", error: "The indexer is unreachable.", last_read: "2026-12-15T09:00:00Z" } });
    answers["GET /api/secops/siem/hosts"] = hosts;
    wrap(<SiemPage admin />);
    expect((await screen.findByRole("alert")).textContent).toContain("Alerts not read");
    expect(await screen.findByText("db-1")).toBeTruthy();
  });

  it("shows the three blocks of a log source and Add to Wazuh only for an installed Wazuh", async () => {
    answers["GET /api/secops/siem"] = status({ mode: "installed" });
    answers["GET /api/secops/siem/sources"] = sources;
    wrap(<SiemPage admin />);
    fireEvent.click(await screen.findByText("Log sources"));
    fireEvent.click(await screen.findByText("CloudTrail"));
    expect(screen.getByText("1. In your cloud")).toBeTruthy();
    expect(screen.getByText("3. Wazuh configuration")).toBeTruthy();
    expect(screen.getByText("Add to Wazuh")).toBeTruthy();
    fireEvent.click(screen.getByText("VPC flow logs"));
    expect(screen.getByText("Nothing to turn on.")).toBeTruthy();
  });

  it("hands a linked Wazuh the block to add itself", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/sources"] = sources;
    wrap(<SiemPage admin />);
    fireEvent.click(await screen.findByText("Log sources"));
    fireEvent.click(await screen.findByText("CloudTrail"));
    expect(screen.queryByText("Add to Wazuh")).toBeNull();
    expect(screen.getByText(/ossec.conf yourself/)).toBeTruthy();
  });
});

describe("Settings, SIEM", () => {
  it("lists destinations with their state and never shows a secret", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/link"] = { link: { mode: "linked", cluster_id: null, manager_url: "https://w:55000", manager_user: "api", manager_password_set: true, indexer_url: "https://w:9200", indexer_user: "idx", indexer_password_set: true, ca_pem_set: false, agent_address: null, enrollment_password_set: false } };
    answers["GET /api/secops/siem/destinations"] = { items: [dest()] };
    wrap(<SiemSettings onGo={vi.fn()} />);
    expect(await screen.findByText("Splunk prod")).toBeTruthy();
    expect(screen.getByText("Failing")).toBeTruthy();
    expect(screen.getByText("connection refused")).toBeTruthy();
    fireEvent.click(screen.getByText("Edit", { selector: "li button" }));
    expect(within(screen.getByRole("dialog")).getByText("set")).toBeTruthy();
    expect(document.body.innerHTML).not.toContain("hunter2");
  });

  it("sends a new destination's secret once and sends nothing for an empty replace", async () => {
    answers["GET /api/secops/siem"] = status({ mode: "none", wazuh: null, coverage: null, sources: null });
    answers["GET /api/secops/siem/destinations"] = { items: [] };
    answers["POST /api/secops/siem/destinations"] = dest();
    wrap(<SiemSettings onGo={vi.fn()} />);
    fireEvent.click(await screen.findByText("Add destination", { selector: "button.okx-btn--sm" }));
    expect((screen.getByText("Wazuh") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Splunk prod" } });
    fireEvent.change(screen.getByLabelText("HEC address"), { target: { value: "https://splunk:8088" } });
    fireEvent.change(screen.getByLabelText("Source type"), { target: { value: "omnikrux" } });
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "hunter2" } });
    fireEvent.click(screen.getAllByText("Add destination").at(-1)!);
    await waitFor(() => expect(calls.some(c => c.key === "POST /api/secops/siem/destinations")).toBe(true));
    const b = calls.find(c => c.key === "POST /api/secops/siem/destinations")!.body as { secret: object; config: object };
    expect(b.secret).toEqual({ token: "hunter2" });
    expect(b.config).toEqual({ url: "https://splunk:8088", sourcetype: "omnikrux" });
  });

  it("points to SIEM when none is linked", async () => {
    answers["GET /api/secops/siem"] = status({ mode: "none", wazuh: null, coverage: null, sources: null });
    answers["GET /api/secops/siem/destinations"] = { items: [] };
    const go = vi.fn();
    wrap(<SiemSettings onGo={go} />);
    fireEvent.click(await screen.findByText("Go to SIEM"));
    expect(go).toHaveBeenCalled();
  });
});

describe("Settings, SIEM, deleted by someone else", () => {
  it("a destination removed while its form is open keeps the text, turns Save off, and Close works", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/link"] = { link: null };
    answers["GET /api/secops/siem/destinations"] = { items: [dest()] };
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><SiemSettings onGo={vi.fn()} /></QueryClientProvider>);
    fireEvent.click(await screen.findByText("Edit", { selector: "li button" }));
    const form = within(screen.getByRole("dialog"));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "Splunk renamed" } });
    answers["GET /api/secops/siem/destinations"] = { items: [] };
    await client.invalidateQueries();
    expect(await form.findByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((form.getByLabelText("Name") as HTMLInputElement).value).toBe("Splunk renamed");
    expect((form.getByRole("button", { name: "Save changes" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(form.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("a Wazuh link removed while Edit link is open keeps the text, turns Save off, and Close works", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/link"] = { link: { mode: "linked", cluster_id: null, manager_url: "https://w:55000", manager_user: "api", manager_password_set: true, indexer_url: "https://w:9200", indexer_user: "idx", indexer_password_set: true, ca_pem_set: false, agent_address: null, enrollment_password_set: false } };
    answers["GET /api/secops/siem/destinations"] = { items: [] };
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><SiemSettings onGo={vi.fn()} /></QueryClientProvider>);
    fireEvent.click(await screen.findByText("Edit link"));
    const form = within(screen.getByRole("dialog"));
    fireEvent.change(form.getByLabelText("API user"), { target: { value: "api2" } });
    answers["GET /api/secops/siem"] = status({ mode: "none", wazuh: null, coverage: null, sources: null });
    await act(async () => { await client.invalidateQueries(); });
    expect(await form.findByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((form.getByLabelText("API user") as HTMLInputElement).value).toBe("api2");
    expect((form.getByRole("button", { name: "Save link" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(form.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("Security settings, SIEM", () => {
  const linked = { mode: "linked", cluster_id: null, manager_url: "https://w:55000", manager_user: "api", manager_password_set: true, indexer_url: "https://w:9200", indexer_user: "idx", indexer_password_set: true, ca_pem_set: false, agent_address: "10.0.0.9", enrollment_password_set: false };
  it("says why when the status cannot be read, never that nothing is linked", async () => {
    wrap(<SiemSettings onGo={vi.fn()} />);
    expect(await screen.findByText("Security did not answer")).toBeTruthy();
    expect(screen.queryByText("No SIEM linked")).toBeNull();
  });
  it("sends an emptied agent address, so it is cleared", async () => {
    answers["GET /api/secops/siem"] = status();
    answers["GET /api/secops/siem/link"] = { link: linked };
    answers["GET /api/secops/siem/destinations"] = { items: [] };
    answers["PUT /api/secops/siem/link"] = linked;
    wrap(<SiemSettings onGo={vi.fn()} />);
    fireEvent.click(await screen.findByText("Edit link"));
    const form = within(screen.getByRole("dialog"));
    fireEvent.change(form.getByLabelText("Address agents use to reach the manager (optional)"), { target: { value: "" } });
    fireEvent.click(form.getByRole("button", { name: "Save link" }));
    await waitFor(() => expect(calls.find(c => c.key === "PUT /api/secops/siem/link")).toBeTruthy());
    expect(calls.find(c => c.key === "PUT /api/secops/siem/link")?.body).toMatchObject({ agent_address: "" });
  });
});
