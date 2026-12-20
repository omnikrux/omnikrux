import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Across } from "./Across";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const app = (id: string, title: string, state: string, items: object[] = []) => ({ id, title, state, why: null, partial: [], items });
function show(answer: unknown, status = 200) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(answer), { status, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetchMock);
  render(<QueryClientProvider client={new QueryClient()}><Across from="kubernetes" object={{ kind: "workload", cluster: "c1", namespace: "shop", name: "web", workload_kind: "Pod" }} /></QueryClientProvider>);
  return fetchMock;
}

describe("Across", () => {
  it("lists what the other apps answered with a link each, and names the apps that did not answer", async () => {
    const f = show({ read_at: "x", apps: [
      app("monitoring", "Monitoring", "answered", [{ id: "a", title: "High CPU", detail: null, link: "#/monitoring/alerts/r1", severity: "warning", group: "Alerts firing" }]),
      app("calendar", "Calendar", "not_answered"),
    ] });
    expect((await screen.findByRole("link", { name: /High CPU/ })).getAttribute("href")).toBe("#/monitoring/alerts/r1");
    expect(screen.getByText("Alerts firing")).toBeTruthy();
    expect(screen.getByText(/Calendar did not answer/)).toBeTruthy();
    expect(String(f.mock.calls[0]).includes("from=kubernetes")).toBe(true);
  });

  it("shows nothing when every app answered and has nothing, and never says nothing is related", async () => {
    const f = show({ read_at: "x", apps: [app("monitoring", "Monitoring", "answered")] });
    await vi.waitFor(() => expect(f).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/Across OmniKrux/)).toBeNull();
  });

  it("says the other apps could not be asked when the hub fails", async () => {
    show({ error: "x" }, 500);
    expect(await screen.findByText(/could not be asked just now/)).toBeTruthy();
  });

  it("shows the first five of a long group and the rest on request", async () => {
    const items = Array.from({ length: 8 }, (_, i) => ({ id: `i${i}`, title: `Finding ${i}`, detail: null, link: `#/x/${i}`, severity: null, group: "Findings" }));
    show({ read_at: "x", apps: [app("secops", "Security", "answered", items)] });
    expect((await screen.findAllByRole("link")).length).toBe(5);
    fireEvent.click(screen.getByRole("button", { name: "Show 3 more" }));
    expect(screen.getAllByRole("link").length).toBe(8);
  });
});
