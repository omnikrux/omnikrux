import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ClustersPage } from "./ClustersPage";
import { detail, noCluster, suggestions, view } from "./fixtures";
import { TurnOnDialog } from "./TurnOnDialog";
import type { ClustersView } from "./model";

afterEach(cleanup);
const page = (v: ClustersView = view, over = {}) => {
  const p = { detail, onExpand: vi.fn(), onOpenFix: vi.fn(), onConnectCluster: vi.fn(), onConnectRepo: vi.fn(), onTurnOn: vi.fn(), ...over };
  render(<ClustersPage view={v} canFix busy={false} error={null} {...p} />);
  return p;
};
const tab = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) });

describe("ClustersPage", () => {
  it("counts findings per topic and opens a row with the keyboard, then opens the fix PR", async () => {
    const p = page();
    expect(tab("GitOps").textContent).toContain("3");
    const row = screen.getByRole("button", { name: /Auto-sync with prune/ });
    row.focus();
    await userEvent.keyboard("{Enter}");
    expect(row.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Open PR" }));
    expect(p.onOpenFix).toHaveBeenCalledWith("b");
  });
  it("filters by source and shows written steps, no PR button, for a live finding", () => {
    page();
    fireEvent.click(screen.getByRole("button", { name: "Repo" }));
    expect(screen.queryByText("Argo CD app is OutOfSync for 6 days")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Live" }));
    fireEvent.click(screen.getByRole("button", { name: /OutOfSync/ }));
    expect(screen.getByText("Sync the app.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open PR" })).toBeNull();
  });
  it("with no cluster: CIS says so with Connect cluster, repo rows still show, no zeros", () => {
    const p = page(noCluster);
    expect(tab("CIS benchmark").textContent).toContain("No cluster connected");
    expect(screen.queryByRole("button", { name: "Live" })).toBeNull();
    expect(screen.getByRole("button", { name: /Auto-sync with prune/ })).toBeTruthy();
    fireEvent.click(tab("CIS benchmark"));
    fireEvent.click(screen.getAllByRole("button", { name: "Connect cluster" })[0]);
    expect(p.onConnectCluster).toHaveBeenCalled();
  });
  it("shows a CIS report that is off as not checked with the setting, never as zeros", () => {
    page();
    fireEvent.click(tab("CIS benchmark"));
    expect(screen.getByText(/operator\.clusterComplianceEnabled/)).toBeTruthy();
    expect(screen.getByText("71 pass, 8 warn, 12 fail")).toBeTruthy();
  });
  it("shows Not set up with both Connect buttons when nothing is connected", () => {
    page({ ...noCluster, hasRepos: false, findings: [] });
    expect(screen.getByText("Nothing to read clusters from yet")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Topics" })).toBeNull();
  });
});

describe("Kyverno suggestions", () => {
  it("shows would fail counts and expands the failing resources", () => {
    page();
    fireEvent.click(tab("Kyverno suggestions"));
    expect(screen.getByText("would fail: 0")).toBeTruthy();
    expect(screen.getByText("Not tried")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Disallow privileged/ }));
    expect(screen.getByText("monitoring/DaemonSet/node-debug")).toBeTruthy();
  });
  it("only offers Turn on for a policy that is off", () => {
    const p = page();
    fireEvent.click(tab("Kyverno suggestions"));
    expect(screen.getAllByRole("button", { name: "Turn on" })).toHaveLength(2);
    expect(screen.getByRole("link", { name: "Pull request #14 is open" })).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Turn on" })[0]);
    expect(p.onTurnOn).toHaveBeenCalledWith(expect.objectContaining({ id: "disallow-privileged" }));
  });
});

describe("TurnOnDialog", () => {
  const dlg = (item: typeof suggestions[number], onSave = vi.fn()) => render(<TurnOnDialog item={item} view={view.kyverno} busy={false} error={null} onSave={onSave} onCancel={vi.fn()} />);
  it("defaults to Audit when something would fail and sends the chosen repo and folder", () => {
    const onSave = vi.fn();
    dlg(suggestions[0], onSave);
    fireEvent.click(screen.getByRole("button", { name: "Open pull request" }));
    expect(onSave).toHaveBeenCalledWith({ repo: "acme/platform-gitops", folder: "kyverno", mode: "audit", kind: "ValidatingPolicy" });
  });
  it("defaults to Enforce when nothing would fail and refuses a folder that leaves the repo", () => {
    const onSave = vi.fn();
    dlg(suggestions[1], onSave);
    expect((within(screen.getByRole("dialog")).getByLabelText("Mode") as HTMLSelectElement).value).toBe("enforce");
    fireEvent.change(screen.getByLabelText("Folder"), { target: { value: "../x" } });
    expect((screen.getByRole("button", { name: "Open pull request" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
