import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { IdentityPage } from "./IdentityPage";
import { IdentityScreen } from "./screens";
import type { IdentityApi } from "./api";
import { detail, identity } from "./fixtures";

afterEach(cleanup);
const page = (data: IdentityApi = identity) => {
  const p = { onExpand: vi.fn(), onOpenFix: vi.fn(), onConnect: vi.fn() };
  render(<IdentityPage data={data} canFix busy={false} error={null} detail={detail} {...p} />);
  return p;
};
const tab = (n: string) => screen.getByRole("button", { name: new RegExp(`^${n}`) });

describe("IdentityPage", () => {
  it("counts per topic, filters by place and opens a row to its steps", () => {
    const p = page();
    expect(tab("No MFA").textContent).toContain("2");
    fireEvent.click(screen.getByRole("button", { name: "aws-prod" }));
    expect(tab("No MFA").textContent).toContain("1");
    expect(screen.queryByText("Break-glass account without TOTP")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /User ana/ }));
    expect(p.onExpand).toHaveBeenCalledWith("i2");
    expect(screen.getByText("Fix it.")).toBeTruthy();
    fireEvent.click(tab("Root used"));
    expect(screen.getByText("Root user used 3 days ago")).toBeTruthy();
  });
  it("says Not checked for Azure MFA and the SSO users, never a clean result", () => {
    page();
    expect(screen.getByRole("link", { name: "azure-main" }).parentElement!.textContent).toContain("Not checked: mfa (needs an Entra ID P1 license)");
    expect(screen.getByText(/Azure MFA is Not checked/)).toBeTruthy();
  });
  it("counts a place it could not read, with a link to it (X69)", () => {
    page({ ...identity, findings: [], places: [identity.places[0], { kind: "gcp", id: "g", name: "gcp-core", read: false, read_at: null, reason: "no access", not_checked: [] }] });
    expect(screen.getByRole("status").textContent).toContain("1 of 2 places read, 1 could not be read");
    expect(screen.getByRole("link", { name: "gcp-core" }).getAttribute("href")).toBe("#/infra");
  });
  it("tells a Viewer that names are shown to operators", () => {
    page({ ...identity, names_hidden: true });
    expect(screen.getByText(/Names are shown to Security operators/)).toBeTruthy();
  });
  it("shows how to connect when only OmniKrux is read and nothing is found", () => {
    const p = page({ ...identity, findings: [], places: identity.places.slice(0, 1) });
    expect(screen.getByText("No cloud account or code platform connected")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Connect cloud account" }));
    expect(p.onConnect).toHaveBeenCalledWith("cloud");
  });
  it("says an unread place makes an empty topic not a clean result", () => {
    page({ ...identity, findings: [], places: [...identity.places, { kind: "gcp", id: "g", name: "gcp-core", read: false, read_at: null, not_checked: [{ check: "owners", reason: "no access" }] }] });
    expect(screen.getByText(/not a clean result/)).toBeTruthy();
  });
  it("keeps a zero for what was read and says how many places were not (X117)", () => {
    const g = { kind: "gcp", id: "g", name: "gcp-core", read: false, read_at: null, reason: "no access", not_checked: [] };
    page({ ...identity, findings: [], topics: { ...identity.topics, no_mfa: 0 }, places: [...identity.places, g], unchecked: { no_mfa: ["g"] } });
    expect(tab("No MFA").textContent).toContain("0 (1 not read)");
  });
});

describe("IdentityScreen", () => {
  it("says so when an opened row cannot be read, instead of Loading for ever", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("/findings/")
      ? ({ ok: false, status: 500, json: async () => ({ detail: "Disk full." }), text: async () => "" }) as Response
      : ({ ok: true, status: 200, json: async () => identity }) as Response));
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><IdentityScreen operator /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /User ana/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/could not be read/);
    vi.unstubAllGlobals();
  });
});
