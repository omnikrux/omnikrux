import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import type { Cluster, KindInfo } from "../../api/types";
import { FILE_CLUSTER_METADATA } from "../../test/clusters";
import { countDocuments } from "./newYaml";
import { NewFromYamlDialog } from "./NewFromYamlDialog";

vi.mock("./lazyCodeMirror", () => ({
  loadCodeMirror: () => Promise.resolve({
    editor: (parent: HTMLElement, doc: string, onChange: (text: string) => void, label: string) => {
      const area = document.createElement("textarea");
      area.value = doc;
      area.setAttribute("aria-label", label);
      area.addEventListener("input", () => onChange(area.value));
      parent.append(area);
      return { focus: () => area.focus(), destroy: () => area.remove(), setReadOnly: (on: boolean) => { area.readOnly = on; } };
    },
  }),
}));

const CLUSTER = { ...FILE_CLUSTER_METADATA, id: "a", name: "prod-eu", provider: "aws", environment: "production" } as unknown as Cluster;
const row = (name: string, state = "ready", extra: object = {}) => ({
  kind: "Deployment", name, namespace: "shop", kind_key: "deployments.apps", state, message: null, plan_id: state === "ready" ? `plan-${name}` : null, ...extra,
});

function server(rows: object[], failing: string[] = [], outcome = "succeeded") {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url === "/api/actions/create-review") return new Response(JSON.stringify({ rows }));
    if (init?.method === "DELETE") return new Response(null, { status: 204 });
    if (failing.some((name) => url.includes(`plan-${name}/`))) return new Response(JSON.stringify({ detail: "The cluster said no." }), { status: 422 });
    return new Response(JSON.stringify({ outcome, message: outcome === "pending" ? "Waiting for a second person." : "Created." }));
  }));
  return calls;
}

function open(from: KindInfo | null = null, clusters = [CLUSTER]) {
  const onOpen = vi.fn();
  const onClose = vi.fn();
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <NewFromYamlDialog clusters={clusters} clusterId="a" namespace="shop" namespacesOf={() => []} from={from} onOpen={onOpen} onClose={onClose} />
    </QueryClientProvider>,
  );
  return { onOpen, onClose, view };
}

const editor = () => screen.findByRole("textbox", { name: "YAML to create" });
const review = async () => {
  await editor();
  await userEvent.click(screen.getByRole("button", { name: "Review" }));
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("New from YAML", () => {
  it("counts documents that hold more than comments", () => {
    expect(countDocuments("# note\n")).toBe(0);
    expect(countDocuments("a: 1\n---\n# only a comment\n--- # next\nb: 2\n")).toBe(2);
  });

  it("names a problem document by its place and folds its text under the row", async () => {
    server([row("web", "ready", { number: 1, document: "kind: Deployment\n" }), row("cm", "problem", { kind: "ConfigMap", number: 2, message: "No name.", document: "kind: ConfigMap\n" })]);
    open();
    await review();
    expect(await screen.findByText(/Document 2:/)).toBeTruthy();
    expect(screen.getAllByText("Show the document")).toHaveLength(2);
    expect(screen.getByLabelText("Document 2").textContent).toContain("kind: ConfigMap");
    expect(screen.getByText("Production")).toBeTruthy();
  });

  it("creates the ready rows in order and skips the others, naming them", async () => {
    const calls = server([row("web"), row("api", "exists", { message: "already there" }), row("worker")]);
    const { onOpen } = open();
    await review();
    expect(await screen.findByText("refused")).toBeTruthy();
    expect(screen.queryByText(/Skipped:/)).toBeNull();
    expect(calls.filter((c) => c.includes("/apply"))).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Create 2 resources" }));
    await screen.findByRole("heading", { name: "Created" });
    expect(calls.filter((c) => c.includes("/apply"))).toEqual(["POST /api/actions/plan-web/apply", "POST /api/actions/plan-worker/apply"]);
    await userEvent.click(screen.getByRole("button", { name: "Open Deployment web" }));
    expect(onOpen).toHaveBeenCalledWith({ clusterId: "a", kind_key: "deployments.apps", namespace: "shop", name: "web" }, false);
  });

  it("stops at the first failure, says so and closes the unused reviews", async () => {
    const calls = server([row("one"), row("two"), row("three")], ["two"]);
    open();
    await review();
    await userEvent.click(await screen.findByRole("button", { name: "Create 3 resources" }));
    expect(await screen.findByText(/Creating stopped at Deployment two\. Nothing is rolled back/)).toBeTruthy();
    expect(screen.getByText("The cluster said no.")).toBeTruthy();
    expect(screen.getByText("not created")).toBeTruthy();
    expect(calls).not.toContain("POST /api/actions/plan-three/apply");
    await waitFor(() => expect(calls).toContain("DELETE /api/actions/plan-three"));
  });

  it("offers the Edit YAML of an object that exists and creates nothing", async () => {
    server([row("api", "exists")]);
    const { onOpen } = open();
    await review();
    expect(((await screen.findByRole("button", { name: "Nothing to create" })) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Open the Edit YAML of Deployment api" }));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ name: "api" }), true);
  });

  it("keeps typed text through Esc and a reopen, until Cancel", async () => {
    server([]);
    const first = open();
    fireEvent.input(await editor(), { target: { value: "kind: Service\n" } });
    fireEvent.keyDown(screen.getByRole("button", { name: "Cancel" }), { key: "Escape" });
    expect(first.onClose).not.toHaveBeenCalled();
    first.view.unmount();
    open();
    expect(((await editor()) as HTMLTextAreaElement).value).toBe("kind: Service\n");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    cleanup();
    open();
    expect(((await editor()) as HTMLTextAreaElement).value).toBe("# Paste one or more documents, separated by ---\n");
  });

  it("a change waiting for a second person is not called created", async () => {
    server([row("web")], [], "pending");
    open();
    await review();
    await userEvent.click(await screen.findByRole("button", { name: "Create 1 resource" }));
    await screen.findByRole("heading", { name: "Waiting for approval" });
    expect(screen.getByText("waiting for approval")).toBeTruthy();
    expect(screen.getByText("Waiting for a second person.")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("0 of 1 created. 1 waiting for a second person to approve.");
    expect(screen.queryByRole("button", { name: "Open Deployment web" })).toBeNull();
  });

  it("compliance mode: creating waits for a reason", async () => {
    const calls = server([row("web", "ready", { needs_reason: true })]);
    open();
    await review();
    const create = await screen.findByRole("button", { name: "Create 1 resource" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "ticket 42" } });
    await userEvent.click(create);
    await screen.findByRole("heading", { name: "Created" });
    expect(vi.mocked(fetch).mock.calls.find(([u]) => String(u).endsWith("/apply"))?.[1]?.body).toBe('{"reason":"ticket 42"}');
    expect(calls.filter((c) => c.includes("/apply"))).toHaveLength(1);
  });
});

describe("New from YAML while the review is being read", () => {
  it("locks the cluster, the namespace and the text, so the plan shown is for what is on screen", async () => {
    let answer!: (r: Response) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((done) => { answer = done; })));
    open(null, [CLUSTER, { ...CLUSTER, id: "b", name: "test-eu" }]);
    await review();
    expect(screen.getByLabelText("Cluster")).toHaveProperty("disabled", true);
    expect(screen.getByLabelText(/Namespace for documents/)).toHaveProperty("disabled", true);
    expect(screen.getByRole("textbox", { name: "YAML to create" })).toHaveProperty("readOnly", true);
    answer(new Response(JSON.stringify({ detail: "No." }), { status: 422 }));
    await waitFor(() => expect(screen.getByLabelText("Cluster")).toHaveProperty("disabled", false));
    expect(screen.getByRole("textbox", { name: "YAML to create" })).toHaveProperty("readOnly", false);
  });
});
