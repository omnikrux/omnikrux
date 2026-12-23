import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { Component, type ReactNode, Suspense } from "react";
import { runRetryLoads } from "../features/shell/retries";
import { lazyPage, type MonitoringPageProps } from "./MonitoringApp";

const props = {} as MonitoringPageProps;

/** Stands in for the shell's boundary: the failure stays until Try again forgets it and clears it. */
class Catch extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed
      ? <button onClick={() => { runRetryLoads(); this.setState({ failed: false }); }}>Try again</button>
      : this.props.children;
  }
}

afterEach(cleanup);

describe("lazyPage", () => {
  it("a load that always fails is asked for once and the failure is shown", async () => {
    const load = vi.fn(() => Promise.reject(new Error("chunk")));
    const Page = lazyPage(load as never);
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<Catch><Suspense fallback="…"><Page {...props} /></Suspense></Catch>);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
    await new Promise((r) => setTimeout(r, 200));
    expect(load).toHaveBeenCalledTimes(1);
    log.mockRestore();
  });

  it("Try again asks once more and the page shows", async () => {
    let up = false;
    const load = vi.fn(() => (up ? Promise.resolve({ default: () => <p>the page</p> }) : Promise.reject(new Error("chunk"))));
    const Page = lazyPage(load as never);
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<Catch><Suspense fallback="…"><Page {...props} /></Suspense></Catch>);
    const retry = await screen.findByRole("button", { name: "Try again" });
    up = true;
    retry.click();
    expect(await screen.findByText("the page")).toBeTruthy();
    expect(load).toHaveBeenCalledTimes(2);
    log.mockRestore();
  });
});
