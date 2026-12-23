import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Account } from "../api";
import type { Environment } from "../build/api";
import AccountPlaces from "./AccountPlaces";
import Pushed from "./Pushed";
import WhereItLives from "./WhereItLives";

const account = { id: "a1", provider: "aws", name: "AWS prod" } as Account;
const env = { id: "e1", service: "Orders", name: "prod", account_ids: ["a1"], region: "eu-west-1" } as Environment;
const nowhere = { kind: "omnikrux", bucket: null, key: null, region: null, storage_account: null, container: null, resource_group: null, encrypted: true };

let calls: { method: string; url: string; body: any }[];
let routes: Record<string, [number, unknown]>;
const sent = (method: string, url: string) => calls.filter(c => c.method === method && c.url === url);
const show = (node: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);

beforeEach(() => {
  calls = [];
  routes = {
    "GET /api/infra/overview": [200, { accounts: [account] }],
    "GET /api/infra/accounts/a1/logins": [200, { read_login_id: "a1", write_login_id: null, choices: [{ id: "a2", name: "AWS writer" }] }],
    "PUT /api/infra/accounts/a1/logins": [200, { read_login_id: "a1", write_login_id: "a2", choices: [{ id: "a2", name: "AWS writer" }] }],
    "GET /api/infra/accounts/a1/repo": [200, null],
    "GET /api/infra/environments/e1/place": [200, nowhere],
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const [status, value] = routes[`${method} ${url}`] ?? [404, { detail: { code: "nope", message: "No such thing." } }];
    return { ok: status < 300, status, json: async () => value } as Response;
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); sessionStorage.clear(); location.hash = ""; });

describe("Settings, per account", () => {
  it("says changes use the scan login and offers no other account", async () => {
    show(<AccountPlaces />);
    await screen.findByText(/Changes \(apply and Put it back\) use/);
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Use the same login as scans" })).toBeNull();
  });
  it("can take a write login away", async () => {
    routes["GET /api/infra/accounts/a1/logins"] = [200, { read_login_id: "a1", write_login_id: "a2", choices: [{ id: "a2", name: "AWS writer" }] }];
    routes["PUT /api/infra/accounts/a1/logins"] = [200, { read_login_id: "a1", write_login_id: null, choices: [] }];
    show(<AccountPlaces />);
    fireEvent.click(await screen.findByRole("button", { name: "Use the same login as scans" }));
    await waitFor(() => expect(sent("PUT", "/api/infra/accounts/a1/logins")[0].body).toEqual({ write_login_id: null }));
  });
  it("sends the token only when typed, and shows a refusal", async () => {
    routes["PUT /api/infra/accounts/a1/repo"] = [422, { detail: { code: "token_needed", message: "Give the token again for a new repo address." } }];
    show(<AccountPlaces />);
    fireEvent.change(await screen.findByLabelText("Repo address (https)"), { target: { value: "https://git.example.com/me/infra.git" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByText("Give the token again for a new repo address.")).toBeTruthy();
    expect(sent("PUT", "/api/infra/accounts/a1/repo")[0].body).toEqual({ url: "https://git.example.com/me/infra.git", branch: "main", folder: "", version: "none" });
  });
  it("keeps what was typed when someone else saved the repo first, and Save mine sends the fresh stamp", async () => {
    const theirs = { version: "v2", url: "https://git.example.com/them/infra.git", branch: "main", folder: "", connected_at: null, last_pull_at: null, last_commit: null, error: null };
    routes["GET /api/infra/accounts/a1/repo"] = [200, { ...theirs, version: "v1", url: "https://git.example.com/me/infra.git" }];
    routes["PUT /api/infra/accounts/a1/repo"] = [409, { detail: { code: "changed", message: "This was changed by someone else since you opened it." } }];
    show(<AccountPlaces />);
    const address = await screen.findByLabelText("Repo address (https)");
    await waitFor(() => expect((address as HTMLInputElement).value).toContain("/me/"));
    fireEvent.change(address, { target: { value: "https://git.example.com/mine/infra.git" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    routes["GET /api/infra/accounts/a1/repo"] = [200, theirs];
    fireEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
    routes["PUT /api/infra/accounts/a1/repo"] = [200, { ...theirs, version: "v3", url: "https://git.example.com/mine/infra.git" }];
    routes["POST /api/infra/accounts/a1/repo/test"] = [200, { ok: true, message: "" }];
    fireEvent.click(await screen.findByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(sent("PUT", "/api/infra/accounts/a1/repo")).toHaveLength(2));
    expect(sent("PUT", "/api/infra/accounts/a1/repo")[0].body.version).toBe("v1");
    expect(sent("PUT", "/api/infra/accounts/a1/repo")[1].body).toMatchObject({ version: "v2", url: "https://git.example.com/mine/infra.git" });
  });
  it("says so when the repo was removed by someone else, and keeps the typed text", async () => {
    routes["GET /api/infra/accounts/a1/repo"] = [200, { version: "v1", url: "https://git.example.com/me/infra.git", branch: "main", folder: "", connected_at: null, last_pull_at: null, last_commit: null, error: null }];
    routes["PUT /api/infra/accounts/a1/repo"] = [404, { detail: { code: "gone", message: "This repo was removed by someone else." } }];
    show(<AccountPlaces />);
    const address = await screen.findByLabelText("Repo address (https)");
    await waitFor(() => expect((address as HTMLInputElement).value).toContain("/me/"));
    fireEvent.change(address, { target: { value: "https://git.example.com/typed/infra.git" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/deleted by someone else/)).toBeTruthy();
    expect((address as HTMLInputElement).value).toContain("/typed/");
  });
  it("keeps the confirmation after the first connect", async () => {
    routes["PUT /api/infra/accounts/a1/repo"] = [200, { url: "https://git.example.com/me/infra.git", branch: "main", folder: "", connected_at: new Date().toISOString(), last_pull_at: null, last_commit: null, error: null }];
    routes["POST /api/infra/accounts/a1/repo/test"] = [200, { ok: true, message: "" }];
    show(<AccountPlaces />);
    fireEvent.change(await screen.findByLabelText("Repo address (https)"), { target: { value: "https://git.example.com/me/infra.git" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByText("Saved. OmniKrux is writing the code to the repo.")).toBeTruthy();
  });
});

describe("pushed changes", () => {
  it("offers a review only where there is a plan, and says why otherwise", async () => {
    routes["GET /api/infra/environments/e1/incoming"] = [200, { items: [
      { sha: "a".repeat(40), author: "Sam", message: "Bigger disk", at: new Date().toISOString(), plan_id: "p9" },
      { sha: "b".repeat(40), author: "Sam", message: "Add a script", at: new Date().toISOString(), plan_id: null, why_not: "It uses a provisioner." },
    ] }];
    const review = vi.fn();
    show(<Pushed envId="e1" onReview={review} />);
    expect(await screen.findByText("It uses a provisioner.")).toBeTruthy();
    const buttons = screen.getAllByRole("button", { name: "Review the plan" });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);
    expect(review).toHaveBeenCalledWith("p9");
  });
});

describe("where it lives", () => {
  const to = { ...nowhere, kind: "s3", bucket: "states", key: "orders/prod.tfstate", region: "eu-west-1" };
  const planned = (ok: boolean) => ({ id: "m1", from: nowhere, to, status: "planned", error: null, checks: [{ name: "to", ok, message: "Access checked." }] });
  async function planIt() {
    show(<WhereItLives env={env} account={account} />);
    fireEvent.click(await screen.findByText("Move it to an S3 bucket"));
    fireEvent.change(screen.getAllByLabelText("Bucket name")[0], { target: { value: "states" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan the move" }));
  }
  it("does not move while a check fails", async () => {
    routes["POST /api/infra/environments/e1/place/plan"] = [201, planned(false)];
    await planIt();
    expect((await screen.findByRole("button", { name: "Move the state" }) as HTMLButtonElement).disabled).toBe(true);
    expect(sent("POST", "/api/infra/environments/e1/place/plan")[0].body).toEqual({ kind: "s3", bucket: "states", region: "eu-west-1" });
  });
  it("applies the planned move and follows it to the end", async () => {
    routes["POST /api/infra/environments/e1/place/plan"] = [201, planned(true)];
    routes["POST /api/infra/place-moves/m1/apply"] = [202, { status: "moving" }];
    routes["GET /api/infra/place-moves/m1"] = [200, { ...planned(true), status: "done", error: { code: "old_copy_left", message: "The old copy is still there." } }];
    await planIt();
    fireEvent.click(await screen.findByRole("button", { name: "Move the state" }));
    expect(await screen.findByText("The old copy is still there.")).toBeTruthy();
  });
  it("says a bucket may cost money and only plans it", async () => {
    routes["POST /api/infra/accounts/a1/state-bucket/plan"] = [201, { environment_id: "s1", plan: { id: "p2" }, place: { kind: "s3", bucket: "my-states", region: "eu-west-1" } }];
    show(<WhereItLives env={env} account={account} />);
    fireEvent.click(await screen.findByText("Create a bucket for state"));
    expect(screen.getByText("This may cost money.")).toBeTruthy();
    fireEvent.change(screen.getByRole("button", { name: "Plan the bucket" }).closest("form")!.querySelector("input")!, { target: { value: "my-states" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan the bucket" }));
    await waitFor(() => expect(location.hash).toBe("#/infra/build/s1?plan=p2"));
    expect(calls.filter(c => c.url.endsWith("/apply"))).toHaveLength(0);
  });
  it("moves a Google Cloud state to a Cloud Storage bucket and an OCI one with its namespace", async () => {
    const gcp = { ...account, provider: "gcp" } as Account;
    routes["POST /api/infra/environments/e1/place/plan"] = [201, planned(true)];
    show(<WhereItLives env={env} account={gcp} />);
    fireEvent.click(await screen.findByText("Move it to a Cloud Storage bucket"));
    expect(screen.getByPlaceholderText("orders/prod")).toBeTruthy();  // a prefix, not a file
    fireEvent.change(screen.getAllByLabelText("Bucket name")[0], { target: { value: "states" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan the move" }));
    await waitFor(() => expect(sent("POST", "/api/infra/environments/e1/place/plan")[0]?.body).toEqual({ kind: "gcs", bucket: "states" }));
    cleanup();
    show(<WhereItLives env={env} account={{ ...account, provider: "oci" } as Account} />);
    fireEvent.click(await screen.findByText("Move it to an OCI Object Storage bucket"));
    fireEvent.change(screen.getAllByLabelText("Object Storage namespace")[0], { target: { value: "axns" } });
    fireEvent.change(screen.getAllByLabelText("Bucket name")[0], { target: { value: "states" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan the move" }));
    await waitFor(() => expect(sent("POST", "/api/infra/environments/e1/place/plan")[1]?.body).toEqual({ kind: "oci", namespace: "axns", bucket: "states", region: "eu-west-1" }));
  });
});
