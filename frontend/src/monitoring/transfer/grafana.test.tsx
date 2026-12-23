import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { installFakeMonitoringApi } from "../test/fakeMonitoringApi";
import { renderMonitoringApp, tabsWith } from "../test/renderMonitoringApp";
import { alertFormMarks, clearAlertForms } from "../alerts/rules/formSessions";
import { TransferRequestError, type GrafanaDashboardsOut, type GrafanaOut } from "./api";
import { GrafanaDashboardList } from "./GrafanaDashboardList";
import { connectionLabel, grafanaWhere } from "./grafanaLabels";

const T = "2026-01-01T00:00:00Z";
const TOKEN = "glsa_example-token-4711";
const SIGN_IN = "Main rejected the sign-in (HTTP 401). Check the token, or the user name and password.";
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const CLUSTERS = [{ id: "c1", name: "dev", context_name: "kind-dev", server: null, original_server: null, provider: "kind", region: null, environment: "dev", state: "connected", message: null, source: "file" }];
const fallback = async (url: string) => json(url === "/api/clusters" ? CLUSTERS : []);

function grafana(id: string, name: string, over: Partial<GrafanaOut> = {}): GrafanaOut {
  return {
    id, name, reach: "url", url: "http://grafana.example.invalid:3000", cluster_id: null, cluster_name: null, namespace: null, service: null,
    port: null, scheme: "http", path_prefix: "", auth: { type: "none", username: null, has_password: false, has_token: false },
    dashboards_imported: 0, same_as: null, created_at: T, updated_at: T, ...over,
  };
}
const bearer: GrafanaOut["auth"] = { type: "bearer", username: null, has_password: false, has_token: true };

const open = () => renderMonitoringApp({ tabs: tabsWith({ page: "sources" }) });
const frame = () => act(() => new Promise((r) => setTimeout(r, 0)));

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  for (const id of [...alertFormMarks.keys()]) clearAlertForms(id);
});

describe("grafanaWhere", () => {
  it("names the address or the cluster service", () => {
    expect(grafanaWhere(grafana("g", "G"))).toBe("http://grafana.example.invalid:3000");
    expect(grafanaWhere(grafana("g", "G", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "grafana", port: "80" })))
      .toBe("dev · monitoring/grafana:80");
    expect(grafanaWhere({ reach: "cluster", cluster_id: "c1", namespace: "monitoring", service: "grafana", port: "80" }, "prod")).toBe("prod · monitoring/grafana:80");
  });
});

describe("Grafana connections on the Sources page", () => {
  it("lists connections and says when there are none", async () => {
    installFakeMonitoringApi({}, fallback);
    open();
    expect(await screen.findByText("No Grafana connected. Connect one here or from Import.")).toBeTruthy();
    cleanup();
    installFakeMonitoringApi({ transfer: { grafana: [grafana("g1", "Main", { dashboards_imported: 3 })] } }, fallback);
    open();
    expect(await screen.findByText("3 dashboards imported")).toBeTruthy();
    expect(screen.getByText("http://grafana.example.invalid:3000")).toBeTruthy();
    for (const b of ["Test Main", "Edit Main", "Remove Main"]) expect(screen.getByRole("button", { name: b })).toBeTruthy();
  });

  it("a saved token shows the keep hint and PATCH omits it", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ transfer: { grafana: [grafana("g1", "Main", { auth: bearer })] } }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Edit Main" }));
    const dialog = screen.getByRole("dialog", { name: "Edit Main" });
    const token = within(dialog).getByLabelText("Token") as HTMLInputElement;
    expect(token.value).toBe("");
    expect(token.type).toBe("password");
    expect(token.getAttribute("autocomplete")).toBe("off");
    expect(within(dialog).getByText("Saved. Leave empty to keep it.")).toBeTruthy();
    expect((within(dialog).getByLabelText("Sign-in") as HTMLSelectElement).value).toBe("bearer");
    await user.type(within(dialog).getByLabelText("Name"), "Main Grafana");
    await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const patch = api.requests.find((r) => r.method === "PATCH");
    expect(patch?.url).toBe("/api/monitoring/grafana/g1");
    expect(patch?.body).toEqual({ name: "Main Grafana" }); // only what changed: the address and the token are left alone
    expect(api.state.transfer.grafana[0].auth.has_token).toBe(true);
    // Back on the Edit button it came from.
    await frame();
    expect(document.activeElement).toBe(await screen.findByRole("button", { name: "Edit Main Grafana" }));
  });

  it("inside a cluster the sign-in is none and says why", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({}, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Connect a Grafana" }));
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    const reach = within(dialog).getByRole("radiogroup", { name: "Reach it" });
    expect(document.activeElement).toBe(within(reach).getByRole("radio", { name: "By its address" }));
    expect((within(dialog).getByLabelText("Address") as HTMLInputElement).placeholder).toBe("http://grafana.example:3000");
    await user.selectOptions(within(dialog).getByLabelText("Sign-in"), "bearer");
    await user.click(within(reach).getByRole("radio", { name: "Inside a cluster" }));
    expect(within(dialog).queryByLabelText("Sign-in")).toBeNull();
    expect(within(dialog).getByText("A Grafana reached through its cluster is read without a sign-in (anonymous access).")).toBeTruthy();
    expect(within(dialog).queryByLabelText("Token")).toBeNull();
    // The backend's words for what is missing.
    await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("Pick the cluster, namespace, service and port.");
    await user.selectOptions(await within(dialog).findByLabelText("Cluster"), "c1");
    expect((within(dialog).getByLabelText("Name") as HTMLInputElement).placeholder).toBe("Grafana · dev");
    await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(api.state.transfer.grafana).toHaveLength(1));
    const post = api.requests.find((r) => r.method === "POST" && r.url === "/api/monitoring/grafana");
    expect(post?.body).toEqual({ reach: "cluster", cluster_id: "c1", namespace: "monitoring", service: "grafana", port: "80", scheme: "http", auth: { type: "none" } });
  });

  it("test connection shows the version and count, or the words", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ transfer: { grafanaTests: { new: { ok: true, version: "12.1.0", message: null, dashboards: 23 } } } }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Connect a Grafana" }));
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("Use an http or https address with a host, like http://grafana.example:3000.");
    await user.type(within(dialog).getByLabelText("Address"), "http://grafana.example.invalid:3000");
    await user.selectOptions(within(dialog).getByLabelText("Sign-in"), "bearer");
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    expect(within(dialog).getByRole("alert").textContent).toBe("A service account token is needed.");
    await user.type(within(dialog).getByLabelText("Token"), TOKEN);
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    expect((await within(dialog).findByRole("status")).textContent).toBe("Connected · Grafana 12.1.0 · 23 dashboards");
    api.state.transfer.grafanaTests.new = { status: 502, detail: { code: "grafana", message: SIGN_IN, key: null, problems: [] } };
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(within(dialog).getByRole("status").textContent).toBe(SIGN_IN));
    api.state.transfer.grafanaTests.new = { ok: false, version: "12.1.0", message: SIGN_IN, dashboards: null };
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(within(dialog).getByRole("status").textContent).toBe(SIGN_IN));
    // Nothing was saved, and the token only ever went in a request body.
    expect(api.state.transfer.grafana).toHaveLength(0);
    expect(api.requests.every((r) => !r.url.includes(TOKEN))).toBe(true);
  });

  it("a row's Test says the version and count", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({
      transfer: { grafana: [grafana("g1", "Main")], grafanaTests: { g1: { ok: true, version: "13.3.0", message: null, dashboards: 1 } } },
    }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Test Main" }));
    expect(await screen.findByText("Connected · Grafana 13.3.0 · 1 dashboard")).toBeTruthy();
  });

  it("an edited address is never tested with the old settings", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ transfer: { grafana: [grafana("g1", "Main", { auth: bearer })] } }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Edit Main" }));
    const dialog = screen.getByRole("dialog", { name: "Edit Main" });
    const test = within(dialog).getByRole("button", { name: "Test connection" });
    // A rename leans on nothing new: the saved connection is tested.
    await user.type(within(dialog).getByLabelText("Name"), "Renamed");
    await user.click(test);
    expect(await within(dialog).findByText("Connected · Grafana 11.0.0 · 0 dashboards")).toBeTruthy();
    expect(api.requests.filter((r) => r.url === "/api/monitoring/grafana/g1/test")).toHaveLength(1);
    // A new address with the stored token: not tested, and says why.
    const address = within(dialog).getByLabelText("Address");
    await user.clear(address);
    await user.type(address, "http://other.example.invalid:3000");
    expect(within(dialog).queryByText(/^Connected/)).toBeNull();
    const why = "Type the token again to test these changes, or save them and use Test on its row.";
    expect(within(dialog).getByText(why)).toBeTruthy();
    expect(test.getAttribute("aria-disabled")).toBe("true");
    expect(document.getElementById(test.getAttribute("aria-describedby")!)?.textContent).toBe(why);
    await user.click(test);
    expect(api.requests.filter((r) => r.url.endsWith("/test"))).toHaveLength(1);
    // The token typed again: the form is tested as entered.
    await user.type(within(dialog).getByLabelText("Token"), TOKEN);
    expect(within(dialog).queryByText(why)).toBeNull();
    await user.click(test);
    expect(await within(dialog).findByText("Connected · Grafana 11.0.0 · 0 dashboards")).toBeTruthy();
    const sent = api.requests.filter((r) => r.url.startsWith("/api/monitoring/grafana/test"));
    expect(sent).toHaveLength(1);
    expect((sent[0].body as { url: string }).url).toBe("http://other.example.invalid:3000");
  });

  it("the words for a basic sign-in ask for the password", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({
      transfer: { grafana: [grafana("g1", "Main", { auth: { type: "basic", username: "viewer", has_password: true, has_token: false } })] },
    }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Edit Main" }));
    const dialog = screen.getByRole("dialog", { name: "Edit Main" });
    await user.type(within(dialog).getByLabelText("User name"), "2");
    expect(within(dialog).getByText("Type the password again to test these changes, or save them and use Test on its row.")).toBeTruthy();
  });

  it("a test answer that comes back after an edit is not shown", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({}, fallback);
    const real = globalThis.fetch;
    let release = () => {};
    vi.stubGlobal("fetch", async (url: RequestInfo | URL, init?: RequestInit) => {
      if (String(url).startsWith("/api/monitoring/grafana/test")) await new Promise<void>((r) => { release = r; });
      return real(url, init);
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect a Grafana" }));
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    const address = within(dialog).getByLabelText("Address");
    await user.type(address, "http://grafana.example.invalid:3000");
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    expect(within(dialog).getByRole("button", { name: "Testing…" })).toBeTruthy();
    await user.type(address, "1");
    await act(async () => release());
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Test connection" })).toBeTruthy());
    expect(within(dialog).queryByText(/^Connected/)).toBeNull();
  });

  it("a row's test answer is cleared once the connection is saved", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({
      transfer: { grafana: [grafana("g1", "Main")], grafanaTests: { g1: { ok: true, version: "13.3.0", message: null, dashboards: 1 } } },
    }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Test Main" }));
    expect(await screen.findByText("Connected · Grafana 13.3.0 · 1 dashboard")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Edit Main" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByText("Connected · Grafana 13.3.0 · 1 dashboard")).toBeNull();
  });

  it("an edit whose connection went away keeps the typed text, turns Save off, and Close works", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ transfer: { grafana: [grafana("g1", "Main")] } }, fallback);
    const { client } = open();
    await user.click(await screen.findByRole("button", { name: "Edit Main" }));
    const dialog = screen.getByRole("dialog", { name: "Edit Main" });
    await user.type(within(dialog).getByLabelText("Name"), "My new name");
    api.state.transfer.grafana = [];
    await act(async () => { await client.invalidateQueries({ queryKey: ["monitoring", "grafana"] }); });
    expect(await within(dialog).findByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((within(dialog).getByLabelText("Name") as HTMLInputElement).value).toBe("My new name");
    expect(within(dialog).getByRole("button", { name: "Save connection" }).getAttribute("aria-disabled")).toBe("true");
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await frame();
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Grafana connections" }));
  });

  it("removing a connection asks first and opens on Cancel", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ transfer: { grafana: [grafana("g1", "Main", { dashboards_imported: 2 })] } }, fallback);
    open();
    const remove = await screen.findByRole("button", { name: "Remove Main" });
    await user.click(remove);
    const ask = screen.getByRole("alertdialog", { name: "Remove the connection Main?" });
    expect(within(ask).getByText("Dashboards imported from it stay. To update them from their source later, pick their file.")).toBeTruthy();
    expect(document.activeElement).toBe(within(ask).getByRole("button", { name: "Cancel" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(remove);
    expect(api.state.transfer.grafana).toHaveLength(1);
    await user.click(remove);
    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(api.state.transfer.grafana).toHaveLength(0));
    expect(await screen.findByText("No Grafana connected. Connect one here or from Import.")).toBeTruthy();
    await frame();
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Grafana connections" }));
  });

  it("the token never shows after saving", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({}, fallback);
    const { client } = open();
    await user.click(await screen.findByRole("button", { name: "Connect a Grafana" }));
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    await user.type(within(dialog).getByLabelText("Address"), "http://grafana.example.invalid:3000");
    expect((within(dialog).getByLabelText("Name") as HTMLInputElement).placeholder).toBe("Grafana · grafana.example.invalid");
    await user.selectOptions(within(dialog).getByLabelText("Sign-in"), "bearer");
    await user.type(within(dialog).getByLabelText("Token"), TOKEN);
    await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(api.state.transfer.grafana).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const leaks = () => {
      expect(document.body.innerHTML).not.toContain(TOKEN);
      for (const input of document.querySelectorAll("input")) expect(input.value).not.toContain(TOKEN);
      const cached = JSON.stringify(client.getQueryCache().getAll().map((q) => [q.queryKey, q.state.data]));
      const mutations = JSON.stringify(client.getMutationCache().getAll().map((m) => [m.state.variables, m.state.data]));
      expect(cached).not.toContain(TOKEN);
      expect(mutations).not.toContain(TOKEN);
      expect(JSON.stringify({ ...localStorage })).not.toContain(TOKEN);
    };
    leaks();
    // Sent once, in the body of the create only.
    expect(api.requests.filter((r) => JSON.stringify(r.body ?? null).includes(TOKEN)).map((r) => `${r.method} ${r.url}`)).toEqual(["POST /api/monitoring/grafana"]);
    await user.click(await screen.findByRole("button", { name: /^Edit Grafana/ }));
    const edit = screen.getByRole("dialog", { name: /^Edit Grafana/ });
    expect((within(edit).getByLabelText("Token") as HTMLInputElement).value).toBe("");
    expect(within(edit).getByText("Saved. Leave empty to keep it.")).toBeTruthy();
    leaks();
  });

  it("an unsaved connection form holds the tab, and Esc asks before discarding it", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({}, fallback);
    const app = open();
    const connect = await screen.findByRole("button", { name: "Connect a Grafana" });
    await user.click(connect);
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    await user.type(within(dialog).getByLabelText("Address"), "http://grafana.example.invalid");
    await user.selectOptions(within(dialog).getByLabelText("Sign-in"), "bearer");
    await user.type(within(dialog).getByLabelText("Token"), TOKEN);
    // The mark holds the form's title only.
    expect([...(alertFormMarks.get("start0")?.values() ?? [])]).toEqual([{ title: "Connect a Grafana", page: "sources" }]);
    expect(JSON.stringify([...alertFormMarks.entries()].map(([k, v]) => [k, [...v.values()]]))).not.toContain(TOKEN);
    app.navigate({ page: "home" }, "push");
    expect(app.current().tabs[0].view).toEqual({ page: "sources" });
    const leave = screen.getByRole("alertdialog", { name: 'Leave "Connect a Grafana" with unsaved changes?' });
    await user.click(within(leave).getByRole("button", { name: "Stay" }));
    await frame();
    // Esc asks first; Keep editing keeps it, Discard closes it.
    within(dialog).getByLabelText("Address").focus();
    await user.keyboard("{Escape}");
    const discard = screen.getByRole("alertdialog", { name: "Discard this Grafana connection?" });
    await user.click(within(discard).getByRole("button", { name: "Keep editing" }));
    expect((within(dialog).getByLabelText("Token") as HTMLInputElement).value).toBe(TOKEN);
    within(dialog).getByLabelText("Address").focus();
    await user.keyboard("{Escape}");
    await user.click(within(screen.getByRole("alertdialog", { name: "Discard this Grafana connection?" })).getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(alertFormMarks.size).toBe(0);
    await frame();
    expect(document.activeElement).toBe(connect);
  });
});

// --- The dashboard checklist ------------------------------------------------------------------

function boards(n: number): GrafanaDashboardsOut {
  const items = Array.from({ length: n }, (_, i) => ({
    uid: `u${i + 1}`, title: `Board ${String(i + 1).padStart(2, "0")}`, folder: i < 20 ? "Team" : null, tags: [],
  }));
  if (n > 4) items[4] = { ...items[4], title: "Node exporter" };
  if (n > 21) items[21] = { ...items[21], folder: "Nodes" };
  return { items, truncated: false };
}

function Checklist({ load, defaultAll = false, initial = [] }: { load: () => Promise<GrafanaDashboardsOut>; defaultAll?: boolean; initial?: string[] }) {
  const [selected, setSelected] = useState<Set<string>>(new Set(initial));
  return <GrafanaDashboardList load={load} loadKey="k" selected={selected} onChange={setSelected} name="Main" defaultAll={defaultAll} />;
}

describe("Grafana dashboard checklist", () => {
  it("the checklist selects all, filters and moves by keys", async () => {
    const user = userEvent.setup();
    render(<Checklist load={async () => boards(25)} />);
    expect(screen.getByRole("status").textContent).toBe("Loading dashboards…");
    const group = await screen.findByRole("group", { name: "Dashboards in Main" });
    expect(within(group).getAllByRole("checkbox")).toHaveLength(25);
    expect(screen.getByText("0 selected")).toBeTruthy();
    // Labelled by the title, the folder after it.
    const node = within(group).getByRole("checkbox", { name: "Node exporter" });
    expect(node.getAttribute("aria-describedby")).toBeTruthy();
    expect(document.getElementById(node.getAttribute("aria-describedby")!)?.textContent).toBe("Team");
    await user.type(screen.getByLabelText("Filter dashboards"), "node");
    const shown = within(group).getAllByRole("checkbox");
    expect(shown.map((c) => c.getAttribute("aria-labelledby") && document.getElementById(c.getAttribute("aria-labelledby")!)?.textContent))
      .toEqual(["Node exporter", "Board 22"]);
    await user.click(screen.getByRole("button", { name: "Select all" }));
    expect(screen.getByText("2 selected")).toBeTruthy();
    await user.clear(screen.getByLabelText("Filter dashboards"));
    // One checkbox takes Tab; arrows move, Home/End jump, Space toggles.
    const all = within(group).getAllByRole("checkbox") as HTMLInputElement[];
    expect(all.filter((c) => c.tabIndex === 0)).toHaveLength(1);
    all[0].focus();
    await user.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(all[1]);
    expect(all[1].tabIndex).toBe(0);
    await user.keyboard(" ");
    expect(all[1].checked).toBe(true);
    expect(screen.getByText("3 selected")).toBeTruthy();
    await user.keyboard("{End}");
    expect(document.activeElement).toBe(all[24]);
    await user.keyboard("{ArrowUp}");
    expect(document.activeElement).toBe(all[23]);
    await user.keyboard("{Home}");
    expect(document.activeElement).toBe(all[0]);
    await user.click(screen.getByRole("button", { name: "Select none" }));
    expect(screen.getByText("0 selected")).toBeTruthy();
  });

  it("a short list has no filter; defaultAll starts with everything", async () => {
    render(<Checklist defaultAll load={async () => boards(4)} />);
    await screen.findByRole("group", { name: "Dashboards in Main" });
    expect(screen.queryByLabelText("Filter dashboards")).toBeNull();
    expect(await screen.findByText("4 selected")).toBeTruthy();
  });

  it("more than 100 picks none by default and stops at 100", async () => {
    const user = userEvent.setup();
    render(<Checklist defaultAll load={async () => ({ ...boards(120), truncated: true })} />);
    await screen.findByRole("group", { name: "Dashboards in Main" });
    expect(screen.getByText("Showing the first 5000 dashboards.")).toBeTruthy();
    expect(screen.getByText("Pick up to 100 dashboards at a time.")).toBeTruthy();
    expect(screen.getByText("0 selected")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Select all" }));
    expect(screen.getByText("100 selected")).toBeTruthy();
    const last = screen.getAllByRole("checkbox").at(-1) as HTMLInputElement;
    await user.click(last);
    expect(last.checked).toBe(false);
    expect(screen.getByText("100 selected")).toBeTruthy();
  });

  it("an empty Grafana says so", async () => {
    render(<Checklist load={async () => ({ items: [], truncated: false })} />);
    expect(await screen.findByText("This Grafana has no dashboards.")).toBeTruthy();
  });

  it("a failed load offers Try again", async () => {
    const user = userEvent.setup();
    let answer: (out: GrafanaDashboardsOut) => void = () => {};
    const load = vi.fn<() => Promise<GrafanaDashboardsOut>>()
      .mockRejectedValueOnce(new TransferRequestError(502, "grafana", SIGN_IN))
      .mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    render(<Checklist load={load} />);
    expect((await screen.findByRole("alert")).textContent).toContain(SIGN_IN);
    await user.click(screen.getByRole("button", { name: "Try again" }));
    // While it reloads the keyboard waits on the loading note, never on <body>.
    expect(document.activeElement).toBe(screen.getByText("Loading dashboards…"));
    await act(async () => answer(boards(3)));
    const group = await screen.findByRole("group", { name: "Dashboards in Main" });
    expect(load).toHaveBeenCalledTimes(2);
    expect(document.activeElement).toBe(within(group).getAllByRole("checkbox")[0]);
  });

  it("a changed loadKey aborts the previous load, and so does unmounting", async () => {
    const signals: AbortSignal[] = [];
    const load = vi.fn((signal: AbortSignal) => { signals.push(signal); return new Promise<GrafanaDashboardsOut>(() => {}); });
    function Keyed({ k }: { k: string }) {
      const [selected, setSelected] = useState<Set<string>>(new Set());
      return <GrafanaDashboardList load={load} loadKey={k} selected={selected} onChange={setSelected} name="Main" />;
    }
    const view = render(<Keyed k="a" />);
    view.rerender(<Keyed k="b" />);
    expect(signals.map((s) => s.aborted)).toEqual([true, false]);
    view.unmount();
    expect(signals[1].aborted).toBe(true);
  });

  it("toggling one box checks it and leaves the other rows alone", async () => {
    const user = userEvent.setup();
    render(<Checklist load={async () => boards(5)} />);
    const group = await screen.findByRole("group", { name: "Dashboards in Main" });
    const labels = within(group).getAllByRole("checkbox").map((c) => c.closest("label")!);
    const same = labels.map((l) => l.querySelector("span"));
    await user.click(within(group).getAllByRole("checkbox")[1]);
    // The other rows kept their elements (a memoised row is not rebuilt).
    expect(within(group).getAllByRole("checkbox").map((c) => c.closest("label")!.querySelector("span"))).toEqual(same);
    expect((within(group).getAllByRole("checkbox")[1] as HTMLInputElement).checked).toBe(true);
  });

  it("a new loadKey keeps the keyboard in the list while it reloads", async () => {
    let answer: (out: GrafanaDashboardsOut) => void = () => {};
    const load = vi.fn<() => Promise<GrafanaDashboardsOut>>()
      .mockResolvedValueOnce(boards(3))
      .mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    function Keyed({ k }: { k: string }) {
      const [selected, setSelected] = useState<Set<string>>(new Set());
      return <GrafanaDashboardList load={load} loadKey={k} selected={selected} onChange={setSelected} name="Main" />;
    }
    const view = render(<Keyed k="a" />);
    const group = await screen.findByRole("group", { name: "Dashboards in Main" });
    act(() => within(group).getAllByRole("checkbox")[1].focus());
    view.rerender(<Keyed k="b" />);
    expect(document.activeElement).toBe(screen.getByText("Loading dashboards…"));
    await act(async () => answer(boards(2)));
    const again = await screen.findByRole("group", { name: "Dashboards in Main" });
    expect(document.activeElement).toBe(within(again).getAllByRole("checkbox")[0]);
  });

  it("a reload whose kept filter matches nothing keeps the keyboard on the filter", async () => {
    const user = userEvent.setup();
    let answer: (out: GrafanaDashboardsOut) => void = () => {};
    const load = vi.fn<() => Promise<GrafanaDashboardsOut>>()
      .mockResolvedValueOnce(boards(12))
      .mockImplementationOnce(() => new Promise((r) => { answer = r; }))
      .mockResolvedValueOnce(boards(4));
    function Keyed({ k }: { k: string }) {
      const [selected, setSelected] = useState<Set<string>>(new Set());
      return <GrafanaDashboardList load={load} loadKey={k} selected={selected} onChange={setSelected} name="Main" />;
    }
    const view = render(<Keyed k="a" />);
    await screen.findByRole("group", { name: "Dashboards in Main" });
    await user.type(screen.getByLabelText("Filter dashboards"), "Board 0");
    view.rerender(<Keyed k="b" />);
    expect(document.activeElement).toBe(screen.getByText("Loading dashboards…"));
    // The new list has twelve boards, none named "Board 0…" past the ninth: rename them all.
    await act(async () => answer({ ...boards(12), items: boards(12).items.map((d) => ({ ...d, title: `Other ${d.uid}` })) }));
    expect(await screen.findByText("No dashboard matches. Try other words.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Filter dashboards"));
    expect(document.activeElement).not.toBe(document.body);
    // A reload too short for a filter shows every dashboard: the kept filter no longer applies.
    view.rerender(<Keyed k="c" />);
    const group = await screen.findByRole("group", { name: "Dashboards in Main" });
    expect(screen.queryByLabelText("Filter dashboards")).toBeNull();
    expect(within(group).getAllByRole("checkbox")).toHaveLength(4);
    expect(document.activeElement).toBe(within(group).getAllByRole("checkbox")[0]);
  });

  it("a filter that matches nothing says so", async () => {
    const user = userEvent.setup();
    render(<Checklist load={async () => boards(12)} />);
    await screen.findByRole("group", { name: "Dashboards in Main" });
    await user.type(screen.getByLabelText("Filter dashboards"), "zzz");
    expect(screen.getByText("No dashboard matches. Try other words.")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Dashboards in Main" })).toBeNull();
  });
});

describe("Grafana connections, words", () => {
  it("removing a connection with nothing imported says so", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({ transfer: { grafana: [grafana("g1", "Main", { dashboards_imported: 0 })] } }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Remove Main" }));
    const ask = screen.getByRole("alertdialog", { name: "Remove the connection Main?" });
    expect(within(ask).getByText("No dashboards were imported from it.")).toBeTruthy();
    expect(within(ask).queryByText(/Dashboards imported from it stay/)).toBeNull();
  });
  it("in-cluster Grafana fields start filled", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({}, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Connect a Grafana" }));
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    await user.click(within(dialog).getByRole("radio", { name: "Inside a cluster" }));
    const field = (name: string) => within(dialog).getByLabelText(name) as HTMLInputElement;
    expect([field("Namespace").value, field("Service").value, field("Port").value]).toEqual(["monitoring", "grafana", "80"]);
  });

  it("Test names the empty field", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({}, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Connect a Grafana" }));
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    await user.click(within(dialog).getByRole("radio", { name: "Inside a cluster" }));
    await user.selectOptions(await within(dialog).findByLabelText("Cluster"), "c1");
    for (const [label, word] of [["Namespace", "namespace"], ["Service", "service"], ["Port", "port"]] as const) {
      const input = within(dialog).getByLabelText(label) as HTMLInputElement;
      const was = input.value;
      await user.clear(input);
      await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
      expect(within(dialog).getByRole("alert").textContent).toBe(`Enter the ${word}.`);
      expect(document.activeElement).toBe(input);
      await user.type(input, was);
      expect(within(dialog).queryByRole("alert")).toBeNull();
    }
    expect(api.requests.some((r) => r.url === "/api/monitoring/grafana/test")).toBe(false);
  });

  it("a second connection to one Grafana is noted", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ transfer: { grafanaTests: { new: { ok: true, version: "12.1.0", message: null, dashboards: 2, same_as: "Main" } } } }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Connect a Grafana" }));
    const dialog = screen.getByRole("dialog", { name: "Connect a Grafana" });
    await user.type(within(dialog).getByLabelText("Address"), "http://grafana.example.invalid:3000");
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    expect(await within(dialog).findByText("Connected · Grafana 12.1.0 · 2 dashboards")).toBeTruthy();
    expect(within(dialog).getByText("Main already connects to this Grafana.")).toBeTruthy();
    // Saving is still allowed, and a change takes the note away with the result.
    await user.type(within(dialog).getByLabelText("Name"), "Second");
    expect(within(dialog).queryByText("Main already connects to this Grafana.")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(api.state.transfer.grafana).toHaveLength(1));
  });

  it("connection labels name the cluster once", () => {
    const inCluster = grafana("g", "Grafana · dev", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "grafana", port: "80" });
    expect(connectionLabel(inCluster)).toBe("Grafana · dev · monitoring/grafana:80");
    expect(connectionLabel(grafana("g", "Main"))).toBe("Main · http://grafana.example.invalid:3000");
  });

  it("removing a connection names the other that reaches the same Grafana", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({ transfer: { grafana: [grafana("g1", "Main", { dashboards_imported: 2, same_as: "Lab" })] } }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Remove Main" }));
    const ask = screen.getByRole("alertdialog", { name: "Remove the connection Main?" });
    expect(within(ask).getByText("Dashboards imported from it can update from Lab instead.")).toBeTruthy();
    expect(within(ask).queryByText(/pick their file/)).toBeNull();
  });

  it("testing an edit tells the server which connection it is", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({
      transfer: { grafana: [grafana("g1", "Ops", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "grafana", port: "80" })] },
    }, fallback);
    open();
    await user.click(await screen.findByRole("button", { name: "Edit Ops" }));
    const dialog = screen.getByRole("dialog", { name: "Edit Ops" });
    await user.click(within(dialog).getByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(api.requests.some((r) => r.url.startsWith("/api/monitoring/grafana/test"))).toBe(true));
    expect(api.requests.find((r) => r.url.startsWith("/api/monitoring/grafana/test"))?.url).toBe("/api/monitoring/grafana/test?editing=g1");
  });

  it("a row names the cluster once", async () => {
    installFakeMonitoringApi({
      transfer: {
        grafana: [
          grafana("g1", "Grafana · dev", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "grafana", port: "80" }),
          grafana("g2", "Ops", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "grafana", port: "3000" }),
        ],
      },
    }, fallback);
    open();
    expect(await screen.findByText("monitoring/grafana:80")).toBeTruthy();
    expect(screen.getByText("dev · monitoring/grafana:3000")).toBeTruthy();
  });

});
