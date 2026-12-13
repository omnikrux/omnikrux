import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ComplianceApp from "./ComplianceApp";

const library = {
  frameworks: {
    iso27001: { title: "ISO/IEC 27001:2022 Annex A", items: { "5.1": "Security policies", "8.13": "Backups taken and tested" } },
    soc2: { title: "SOC 2 Trust Services Criteria", categories: { security: "Security", availability: "Availability" },
      items: { "CC6.1": { category: "security", title: "Logical access protected" }, "A1.2": { category: "availability", title: "Recovery infrastructure" } } },
  },
  areas: { GOV: "Governance", OPS: "Operations" },
  controls: [
    { id: "GOV-1", area: "GOV", title: "An approved security policy", guidance: "Write the policy and have leadership approve it.", iso: ["5.1"], soc2: [] },
    { id: "OPS-3", area: "OPS", title: "Backups that restore", guidance: "Back up on a schedule and test a restore.", iso: ["8.13"], soc2: ["A1.2"] },
  ],
};

let status = 200;
beforeEach(() => {
  status = 200;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => ({ ok: status < 300, status, json: async () => (url === "/api/compliance/controls" && status < 300 ? library : { detail: "down" }) }) as Response));
  location.hash = "#/compliance";
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ComplianceApp /></QueryClientProvider>);

describe("Controls", () => {
  it("lists every control by area with its framework ids", async () => {
    show();
    expect(await screen.findByText("An approved security policy")).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Governance/ })).toBeTruthy();
    expect(screen.getByText("A.8.13")).toBeTruthy();
    expect(screen.getByText("A1.2")).toBeTruthy();
    expect(screen.getByText("2 controls")).toBeTruthy();
  });

  it("switches to the ISO view and shows which control covers each id", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "ISO 27001" }));
    expect(screen.getByRole("button", { name: "ISO 27001" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("heading", { name: /Organisation/ })).toBeTruthy();
    expect(screen.getByRole("link", { name: "OPS-3" }).getAttribute("href")).toBe("#/compliance/controls/OPS-3");
    expect(screen.getByText("2 Annex A controls")).toBeTruthy();
  });

  it("finds by id or words, and says when nothing matches", async () => {
    show();
    fireEvent.change(await screen.findByRole("searchbox"), { target: { value: "restore" } });
    expect(screen.queryByText("An approved security policy")).toBeNull();
    expect(screen.getByText("1 of 2 controls")).toBeTruthy();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "zzz" } });
    expect(screen.getByText(/Nothing matches/)).toBeTruthy();
  });

  it("opens one control from the hash", async () => {
    location.hash = "#/compliance/controls/OPS-3";
    show();
    expect(await screen.findByRole("heading", { name: "Backups that restore" })).toBeTruthy();
    expect(screen.getByText("Back up on a schedule and test a restore.")).toBeTruthy();
    expect(screen.getByText("Recovery infrastructure")).toBeTruthy();
    expect(screen.getByText("No evidence is kept for this control yet.")).toBeTruthy();
    act(() => { location.hash = "#/compliance/controls/NOPE-1"; dispatchEvent(new HashChangeEvent("hashchange")); });
    expect(screen.getByText("There is no control NOPE-1")).toBeTruthy();
  });

  it("shows the error with a retry when the library cannot load", async () => {
    status = 503;
    show();
    expect(await screen.findByRole("alert")).toBeTruthy();
    status = 200;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("An approved security policy")).toBeTruthy();
  });
});
