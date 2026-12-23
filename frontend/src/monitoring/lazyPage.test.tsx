import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { Component, type ReactNode, Suspense } from "react";
import { lazyPage, type MonitoringPageProps } from "./MonitoringApp";

const props = {} as MonitoringPageProps;

class Catch extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? <p>failed</p> : this.props.children; }
}

describe("lazyPage", () => {
  it("a page whose first load failed loads on a later try", async () => {
    let calls = 0;
    const Page = lazyPage(() => (++calls === 1 ? Promise.reject(new Error("chunk")) : Promise.resolve({ default: () => <p>the page</p> })) as never);
    const mount = () => render(<Catch><Suspense fallback="…"><Page {...props} /></Suspense></Catch>);
    let view = mount();
    // React may retry by itself or show the failure; either way a fresh mount must reach the page.
    await waitFor(() => expect(calls).toBeGreaterThan(0));
    if (!screen.queryByText("the page")) {
      await waitFor(() => expect(screen.queryByText("failed") ?? screen.queryByText("the page")).toBeTruthy());
      if (screen.queryByText("failed")) { view.unmount(); view = mount(); }
    }
    expect(await screen.findByText("the page")).toBeTruthy();
    expect(calls).toBe(2);
    view.unmount();
  });
});
