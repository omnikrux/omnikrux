import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { detail } from "../identity/fixtures";
import { ExposurePage, sortEntries } from "./ExposurePage";
import { FixFirst } from "./FixFirst";
import { exploitLine, type ExposureApi } from "./api";
import { entry, exposure, fixFirst } from "./fixtures";

afterEach(cleanup);
const page = (data: ExposureApi = exposure, over = {}) => {
  const p = { onPublic: vi.fn(), onConnect: vi.fn(), ...over };
  render(<ExposurePage data={data} canMark busy={false} error={null} {...p} />);
  return p;
};
const rowsOf = () => screen.getAllByRole("listitem").map(r => r.textContent ?? "");
const none = { loaded_at: null, kev_date: null, epss_date: null, error: null };

describe("exploitLine", () => {
  it("says loaded today, not loaded with the age, or never loaded", () => {
    const now = Date.parse("2026-12-15T12:00:00Z");
    expect(exploitLine({ ...none, loaded_at: "2026-12-15T06:10:00Z" }, now).ok).toBe(true);
    expect(exploitLine({ ...none, loaded_at: "2026-12-12T06:10:00Z" }, now).text).toBe("Exploit data not loaded (last load 3 days ago). Order uses severity only.");
    expect(exploitLine(none, now).text).toBe("Exploit data not loaded yet.");
    expect(exploitLine({ ...none, loaded_at: "2026-12-15T06:10:00Z", error: "blocked" }, now).ok).toBe(false);
  });
});

describe("FixFirst", () => {
  const show = (data = fixFirst, over = {}) => {
    const p = { onExpand: vi.fn(), onOpenFix: vi.fn(), ...over };
    render(<FixFirst data={data} read="Read: 3 repos." canFix busy={false} error={null} detail={id => ({ ...detail(id), pr: null })} {...p} />);
    return p;
  };
  it("shows why chips and opens a row to its steps", () => {
    const p = show();
    expect(screen.getAllByText("Internet facing").length).toBe(2);
    expect(screen.getByText("Known exploited")).toBeTruthy();
    expect(screen.getByText("EPSS 94%")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /SSH open/ }));
    expect(p.onExpand).toHaveBeenCalledWith("f2");
    expect(screen.getByText("Open IAM.")).toBeTruthy();
    expect(screen.getByText(/KEV and EPSS loaded today/)).toBeTruthy();
  });
  it("hides exploit chips and orders by the API when exploit data is not loaded", () => {
    show({ ...fixFirst, exploit_data: none });
    expect(screen.queryByText("Known exploited")).toBeNull();
    expect(screen.queryByText("EPSS 94%")).toBeNull();
    expect(screen.getByText("Exploit data not loaded yet.")).toBeTruthy();
  });
  it("makes one row of equal findings on many pods, and every pod stays reachable", () => {
    const pod = (n: string) => ({ ...fixFirst.items[0], id: `p-${n}`, check: "det.falco", title: "Falco: Warning and up", place: `kind-id/app/Pod/${n}`, why: [], fixable: false });
    const p = show({ ...fixFirst, items: [{ ...pod("a"), members: [pod("a"), pod("b")] }, { ...fixFirst.items[1], place: "kind-id/app/Pod/c" }] });
    expect(screen.getAllByRole("button", { name: /Falco: Warning and up, 2 pods/ })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /Pod\/a/ })).toBeNull();
    expect(screen.getByText("kind-id, app")).toBeTruthy(); // the cluster once, then its namespace
    fireEvent.click(screen.getByRole("button", { name: /Falco: Warning and up, 2 pods/ }));
    const members = screen.getByRole("list", { name: /every one/ });
    expect(members.textContent).toContain("kind-id/app/Pod/a");
    expect(members.textContent).toContain("kind-id/app/Pod/b");
    fireEvent.click(screen.getAllByRole("button", { name: /Pod\/b/ })[0]);
    expect(p.onExpand).toHaveBeenCalledWith("p-b");
  });
  it("groups cluster checks too: 12 pods are one row that names the cluster, an exposure row shows no internal key", () => {
    const pod = (n: number) => ({ ...fixFirst.items[0], id: `c-${n}`, check: "clusters.workloads.host-path", title: "Mounts the host", place: `kind-id/ns${n % 3}/Pod/web-${n}`, why: [], fixable: false });
    const all = Array.from({ length: 12 }, (_, n) => pod(n));
    const key = { ...fixFirst.items[1], id: "x", check: "exposure.reachable", title: "Reachable", place: "kind-id x.example.test", path: "ep_e676e98c7e1d:CVE-1", why: [] };
    show({ ...fixFirst, items: [{ ...all[0], members: all }, key] }, { names: new Map([["kind-id", "Dev cluster"]]) });
    expect(screen.getByRole("button", { name: /Mounts the host, 12 pods/ })).toBeTruthy();
    expect(screen.getByText("Dev cluster, 3 namespaces")).toBeTruthy();
    expect(document.body.textContent).not.toContain("ep_e676e98c7e1d");
  });
  it("says what was read when nothing ranks", () => {
    show({ ...fixFirst, items: [] });
    expect(screen.getByText(/Nothing reachable and exploited found. Read: 3 repos./)).toBeTruthy();
  });
});

describe("ExposurePage", () => {
  it("sorts ranked entry points first, unranked last, and shows the sources line with Not checked", () => {
    page();
    expect(rowsOf()[0]).toContain("payments.acme.io");
    expect(rowsOf()[2]).toContain("www.acme.io");
    expect(screen.getByText(/3 repos read/)).toBeTruthy();
    expect(screen.getByText(/Not checked: no access/)).toBeTruthy();
  });
  it("filters by source, place and known exploited", () => {
    page();
    fireEvent.click(screen.getByRole("button", { name: "Cloud" }));
    expect(rowsOf().length).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "All sources" }));
    fireEvent.click(screen.getByRole("button", { name: "Known exploited only" }));
    expect(rowsOf().length).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "Known exploited only" }));
    fireEvent.click(screen.getByRole("button", { name: "prod-eu" }));
    expect(rowsOf().length).toBe(2);
  });
  it("needs a reason for Public on purpose, then sends it; undo sends null", () => {
    const p = page();
    fireEvent.click(screen.getByRole("button", { name: /www\.acme\.io/ }));
    fireEvent.click(screen.getByRole("button", { name: "Public on purpose" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByText("A reason is needed.")).toBeTruthy();
    expect(p.onPublic).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: " public site " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(p.onPublic).toHaveBeenCalledWith("e9", "public site", expect.any(Function));
  });
  it("shows the chip and Undo on a public row, and no controls for a Viewer", () => {
    const data = { ...exposure, entry_points: [entry({ public: { reason: "site", by: "ana", at: "x" }, worst: null })] };
    const p = page(data);
    fireEvent.click(screen.getByRole("button", { name: /payments/ }));
    expect(screen.getAllByText("Public on purpose").length).toBe(2);
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(p.onPublic).toHaveBeenCalledWith("e1", null);
    cleanup();
    render(<ExposurePage data={data} canMark={false} busy={false} error={null} onPublic={vi.fn()} onConnect={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /payments/ }));
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });
  it("keeps the exploit chips off when exploit data is not loaded", () => {
    page({ ...exposure, exploit_data: none });
    expect(screen.queryByText("Known exploited")).toBeNull();
    expect(screen.queryByRole("button", { name: "Known exploited only" })).toBeNull();
    expect(screen.getByText("Exploit data not loaded yet.")).toBeTruthy();
  });
  it("shows how to connect, with no zeros, when nothing is connected", () => {
    const p = page({ exploit_data: none, entry_points: [], sources: { repos: { read: 0, not_checked: [] }, clusters: [], clouds: [] } });
    expect(screen.getByText("No entry points found yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Connect cluster" }));
    expect(p.onConnect).toHaveBeenCalledWith("cluster");
  });
  it("sortEntries puts a higher EPSS first within a rank", () => {
    const a = entry({ id: "a", address: "a", rank: 1, worst: { vuln_id: "x", severity: "high", kev: false, epss: 0.2 } });
    const b = entry({ id: "b", address: "b", rank: 1, worst: { vuln_id: "y", severity: "high", kev: false, epss: 0.5 } });
    expect(sortEntries([a, b]).map(x => x.id)).toEqual(["b", "a"]);
  });
});
