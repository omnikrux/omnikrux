import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HttpError } from "../../api/http";
import { CodePage } from "../code/CodePage";
import { codeRows, imageDetail, imageRows, noFixDetail, searchView, signing } from "./fixtures";
import { codeCut, codeGaps } from "./api";
import { ImagePage } from "./ImagePage";
import { ImagesPage } from "./ImagesPage";
import type { ImagesView } from "./model";
import { RegistryForm } from "./RegistryForm";
import { CodeScreen, Registries } from "./screens";
import { SigningSettings } from "./SigningSettings";
import { WherePage } from "./WherePage";
import { hubApp, hubFixture } from "../../test/hubApps";

afterEach(cleanup);
const view: ImagesView = { rows: imageRows, clustersRead: "prod-eu-1 and staging.", registriesRead: "GHCR and Harbor.", gaps: [{ name: "Registry ACR", reason: "Token needs AcrPull on acmecr" }], hasSources: true, databaseNote: null };
const page = (v = view) => render(<ImagesPage view={v} onOpen={vi.fn()} onWhere={vi.fn()} onConnect={vi.fn()} />);
const names = () => screen.getAllByRole("row").slice(1).map(r => r.textContent ?? "");

describe("ImagesPage", () => {
  it("lists the worst image first, shows a running scan as a dash and names what was not checked", () => {
    page();
    const rows = names();
    expect(rows[0]).toContain("payments-api:1.8.3");
    expect(rows.find(r => r.includes("batch-runner"))).toContain("Not scanned yet");
    expect(screen.getByText("Registry ACR")).toBeTruthy();
  });
  it("without the Kubernetes app it speaks of registries only and hides the clusters read", () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("secops")], available: [] };
    page();
    expect(screen.getByText("Images in your container registries.")).toBeTruthy();
    expect(screen.queryByText("Clusters read")).toBeNull();
  });
  it("filters by scope, critical and unsigned, and opens a row with the keyboard", async () => {
    const onOpen = vi.fn();
    render(<ImagesPage view={view} onOpen={onOpen} onWhere={vi.fn()} onConnect={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Registry only" }));
    expect(names().length).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.click(screen.getByRole("button", { name: "Unsigned" }));
    expect(names()).toHaveLength(1);
    const open = within(screen.getAllByRole("row")[1]).getByRole("button");
    open.focus();
    await userEvent.keyboard("{Enter}");
    expect(onOpen).toHaveBeenCalledWith("b");
  });
  it("says how to set up when there is no source, with no numbers", () => {
    page({ ...view, rows: [], hasSources: false });
    expect(screen.getByText("Nothing to read images from yet")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("ImagePage", () => {
  const props = { canFix: true, busy: false, error: null, onBack: vi.fn(), onFind: vi.fn() };
  it("opens the fix PR for the proven tag and lists vulnerabilities with 'none yet' for a missing fix", () => {
    const onOpenFix = vi.fn();
    render(<ImagePage d={imageDetail} {...props} onOpenFix={onOpenFix} />);
    fireEvent.click(screen.getByRole("button", { name: "Open fix PR" }));
    expect(onOpenFix).toHaveBeenCalledWith("f1");
    expect(screen.getByText("none yet")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Download SBOM" }).getAttribute("href")).toBe("/api/secops/images/sbom?id=a");
  });
  it("gives written steps and no PR button when no better tag was proven, and says unsigned", () => {
    render(<ImagePage d={noFixDetail} {...props} onOpenFix={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Open fix PR" })).toBeNull();
    expect(screen.getByText("Pick nginx 1.27.3 on Debian 12.")).toBeTruthy();
    expect(screen.getByText("This image is not signed")).toBeTruthy();
  });
  it("keeps the PR button for operators only", () => {
    render(<ImagePage d={imageDetail} {...props} canFix={false} onOpenFix={vi.fn()} />);
    expect((screen.getByRole("button", { name: "Open fix PR" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("CodePage", () => {
  const props = { reposRead: 3, canFix: true, busy: false, onOpen: vi.fn(), onOpenFix: vi.fn() };
  it("shows the worst first, filters by kind and repo, and only dependency fixes get a PR button", () => {
    render(<CodePage rows={codeRows} {...props} />);
    expect(names()[0]).toContain("AWS access key");
    expect(screen.getAllByRole("button", { name: "Open fix PR" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Secrets" }));
    expect(names()).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.change(screen.getByLabelText("Repo"), { target: { value: "acme/web" } });
    expect(names()[0]).toContain("lodash");
  });
  it("a cut list is said apart: with one repo read the zeros stay zeros", () => {
    render(<CodePage rows={[]} {...props} reposRead={1} cut="Showing the first 500 of 900 findings." />);
    expect(screen.getByText("Showing the first 500 of 900 findings.")).toBeTruthy();
    expect(screen.queryByText("Not checked")).toBeNull();
    expect(screen.getAllByText("0").length).toBeGreaterThan(0);
  });
  it("a cut list is not counted as a gap", () => {
    const cutList = { findings: [], total: 900, not_checked: [] } as never;
    expect(codeGaps(cutList)).toEqual([]);
    expect(codeCut(cutList)).toBe("Showing the first 0 of 900 findings.");
  });
  it("says no repo was read instead of showing zeros", () => {
    render(<CodePage rows={[]} {...props} reposRead={0} />);
    expect(screen.getByText("No repo read yet")).toBeTruthy();
  });
});

describe("WherePage", () => {
  const props = { loading: false, error: null, onImage: vi.fn() };
  it("searches on submit and groups the matches, naming what was not checked", () => {
    const onSearch = vi.fn();
    render(<WherePage query="openssl" result={searchView} {...props} onSearch={onSearch} />);
    expect(screen.getByText(/Running in clusters, 1/)).toBeTruthy();
    expect(screen.getByText(/Not checked: Cluster edge-2, Registry ACR/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Package and version"), { target: { value: "log4j-core <2.17.1" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(onSearch).toHaveBeenCalledWith("log4j-core <2.17.1");
  });
  it("opens the image of a running match, not a repo match", () => {
    const onImage = vi.fn();
    render(<WherePage query="openssl" result={searchView} {...props} onImage={onImage} onSearch={vi.fn()} />);
    fireEvent.click(within(screen.getAllByRole("table")[0]).getAllByRole("row")[1]);
    expect(onImage).toHaveBeenCalledWith("a");
  });
  it("asks for a package before any search", () => {
    render(<WherePage query="" result={null} {...props} onSearch={vi.fn()} />);
    expect(screen.getByText("Type a package")).toBeTruthy();
  });
});

describe("RegistryForm", () => {
  it("asks for the address and user only where the registry needs them, and sends the token once", () => {
    const onSave = vi.fn();
    render(<RegistryForm busy={false} error={null} onSave={onSave} onCancel={vi.fn()} />);
    expect(screen.queryByLabelText("Registry address")).toBeNull();
    fireEvent.change(screen.getByLabelText("Registry"), { target: { value: "harbor" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "acme" } });
    fireEvent.change(screen.getByLabelText("Registry address"), { target: { value: "https://harbor.acme.io" } });
    fireEvent.change(screen.getByLabelText("User name"), { target: { value: "robot$ci" } });
    fireEvent.change(screen.getByLabelText("Access token"), { target: { value: "tok" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(onSave).toHaveBeenCalledWith({ kind: "harbor", name: "acme", base_url: "https://harbor.acme.io", username: "robot$ci", token: "tok", mode: "all" });
  });
});

describe("RegistryForm edit", () => {
  it("sends only what was changed, and the token only when typed", () => {
    const onSave = vi.fn();
    render(<RegistryForm busy={false} error={null} initial={{ kind: "harbor", name: "acme", base_url: "https://harbor.acme.io", username: "robot$ci" }} onSave={onSave} onCancel={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("User name"), { target: { value: "robot$new" } });
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }));
    expect(onSave).toHaveBeenCalledWith({ username: "robot$new", token: undefined });
  });
  it("a refresh behind the form does not change what counts as changed", () => {
    const onSave = vi.fn();
    const first = { kind: "harbor" as const, name: "acme", base_url: "https://harbor.acme.io", username: "robot$ci" };
    const props = { busy: false, error: null, onSave, onCancel: vi.fn() };
    const { rerender } = render(<RegistryForm {...props} initial={first} />);
    rerender(<RegistryForm {...props} initial={{ ...first, username: "robot$other" }} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "acme 2" } });
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }));
    expect(onSave).toHaveBeenCalledWith({ name: "acme 2", token: undefined });
  });
});

describe("SigningSettings", () => {
  it("lists defaults without a remove button and removes an added identity", () => {
    const onSave = vi.fn();
    render(<SigningSettings value={signing} canEdit busy={false} error={null} onSave={onSave} />);
    expect(screen.queryByRole("button", { name: /Remove identity \^https:\/\/github/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Remove identity/ }));
    expect(onSave).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove identity" }));
    expect(onSave).toHaveBeenCalledWith({ identities: [], keys: signing.keys }, expect.any(Function));
  });
  it("sends the list's stamp with a save, and shows the notice (and keeps typed text) when someone changed it first", () => {
    const onSave = vi.fn(), onLoad = vi.fn();
    const stamped = { ...signing, version: "abc123" };
    const { rerender } = render(<SigningSettings value={stamped} canEdit busy={false} error={null} onSave={onSave} />);
    fireEvent.change(screen.getByLabelText("Issuer"), { target: { value: "https://gitlab.com" } });
    fireEvent.change(screen.getByLabelText("Identity pattern"), { target: { value: "^https://gitlab.com/acme/" } });
    // a background refresh with the same list does not clear what was typed or move the stamp
    rerender(<SigningSettings value={{ ...stamped }} canEdit busy={false} error={null} onSave={onSave} />);
    expect((screen.getByLabelText("Identity pattern") as HTMLInputElement).value).toBe("^https://gitlab.com/acme/");
    fireEvent.click(screen.getByRole("button", { name: "Add identity" }));
    expect(onSave.mock.calls[0][0].version).toBe("abc123");
    const gone = new HttpError(409, "This was changed by someone else since you opened it.", "changed");
    rerender(<SigningSettings value={stamped} canEdit busy={false} error={null} changed={gone} onLoad={onLoad} onSave={onSave} />);
    expect(screen.getByText(/changed by someone else/)).toBeTruthy();
    expect((screen.getByLabelText("Identity pattern") as HTMLInputElement).value).toBe("^https://gitlab.com/acme/");
    fireEvent.click(screen.getByRole("button", { name: "Load the saved one" }));
    fireEvent.click(screen.getByRole("button", { name: "Load it" }));
    expect(onLoad).toHaveBeenCalled();
  });
  it("rejects a bad pattern or a pasted private key, and hides the forms from non-admins", () => {
    const onSave = vi.fn();
    const { rerender } = render(<SigningSettings value={signing} canEdit busy={false} error={null} onSave={onSave} />);
    fireEvent.change(screen.getByLabelText("Issuer"), { target: { value: "https://gitlab.com" } });
    fireEvent.change(screen.getByLabelText("Identity pattern"), { target: { value: "(" } });
    fireEvent.click(screen.getByRole("button", { name: "Add identity" }));
    expect(screen.getByRole("alert").textContent).toContain("not a valid pattern");
    fireEvent.change(screen.getByLabelText("Key name"), { target: { value: "k" } });
    fireEvent.change(screen.getByLabelText("Public key"), { target: { value: "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----" } });
    fireEvent.click(screen.getByRole("button", { name: "Add key" }));
    expect(onSave).not.toHaveBeenCalled();
    rerender(<SigningSettings value={signing} canEdit={false} busy={false} error={null} onSave={onSave} />);
    expect(screen.queryByRole("button", { name: "Add key" })).toBeNull();
  });
});

describe("RegistryForm, deleted by someone else", () => {
  it("keeps what was typed, says so, turns Save off and Close works", () => {
    const onSave = vi.fn(), onCancel = vi.fn();
    render(<RegistryForm busy={false} error={null} gone initial={{ kind: "harbor", name: "acme", base_url: "https://harbor.acme.io", username: "robot$ci" }} onSave={onSave} onCancel={onCancel} />);
    expect(screen.getByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("acme");
    expect((screen.getByRole("button", { name: /^Save/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.submit(screen.getByLabelText("Name").closest("form")!);
    expect(onSave).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onCancel).toHaveBeenCalled();
  });
});

describe("Registries, dropped by the list while the form has text", () => {
  it("keeps the form and the text, turns Save off, and Close works", async () => {
    let list = [{ id: "r1", kind: "harbor", name: "acme", base_url: "https://harbor.acme.io", username: "robot$ci", mode: "all" }];
    const imageList = { rows: [], gaps: [] };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = String(url).includes("/registries") ? { registries: list } : imageList;
      return { ok: true, status: 200, json: async () => body } as Response;
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><Registries admin /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "Edit registry acme" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "acme two" } });
    list = [];
    await act(async () => { await client.invalidateQueries(); });
    expect(await screen.findByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("acme two");
    expect((screen.getByRole("button", { name: /^Save/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByLabelText("Name")).toBeNull();
    vi.unstubAllGlobals();
  });
});

describe("CodeScreen", () => {
  it("shows the findings it has when the repo list fails, and never that no repo was read", async () => {
    const code = { findings: [{ id: "f9", check: "code.secret", severity: "high", title: "AWS access key", repo: { full_name: "acme/api" }, path: "a.py", line: 1, fixable: false, target: {} }], not_checked: [] };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => (url.includes("/secops/code")
      ? { ok: true, status: 200, json: async () => code }
      : { ok: false, status: 500, json: async () => ({ detail: "boom" }), text: async () => "boom" }) as Response));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CodeScreen operator /></QueryClientProvider>);
    expect(await screen.findByText("Security did not answer")).toBeTruthy();
    expect(screen.getByRole("button", { name: "AWS access key" })).toBeTruthy();
    // while the list is asked for again, the findings stay on the screen
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    await act(async () => { void client.refetchQueries(); await new Promise(r => setTimeout(r)); });
    expect(screen.getByRole("button", { name: "AWS access key" })).toBeTruthy();
    expect(screen.getByText("Security did not answer")).toBeTruthy();
    expect(screen.queryByText("No repo read yet")).toBeNull();
    vi.unstubAllGlobals();
  });
});
