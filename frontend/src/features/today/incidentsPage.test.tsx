import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { grantsFixture } from "../../test/grants";
import { IncidentsPage } from "./IncidentsPage";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const mins = (n: number) => new Date(Date.now() - n * 60_000).toISOString();
const line = (over: object) => ({ id: "a", title: "Checkout is slow", severity: "critical", state: "nobody", since: mins(30), until: null, who: null, what: null, ...over });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function show(answer: unknown, grants: { app: string; role: string; scope: null }[] = [], fail = false) {
  grantsFixture.current = grants as never;
  vi.stubGlobal("fetch", () => fail ? Promise.reject(new Error("down")) : Promise.resolve(json(answer)));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><IncidentsPage /></QueryClientProvider>);
  return client;
}
const answer = (state: string, items: unknown[] = []) => ({ read_at: mins(0), state, items });

describe("the page for everybody", () => {
  it("says who may read it and that none are open", async () => {
    show(answer("answered"));
    expect(screen.getByRole("heading", { name: "What is going on" })).toBeTruthy();
    expect(screen.getByText("Everybody with an account can read this page.")).toBeTruthy();
    expect(await screen.findByText("No open incidents.")).toBeTruthy();
    expect(screen.queryByText("Closed lately")).toBeNull();
    expect(screen.queryByText(/Everything works/)).toBeNull();
  });

  it("loading", () => {
    show(answer("answered"));
    expect(screen.getByText("Asking Monitoring…")).toBeTruthy();
  });

  it("lists open incidents first, then fixed lately with when, who and how it ended, as text", async () => {
    show(answer("answered", [
      line({ title: "Fixed <i>thing</i>", state: "fixed", since: mins(300), until: mins(200), who: "Ann Lee", what: "Restarted the <b>queue</b>" }),
      line({ state: "taken", who: "Gus Hale" }),
    ]));
    expect(await screen.findByText(/Gus Hale is on it, critical/)).toBeTruthy();
    expect(screen.getByText("Closed lately")).toBeTruthy();
    expect(screen.getByText(/handled by Ann Lee/)).toBeTruthy();
    expect(screen.getByText(/Restarted the <b>queue<\/b>/)).toBeTruthy();
    expect(screen.getByText("Fixed <i>thing</i>")).toBeTruthy();
    expect(document.querySelector("b > b, i")).toBeNull();
  });

  it("links titles to Monitoring only for a person who may read it", async () => {
    show(answer("answered", [line({})]), []);
    await screen.findByText("Checkout is slow");
    expect(screen.queryByRole("link", { name: "Checkout is slow" })).toBeNull();
    cleanup();
    show(answer("answered", [line({})]), [{ app: "monitoring", role: "viewer", scope: null }]);
    expect((await screen.findByRole("link", { name: "Checkout is slow" })).getAttribute("href")).toBe("#/monitoring/incidents/a");
  });

  it("off, not installed and not answered each say so, and not answered never reads as none", async () => {
    show(answer("off"));
    expect(await screen.findByText("An admin turned this page off.")).toBeTruthy();
    cleanup();
    show(answer("not_installed"));
    expect(await screen.findByText("Monitoring is not installed, so there are no incidents here.")).toBeTruthy();
    cleanup();
    show(answer("not_answered"));
    expect(await screen.findByText("Monitoring did not answer, so open incidents are not known now.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByText("No open incidents.")).toBeNull();
  });

  it("a failed first read says so with Try again; a failed refresh keeps the data and says how old it is", async () => {
    show(null, [], true);
    expect(await screen.findByText(/did not answer, so incidents are not known/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    cleanup();
    const client = show(answer("answered", [line({})]));
    await screen.findByText("Checkout is slow");
    vi.stubGlobal("fetch", () => Promise.reject(new Error("down")));
    await client.refetchQueries({ queryKey: ["hub", "incidents"] });
    expect(await screen.findByText(/Couldn't refresh: showing what was read/)).toBeTruthy();
    expect(screen.getByText("Checkout is slow")).toBeTruthy();
  });
});
