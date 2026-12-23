import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Plan } from "../api/types";
import { ActionDialog } from "../features/actions/ActionDialog";
import { WhyPrepared } from "./WhyPrepared";

afterEach(cleanup);

const NOW = Date.parse("2026-12-18T12:00:00Z");
const SOURCES = [
  { name: "Deployment web", read_at: "2026-12-18T11:58:00Z" },
  { name: "Pod logs", read_at: "2026-12-18T11:59:30Z" },
];

describe("WhyPrepared", () => {
  it("says why, what was read and when", () => {
    render(<WhyPrepared why={["Two pods restart on out of memory."]} sources={SOURCES} changed={false} now={NOW} />);
    const why = screen.getByRole("region", { name: "Why the OmniKrux assistant prepared it" });
    expect(why.textContent).toContain("Two pods restart on out of memory.");
    expect(why.textContent).toContain("Read from Deployment web 2 min ago, Pod logs just now");
    expect(why.querySelector("time")?.getAttribute("dateTime")).toBe(SOURCES[0].read_at);
    expect(why.textContent).not.toContain("changed since");
  });

  it("warns when the plan made now differs from the one prepared", () => {
    render(<WhyPrepared why={[]} sources={[]} changed now={NOW} />);
    expect(screen.getByText(/This changed since it was prepared/)).toBeTruthy();
    expect(screen.queryByText(/Read from/)).toBeNull();
  });

  it("fills the review sheet's origin slot", () => {
    const plan: Plan = {
      plan_id: "p1",
      action: "scale",
      target: { cluster_id: "c1", kind_key: "deployments.apps", namespace: "demo", name: "web" },
      kind: "Deployment",
      cluster: { id: "c1", name: "kind-dev", provider: "kind", environment: "development" },
      title: "Scale web to 5",
      summary: [],
      warnings: [],
      blocked: [],
      diff: null,
      confirm_text: null,
      apply_label: "Scale",
      expires_at: "2026-12-18T12:05:00Z",
      origin: { assistant_proposal: "prop-1" },
    };
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ActionDialog plan={plan} onDone={vi.fn()} onReview={vi.fn()} origin={<WhyPrepared why={["Load is up."]} sources={[]} changed={false} />} />
      </QueryClientProvider>,
    );
    expect(within(screen.getByRole("dialog")).getByRole("region", { name: "Why the OmniKrux assistant prepared it" }).textContent).toContain("Load is up.");
  });
});
