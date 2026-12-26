import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ChangeTimeline } from "./ChangeTimeline";
import { ChangesView } from "./ChangesView";
import { NAMES_FOR_AUDITORS, NOTHING_WATCHED, dateTime, timeWords, type Change, type Watched } from "./words";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState(null, "", "/"); });

const mins = (n: number) => new Date(Date.now() - n * 60_000).toISOString();
const since = mins(24 * 60);
const change = (over: Partial<Change> = {}): Change => ({
  id: "s1", source: "seen", at: mins(10), after: null, action: "changed", place: { kind: "cluster", id: "c1", name: "prod-eu" },
  kind: "Deployment", namespace: "shop", name: "web", by: null, what: [{ field: "image of web", before: "web:1.4", after: "web:1.5" }], record: null, ...over,
});
const watched = (over: Partial<Watched> = {}): Watched => ({ kind: "cluster", id: "c1", name: "prod-eu", state: "watching", why: null, blind: [], first: mins(9000), gaps: [], ...over });
const reply = (over: object = {}) => ({ changes: [], next_before: null, places: [watched()], audit: "included", keep_days: 90, ...over });

function show(node: React.ReactNode, answer: (url: string) => unknown, status = 200) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", (url: string) => {
    calls.push(url);
    return Promise.resolve(new Response(JSON.stringify(answer(url)), { status, headers: { "content-type": "application/json" } }));
  });
  render(<QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>);
  return calls;
}
const list = (answer: object) => show(<ChangeTimeline since={since} />, () => reply(answer));

describe("the change timeline", () => {
  it("says what changed in one sentence, where, when and by whom", async () => {
    const c = change({ by: "kubectl" });
    list({ changes: [c] });
    expect(await screen.findByText("Deployment web in shop: image of web went from web:1.4 to web:1.5")).toBeTruthy();
    expect(screen.getByText("prod-eu")).toBeTruthy();
    expect(screen.getByText(timeWords(c))).toBeTruthy();
    expect(screen.getByText("Outside OmniKrux, with kubectl")).toBeTruthy();
  });

  it("keeps the person for a change made through OmniKrux", async () => {
    const record = { id: 5, actor: "Ann (password)", action: "scale", app: "kubernetes", kind: "deployments.apps", name: "web", outcome: "succeeded", details: null };
    list({ changes: [change({ source: "omnikrux", record: record as never, what: [] })] });
    expect(await screen.findByText(/Scaled .*web/)).toBeTruthy();
    expect(screen.getByText("Ann (password), through OmniKrux")).toBeTruthy();
  });

  it("folds more than 3 fields behind Show all", async () => {
    list({ changes: [change({ what: ["a", "b", "c", "d"].map((field) => ({ field, before: "1", after: "2" })) })] });
    const button = await screen.findByRole("button", { name: "Show all 4" });
    expect(screen.queryByText("d went from 1 to 2")).toBeNull();
    fireEvent.click(button);
    expect(screen.getByText("d went from 1 to 2")).toBeTruthy();
    expect(button.getAttribute("aria-expanded")).toBe("true");
  });

  it("gives a range for a time that is only a range", async () => {
    const c = change({ after: mins(20) });
    list({ changes: [c] });
    expect(await screen.findByText(timeWords(c))).toBeTruthy();
    expect(timeWords(c)).toMatch(/^between .+ and \d\d:\d\d$/);
  });

  it("puts the gaps, the first watched moment and what cannot be watched in the list", async () => {
    const gap = { from: mins(60), to: mins(50), why: "The cluster did not answer." };
    const first = mins(120);
    list({ changes: [change()], places: [watched({ first, gaps: [gap], blind: ["Secrets", "Routes"] })] });
    expect(await screen.findByText(/^OmniKrux did not see prod-eu from .+ to /)).toBeTruthy();
    expect(screen.getByText("The cluster did not answer.")).toBeTruthy();
    expect(screen.getByText(`Watching prod-eu since ${dateTime(first)}. Earlier changes are not known.`)).toBeTruthy();
    expect(screen.getByText("In prod-eu, OmniKrux could not read these for some or all of this time: Secrets, Routes.")).toBeTruthy();
    const rows = screen.getAllByRole("listitem").map((li) => li.textContent ?? "");
    expect(rows.findIndex((t) => t.startsWith("Deployment"))).toBeLessThan(rows.findIndex((t) => t.startsWith("OmniKrux did not see")));
    expect(rows.findIndex((t) => t.startsWith("OmniKrux did not see"))).toBeLessThan(rows.findIndex((t) => t.startsWith("Watching")));
  });

  it("says no change only when every place was watched the whole time", async () => {
    list({});
    expect(await screen.findByText("No change seen in this time.")).toBeTruthy();
  });

  it("names the places it cannot tell about", async () => {
    list({ places: [watched(), watched({ id: "c2", name: "staging", gaps: [{ from: mins(60), to: mins(50), why: null }] })] });
    expect(await screen.findByText("No change seen, but OmniKrux cannot tell for all of this time about staging.")).toBeTruthy();
    expect(screen.queryByText("No change seen in this time.")).toBeNull();
  });

  it("does not call a place quiet when some of it could not be read", async () => {
    list({ places: [watched({ blind: ["Secrets"] })] });
    expect(await screen.findByText("No change seen, but OmniKrux cannot tell for all of this time about prod-eu.")).toBeTruthy();
  });

  it("never says it watches a cluster that nothing has reported on", async () => {
    const why = "The Kubernetes app has not reported on this cluster yet.";
    list({ places: [watched({ state: "not_watching", why, first: mins(0) })] });
    expect(await screen.findByText(`prod-eu: ${why}`)).toBeTruthy();
    expect(screen.queryByText(/^Watching prod-eu since/)).toBeNull();
  });

  it("never says it watches a place that was unseen from the start", async () => {
    const first = mins(120);
    list({ places: [watched({ first, gaps: [{ from: first, to: mins(50), why: null }] })] });
    expect(await screen.findByText(`Nothing is known about prod-eu before ${dateTime(first)}.`)).toBeTruthy();
    expect(screen.queryByText(/^Watching prod-eu since/)).toBeNull();
  });

  it("says a place was removed and does not call it quiet", async () => {
    const why = "It was removed from OmniKrux.";
    list({ places: [watched({ state: "not_watching", why })] });
    expect(await screen.findByText(`prod-eu: ${why}`)).toBeTruthy();
    expect(screen.getByText("No change seen, but OmniKrux cannot tell for all of this time about prod-eu.")).toBeTruthy();
  });

  it("with no places says what gets watched", async () => {
    list({ places: [] });
    expect(await screen.findByText(NOTHING_WATCHED)).toBeTruthy();
    expect(screen.queryByText(/No change seen/)).toBeNull();
  });

  it("tells a person who is no Auditor why names are missing", async () => {
    list({ audit: "not_allowed" });
    expect(await screen.findByText(NAMES_FOR_AUDITORS)).toBeTruthy();
  });

  it("does not call a cluster change outside OmniKrux for a person who cannot tell", async () => {
    list({ audit: "not_allowed", changes: [change({ by: "kubectl" })] });
    expect(await screen.findByText("With kubectl")).toBeTruthy();
    expect(screen.queryByText(/Outside OmniKrux/)).toBeNull();
  });

  it("says it is loading, then what went wrong with a way to try again", async () => {
    const calls = show(<ChangeTimeline since={since} />, () => ({ detail: "The store is busy." }), 500);
    expect(screen.getByText("Loading changes…")).toBeTruthy();
    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await vi.waitFor(() => expect(calls.length).toBe(2));
  });
});

describe("the What changed page", () => {
  it("asks for the last day, then the next page with More", async () => {
    const calls = show(<ChangesView />, (url) => url.includes("before=") ? reply({ changes: [change({ id: "s2", name: "api" })] }) : reply({ changes: [change()], next_before: "n1" }));
    fireEvent.click(await screen.findByRole("button", { name: "More" }));
    expect(await screen.findByText(/Deployment api in shop/)).toBeTruthy();
    expect(calls.some((u) => u.includes("before=n1"))).toBe(true);
    expect(screen.getByRole("heading", { name: "What changed" })).toBeTruthy();
  });

  it("moves the last hour along with every read", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      history.replaceState(null, "", "/#/changes?range=hour");
      const calls = show(<ChangesView />, () => reply());
      await screen.findByRole("option", { name: "prod-eu" });
      const asked = () => calls.filter((u) => u.includes("limit=50")).map((u) => Date.parse(new URL(u, "http://x").searchParams.get("since")!));
      const first = asked()[0];
      await vi.advanceTimersByTimeAsync(61_000);
      await vi.waitFor(() => expect(asked().at(-1)! - first).toBeGreaterThanOrEqual(60_000));
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the filters in the address", async () => {
    const calls = show(<ChangesView />, () => reply());
    await screen.findByRole("option", { name: "prod-eu" });
    fireEvent.change(screen.getByLabelText("Place"), { target: { value: "c1" } });
    fireEvent.change(screen.getByLabelText("Time"), { target: { value: "week" } });
    expect(location.hash).toBe("#/changes?range=week&place=c1");
    await vi.waitFor(() => expect(calls.some((u) => u.includes("place=c1") && u.includes("limit=50"))).toBe(true));
  });

  it("reads an own range from the address and refuses one that ends before it starts", async () => {
    history.replaceState(null, "", "/#/changes?since=2026-12-01T10:00:00.000Z&until=2026-12-01T11:00:00.000Z");
    const calls = show(<ChangesView />, () => reply());
    expect(calls[0]).toContain("until=2026-12-01T11");
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-11-01T00:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    expect(screen.getByRole("alert").textContent).toBe("Choose a start that is before the end.");
  });
});
