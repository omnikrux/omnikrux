import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import EditAsPlan from "./EditAsPlan";

const record = { id: "r9", name: "A www.shop.example", type: "cf:record", status: null as string | null, state_id: null as string | null, ownership: { status: "codable", environment_id: null as string | null } };
const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;

/** A server that keeps the split: the record sits with its zone until it is moved out. */
function api({ step = "done", refuse = "", accepted = false, taken = false } = {}) {
  const sent: { path: string; body: unknown }[] = [];
  let state_id = "dns";
  const states = [{ id: "dns", count: 3, accepted }];
  let clash = taken;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0].replace("/api/infra/", "");
    if (init?.method && init.method !== "GET") {
      const body = init.body ? JSON.parse(init.body as string) : null;
      sent.push({ path, body });
      if (path === "split/move" && clash) { clash = false; return answer({ detail: { code: "x", message: "The name a-www-shop-example is already used." } }, 409); }
      if (path === refuse) return answer({ detail: { code: "x", message: "That state is an environment now. Change it in Build." } }, 409);
      if (path === "split/move") { state_id = "own"; states.push({ id: "own", count: 1, accepted: false }); }
      if (path === "codify/adopt") return answer({ id: "run1", status: "done", states: [{ state_id, step, message: null, environment_id: "e1" }] });
      return answer({});
    }
    return answer(path === "split" ? { status: "ready", states } : { resource: { ...record, state_id } });
  }));
  return sent;
}
/** Opens the confirm and says yes, unless the code is written and there is nothing to ask. */
function ask() {
  fireEvent.click(screen.getByRole("button", { name: "Edit as a plan" }));
  const yes = screen.queryByRole("button", { name: "Write the code" });
  if (yes) fireEvent.click(yes);
}

function show(resource: object = record) {
  render(<QueryClientProvider client={new QueryClient()}><EditAsPlan resource={resource as never} /></QueryClientProvider>);
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); location.hash = ""; });

it("puts the resource in its own accepted state, writes it and opens the plan editor", async () => {
  const sent = api();
  show();
  ask();
  await waitFor(() => expect(location.hash).toBe("#/infra/build/e1"));
  expect(sent).toEqual([
    { path: "split/move", body: { resource_ids: ["r9"], to: "new", new_name: "a-www-shop-example" } },
    { path: "split/accept", body: { state_ids: ["own"] } },
    { path: "codify/adopt", body: { resource_id: "r9", state_id: "own" } },
  ]);
  expect(localStorage.getItem("okx.infra.mode")).toBe("code");
});

it("says what the server refused, and opens code already written without asking for it", async () => {
  const sent = api({ refuse: "split/move" });
  show();
  ask();
  expect((await screen.findByRole("alert")).textContent).toContain("That state is an environment now. Change it in Build.");
  cleanup();
  show({ ...record, status: "in_code", ownership: { status: "codable", environment_id: "e2" } });
  ask();
  expect(location.hash).toBe("#/infra/build/e2");
  expect(sent).toHaveLength(1);
});

it("proposes first when the split is out of date, and accepts a state it has to itself", async () => {
  const sent: string[] = [];
  let status = "out_of_date";
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0].replace("/api/infra/", "");
    if (init?.method && init.method !== "GET") {
      sent.push(path);
      if (path === "split") status = "running";
      return answer({ id: "run1", status: "done", states: [{ state_id: "one", step: "done", message: null, environment_id: "e3" }] });
    }
    if (path !== "split") return answer({ resource: { ...record, state_id: "one" } });
    const now = status;
    if (status === "running") status = "ready";
    return answer({ status: now, states: [{ id: "one", count: 1, accepted: false }] });
  }));
  show();
  ask();
  await waitFor(() => expect(location.hash).toBe("#/infra/build/e3"), { timeout: 6000 });
  expect(sent).toEqual(["split", "split/accept", "codify/adopt"]);
}, 10_000);

it("is not offered for what the cloud made", () => {
  show({ ...record, ownership: { status: "cloud_made", environment_id: null } });
  expect(screen.queryByRole("button")).toBeNull();
});


it("writes the accepted state it is in, with that state's other members, and opens the plan editor", async () => {
  const sent = api({ accepted: true });
  show({ ...record, state_id: "dns" });
  ask();
  await waitFor(() => expect(location.hash).toBe("#/infra/build/e1"));
  expect(sent).toEqual([{ path: "codify/adopt", body: { resource_id: "r9", state_id: "dns" } }]);
});

it("takes the next name when a state already has the resource's", async () => {
  const sent = api({ taken: true });
  show();
  ask();
  await waitFor(() => expect(location.hash).toBe("#/infra/build/e1"));
  expect(sent.filter(x => x.path === "split/move").map(x => (x.body as { new_name: string }).new_name)).toEqual(["a-www-shop-example", "a-www-shop-example-2"]);
});

it("sends nothing until the person agrees, and Cancel sends nothing at all", () => {
  const sent = api();
  show();
  fireEvent.click(screen.getByRole("button", { name: "Edit as a plan" }));
  expect(screen.getByRole("dialog", { name: /Write the code for/ }).textContent).toContain("Nothing in the cloud changes");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog", { name: /Write the code for/ })).toBeNull();
  expect(sent).toHaveLength(0);
});
