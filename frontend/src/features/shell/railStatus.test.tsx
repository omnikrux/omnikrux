import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { bothRunning } from "../../test/hubApps";
import { Rail } from "./Rail";
import { TopBar } from "../chrome/TopBar";
import type { Across, AttentionItem } from "../today/today";

afterEach(() => { cleanup(); localStorage.clear(); });

const item = (id: string, severity: AttentionItem["severity"]): AttentionItem => ({ id, severity, label: "x", title: id, detail: null, link: "#/x", at: null });
const answer = (id: string, state: Across<AttentionItem>["apps"][number]["state"], items: AttentionItem[] = [], partial: { name: string; why: string | null }[] = []) => ({ id, title: id, state, why: null, partial, items });

function renderRail(apps: Across<AttentionItem>["apps"] | undefined, narrow = false) {
  window.matchMedia = ((q: string) => ({ matches: narrow && q.includes("720"), addEventListener() {}, removeEventListener() {} })) as never;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  if (apps) client.setQueryData(["hub", "across", "attention"], { read_at: "", apps });
  return render(<QueryClientProvider client={client}><Rail app="today" apps={bothRunning().apps} onSelect={() => {}} assistant /></QueryClientProvider>);
}

it("puts a red dot with the count on an app with critical findings, and says it in the name", () => {
  renderRail([answer("kubernetes", "answered", [item("a", "critical"), item("b", "critical"), item("c", "warning")])]);
  const k = screen.getByRole("button", { name: "Kubernetes, 2 critical, 1 warning" });
  expect(k.querySelector("[data-tone=critical]")).toBeTruthy();
});

it("an app with only warnings gets an amber dot; a clean app and the setup item get none", () => {
  renderRail([answer("kubernetes", "answered", [item("a", "warning")]), answer("monitoring", "answered", [item("setup", "info")])]);
  expect(screen.getByRole("button", { name: "Kubernetes, 1 warning" }).querySelector("[data-tone=warning]")).toBeTruthy();
  const m = screen.getByRole("button", { name: "Monitoring" });
  expect(m.querySelector("[data-testid=app-warn-dot]")).toBeNull();
});

it("an app that could not be read gets a hollow grey dot, never no dot", () => {
  renderRail([answer("kubernetes", "not_answered"), answer("monitoring", "failed")]);
  for (const name of ["Kubernetes", "Monitoring"]) {
    const b = screen.getByRole("button", { name: `${name}, could not be read` });
    expect(b.querySelector("[data-tone=unread]")).toBeTruthy();
  }
});

it("a partly read app with nothing found says so with the grey dot", () => {
  renderRail([answer("kubernetes", "answered", [], [{ name: "kind-dev", why: null }])]);
  expect(screen.getByRole("button", { name: "Kubernetes, partly read" }).querySelector("[data-tone=unread]")).toBeTruthy();
});

it("draws no dots before the answer arrives or when it never does", () => {
  renderRail(undefined);
  expect(screen.queryAllByTestId("app-warn-dot")).toHaveLength(0);
});

it("a Viewer sees dots only for the apps the hub lists for them", () => {
  // The hub answers only for apps the person may open; an app they cannot open is not in the rail either.
  renderRail([answer("kubernetes", "answered", [item("a", "critical")]), answer("secops", "answered", [item("a", "critical")])]);
  expect(screen.queryByRole("button", { name: /^Security/ })).toBeNull();
  expect(screen.getAllByTestId("app-warn-dot")).toHaveLength(1);
});

it("with names shown, the count sits beside the name", () => {
  localStorage.setItem("omnikrux.rail.names", "1");
  renderRail([answer("kubernetes", "answered", [item("a", "critical"), item("b", "warning")])]);
  expect(within(screen.getByRole("button", { name: /^Kubernetes/ })).getByText("2")).toBeTruthy();
});

it("on a phone Alerts shows Monitoring's count, the sheet has a handle and lists the assistant, and choosing closes it", () => {
  renderRail([answer("monitoring", "answered", [item("a", "critical"), item("b", "warning"), item("c", "warning")])], true);
  expect(screen.getByRole("button", { name: "Alerts, 3" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "More" }));
  const sheet = screen.getByRole("group", { name: "More apps" });
  expect(sheet.querySelector("i[aria-hidden=true]")).toBeTruthy();
  const seen: string[] = [];
  window.addEventListener("omnikrux:assistant", (e) => seen.push((e as CustomEvent).detail));
  fireEvent.click(within(sheet).getByRole("button", { name: "Assistant" }));
  expect(seen).toEqual(["open"]);
  expect(screen.queryByRole("group", { name: "More apps" })).toBeNull();
});

it("the top bar shows where you are after the app name, and lists chips that do not fit behind +N", () => {
  const cluster = (n: number) => ({ cluster: { id: `c${n}`, name: `cluster-${n}`, provider: "kind" }, state: "ready", failing: n === 2 ? 3 : 0 }) as never;
  render(<TopBar appName="Kubernetes" crumb="Pods · cluster-1" clusters={[cluster(1), cluster(2), cluster(3), cluster(4), cluster(5), cluster(6)]} />);
  expect(screen.getByText("Pods · cluster-1")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "+2" }));
  expect(screen.getByRole("menu", { name: "More clusters in view" })).toBeTruthy();
});
