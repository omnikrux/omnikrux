import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AssistantSettings, Steps } from "./Settings";
import { hubApp, hubFixture } from "../test/hubApps";

const put = vi.fn(), post = vi.fn(), patch = vi.fn();
const provider = { id: "p1", kind: "openai_compatible", name: "Acme AI", base_url: "https://api.acme.example/v1", scope: "team", owner: null, roles: null, has_key: true, key_last4: "1234", local: false, on_network: false, data_allow: [], mail_consent: null, cap_tokens: null, cap_per: "everyone", enabled: true, checked_at: null, check_error: null, models: [], usage: null };
const stored: { retention_days?: number; oldest_chat?: string | null } = {};
const tokenRows: unknown[] = [], del = vi.fn(), broken = { connections: false, personal: false };
vi.mock("../api/http", () => ({
  getJson: vi.fn(async (url: string) => url.includes("/connections") ? (broken.connections ? Promise.reject(new Error("down")) : [ { token_id: "t1", client: "Claude Code", groups: ["read:kubernetes", "changes"] }]) : url.includes("/providers") ? { personal_keys: broken.personal, providers: [provider] } : url.includes("/api/hub/my-tokens") ? tokenRows : url.includes("/usage") ? { month: "2026-12", usage: [] } : url.includes("/settings") ? { personal_keys: false, team_instructions: "", retention_days: 0, ...stored } : { instructions: "" }),
  postJson: (...a: unknown[]) => post(...a), putJson: (...a: unknown[]) => put(...a), patchJson: (...a: unknown[]) => patch(...a), deleteEmpty: (...a: unknown[]) => del(...a),
  failure: (e: unknown) => (e as Error).message, HttpError: class extends Error {},
}));
const grants = [{ role: "admin", app: "omnikrux", scope: null }, { role: "admin", app: "assistant", scope: null }];
vi.mock("../api/session", () => ({ useMe: () => ({ data: { grants } }) }));
const can = vi.fn((..._a: unknown[]) => true);
vi.mock("../api/useCan", () => ({ canDo: (...a: unknown[]) => can(...a), anyGrant: (g: { app: string; role: string }[]) => g.some((x) => x.app === "omnikrux" && x.role === "admin") }));
vi.mock("../features/inspector/CopyButton", () => ({ CopyButton: ({ label = "Copy" }: { label?: string }) => <button type="button">{label}</button> }));
afterEach(() => { tokenRows.length = 0; broken.connections = false; broken.personal = false; cleanup(); put.mockReset(); post.mockReset(); can.mockReturnValue(true); });
const page = () => render(<AssistantSettings />, { wrapper: ({ children }) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider> });

it("keeps mail and calendar data off when the pop-up is cancelled, and names the provider, its host and what is sent", async () => {
  page();
  fireEvent.click(await screen.findByRole("switch", { name: /May read mail and calendar for Acme AI/ }));
  const dlg = await screen.findByRole("alertdialog");
  expect(within(dlg).getByText(/api\.acme\.example/)).toBeTruthy();
  expect(within(dlg).getByText(/mail and calendar items/)).toBeTruthy();
  fireEvent.click(within(dlg).getByRole("button", { name: "Keep it off" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(put).not.toHaveBeenCalled();
  expect((screen.getByRole("switch", { name: /May read mail and calendar for Acme AI/ }) as HTMLInputElement).checked).toBe(false);
});

it("turns it on only after the person confirms", async () => {
  page();
  fireEvent.click(await screen.findByRole("switch", { name: /May read mail and calendar for Acme AI/ }));
  const dlg = await screen.findByRole("alertdialog");
  fireEvent.click(within(dlg).getByRole("button", { name: "Send mail and calendar data to Acme AI" }));
  await waitFor(() => expect(put).toHaveBeenCalledWith("/api/assistant/providers/p1/consent", { given: true }));
});

it("says that keeping conversations for 0 days keeps nothing and deletes the stored ones", async () => {
  page();
  expect(await screen.findByText("0 keeps nothing: new chats are not saved, and every stored conversation of everyone is deleted.")).toBeTruthy();
});

it("asks before saving 0 deletes every stored chat, with Cancel focused", async () => {
  page();
  const days = await screen.findByRole("spinbutton", { name: /Keep conversations/ });
  // The stored value is 0, so go up first: only a lower number deletes.
  put.mockResolvedValue({ personal_keys: false, team_instructions: "", retention_days: 30 });
  const save = screen.getByRole("button", { name: "Save rules" }) as HTMLButtonElement;
  // Typed again until the saved rules have arrived, which replace what was typed.
  await waitFor(() => { fireEvent.change(days, { target: { value: "30" } }); expect(save.disabled).toBe(false); });
  fireEvent.click(save);
  await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  fireEvent.change(days, { target: { value: "0" } });
  fireEvent.click(screen.getByRole("button", { name: "Save rules" }));
  const dlg = await screen.findByRole("alertdialog");
  expect(dlg.textContent).toContain("Every stored conversation of everyone is deleted");
  const cancel = within(dlg).getByRole("button", { name: "Cancel" });
  expect(document.activeElement).toBe(cancel);
  fireEvent.click(cancel);
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(put).toHaveBeenCalledTimes(1);
});

it.each([
  ["an old chat", "2020-01-01T00:00:00Z", true],
  ["only new chats", new Date().toISOString(), false],
  ["no chats", null, false],
  ["a server that does not say", undefined, true],
])("asks before a shorter time only when it deletes something: %s", async (_, oldest_chat, asks) => {
  Object.assign(stored, { retention_days: 30, oldest_chat });
  put.mockResolvedValue({ personal_keys: false, team_instructions: "", retention_days: 7 });
  page();
  const days = await screen.findByRole("spinbutton", { name: /Keep conversations/ });
  await waitFor(() => expect((days as HTMLInputElement).value).toBe("30"));
  fireEvent.change(days, { target: { value: "7" } });
  fireEvent.click(screen.getByRole("button", { name: "Save rules" }));
  if (asks) expect((await screen.findByRole("alertdialog")).textContent).toContain("nothing new for 7 days");
  else await waitFor(() => expect(put).toHaveBeenCalled());
  expect(screen.queryByRole("alertdialog") !== null).toBe(asks);
  delete stored.retention_days; delete stored.oldest_chat;
});

it("shows the connection token once, with the setup filled in", async () => {
  post.mockResolvedValue({ token: "okx_secret_value" });
  page();
  fireEvent.change(await screen.findByRole("textbox", { name: /^Name/ }), { target: { value: "Laptop Claude Code" } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  const setup = await screen.findByLabelText("Setup");
  expect(setup.textContent).toContain("claude mcp add --scope user --transport http omnikrux");
  expect(screen.getByText(/Using omnikrux, which pods are failing\?/)).toBeTruthy();
  expect(setup.textContent).toContain("Bearer okx_secret_value");
  expect(post).toHaveBeenCalledWith("/api/hub/my-tokens", { name: "Laptop Claude Code", expires_in_days: 90 });
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  expect(screen.queryByText(/okx_secret_value/)).toBeNull();
  expect(screen.queryByLabelText("Setup")).toBeNull();
});

it("shows the switches and revokes the hub token before it forgets the connection", async () => {
  tokenRows.push({ id: "t1", name: "Laptop", expires_at: "2999-01-01T00:00:00Z", revoked_at: null, last_used_at: null, grants: [{ app: "assistant" }] });
  del.mockResolvedValue(undefined);
  page();
  expect((await screen.findByText(/Claude Code\./)).textContent).toContain("Never used");
  fireEvent.click(screen.getByRole("button", { name: "Remove Laptop" }));
  fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(del).toHaveBeenCalledTimes(2));
  expect(del.mock.calls.map(c => c[0])).toEqual(["/api/hub/my-tokens/t1", "/api/assistant/connections/t1"]);
  tokenRows.length = 0;
});

it("takes away the setup text when its connection is removed", async () => {
  post.mockResolvedValue({ token: "okx_gone", id: "t1" });
  del.mockResolvedValue(undefined);
  tokenRows.push({ id: "t1", name: "Laptop", expires_at: "2999-01-01T00:00:00Z", revoked_at: null, last_used_at: null, grants: [{ app: "assistant" }] });
  page();
  fireEvent.change(await screen.findByRole("textbox", { name: /^Name/ }), { target: { value: "Laptop" } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  await screen.findByLabelText("Setup");
  fireEvent.click(screen.getByRole("button", { name: "Remove Laptop" }));
  fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(screen.queryByLabelText("Setup")).toBeNull());
});

it("lets a person who is not an administrator connect an agent, and shows the cap message", async () => {
  grants.splice(0, grants.length, { role: "operator", app: "assistant", scope: null });
  post.mockRejectedValue(new Error("You have 10 connected agents. Remove one first."));
  page();
  fireEvent.change(await screen.findByRole("textbox", { name: /^Name/ }), { target: { value: "Desk" } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  expect((await screen.findByRole("alert")).textContent).toContain("You have 10 connected agents");
  expect(screen.queryByText(/administrator/)).toBeNull();
  grants.splice(0, grants.length, { role: "admin", app: "omnikrux", scope: null }, { role: "admin", app: "assistant", scope: null });
});

const agent = () => tokenRows.push({ id: "t1", name: "Laptop", expires_at: "2999-01-01T00:00:00Z", revoked_at: null, last_used_at: null, grants: [{ app: "assistant" }] });

it("sends the whole switch list through the PUT when one is flipped", async () => {
  agent(); put.mockResolvedValue({});
  page();
  const group = await screen.findByRole("group", { name: "What Laptop may do" });
  expect((within(group).getByRole("checkbox", { name: "Read Kubernetes" }) as HTMLInputElement).checked).toBe(true);
  expect((within(group).getByRole("checkbox", { name: "Read Email" }) as HTMLInputElement).checked).toBe(false);
  fireEvent.click(within(group).getByRole("checkbox", { name: "Read Email" }));
  await waitFor(() => expect(put).toHaveBeenCalledWith("/api/assistant/connections/t1", { client: "Claude Code", groups: ["changes", "read:email", "read:kubernetes"], version: "none" }));
  fireEvent.click(within(group).getByRole("checkbox", { name: "Read Kubernetes" }));
  await waitFor(() => expect(put).toHaveBeenLastCalledWith("/api/assistant/connections/t1", { client: "Claude Code", groups: ["changes"], version: "none" }));
  tokenRows.length = 0;
});

it("shows a flip at once, keeps the other boxes usable and sends the flips in order, each with the stamp of the one before", async () => {
  agent();
  let first!: (v: unknown) => void;
  put.mockImplementationOnce(() => new Promise(r => { first = r; })).mockResolvedValue({ groups: [], version: "v3" });
  page();
  const group = await screen.findByRole("group", { name: "What Laptop may do" });
  const email = within(group).getByRole("checkbox", { name: "Read Email" }) as HTMLInputElement, kube = within(group).getByRole("checkbox", { name: "Read Kubernetes" }) as HTMLInputElement;
  fireEvent.click(email);
  expect(email.checked).toBe(true);
  expect(kube.disabled).toBe(false);
  fireEvent.click(kube);
  expect(kube.checked).toBe(false);
  expect(email.checked).toBe(true);
  await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
  first({ client: "Claude Code", groups: ["changes", "read:email", "read:kubernetes"], version: "v2" });
  await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
  expect(put).toHaveBeenLastCalledWith("/api/assistant/connections/t1", { client: "Claude Code", groups: ["changes", "read:email"], version: "v2" });
  tokenRows.length = 0;
});

it("puts the box back and says why when the save fails", async () => {
  agent(); put.mockRejectedValue(new Error("The agent was removed."));
  page();
  const group = await screen.findByRole("group", { name: "What Laptop may do" });
  const email = within(group).getByRole("checkbox", { name: "Read Email" }) as HTMLInputElement;
  fireEvent.click(email);
  expect(email.checked).toBe(true);
  expect(await screen.findByText(/The agent was removed/)).toBeTruthy();
  await waitFor(() => expect(email.checked).toBe(false));
  tokenRows.length = 0;
});

it("tells the steps for connecting an agent and for each kind of provider, Ollama with its context length", async () => {
  page();
  expect(await screen.findByRole("list", { name: "Connection steps" })).toBeTruthy();
  cleanup();
  render(<Steps kind="ollama" />);
  expect(screen.getByRole("list", { name: "Setup steps" }).textContent).toMatch(/16k/);
  cleanup();
  render(<Steps kind="anthropic" />);
  expect(screen.getByRole("list", { name: "Setup steps" }).textContent).toMatch(/Key/);
});

it("keeps the change switch off for a person who only reads, and says why", async () => {
  agent(); can.mockImplementation((_g: unknown, app: unknown, role: unknown) => app === "omnikrux" || role !== "operator");
  page();
  const box = await screen.findByRole("checkbox", { name: /Prepare changes/ }) as HTMLInputElement;
  expect(box.checked).toBe(false);
  expect(box.disabled).toBe(true);
  expect(screen.getByText(/Your role only reads/)).toBeTruthy();
  tokenRows.length = 0;
});

it("shows no switches and offers a retry when the connections could not be read", async () => {
  agent(); broken.connections = true;
  page();
  expect(await screen.findByText(/The switches could not be read/)).toBeTruthy();
  expect(screen.queryByRole("group", { name: "What Laptop may do" })).toBeNull();
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
});

it("says where a provider runs from its address and asks for a missing name in words", async () => {
  expect((await import("./Settings")).whereIs({ base_url: "http://127.0.0.1:11434", local: false, on_network: false })).toBe("This machine");
  expect((await import("./Settings")).whereIs({ base_url: "http://10.0.0.5:11434", local: false, on_network: true })).toBe("Your own network");
  expect((await import("./Settings")).whereIs({ base_url: "http://x.example", local: false, on_network: false, reach: "network" })).toBe("Your own network");
  page();
  fireEvent.click(await screen.findByRole("button", { name: "Add a provider" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /OpenAI compatible/ }));
  const dlg = within(screen.getByRole("dialog"));
  fireEvent.change(dlg.getByRole("textbox", { name: /^Name/ }), { target: { value: "" } });
  fireEvent.click(dlg.getByRole("button", { name: "Add and check" }));
  expect(await screen.findByText(/Give it a name/)).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
});

it("own network sends on_network only", async () => {
  post.mockResolvedValue({});
  page();
  fireEvent.click(await screen.findByRole("button", { name: "Add a provider" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /OpenAI compatible/ }));
  expect(screen.getByRole("radio", { name: /A service on the internet/ })).toBeTruthy();
  const dlg = within(screen.getByRole("dialog"));
  fireEvent.change(dlg.getByRole("textbox", { name: /^Name/ }), { target: { value: "Office" } });
  fireEvent.change(dlg.getByRole("textbox", { name: /^Address/ }), { target: { value: "http://10.0.0.5:11434" } });
  fireEvent.click(dlg.getByRole("radio", { name: /On your own network/ }));
  fireEvent.click(dlg.getByRole("button", { name: "Add and check" }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/assistant/providers", expect.objectContaining({ local: false, on_network: true, name: "Office" })));
});

const open = async (tile: RegExp) => {
  fireEvent.click(await screen.findByRole("button", { name: "Add a provider" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: tile }));
  return within(screen.getByRole("dialog"));
};

it("the default Ollama form is on this machine, at host.docker.internal, and sends local and on_network", async () => {
  post.mockResolvedValue({});
  page();
  const dlg = await open(/Ollama/);
  expect((dlg.getByRole("textbox", { name: /^Address/ }) as HTMLInputElement).value).toBe("http://host.docker.internal:11434");
  fireEvent.click(dlg.getByRole("button", { name: "Add and check" }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/assistant/providers", expect.objectContaining({ local: true, on_network: true })));
});

it("a service on the internet sends both false", async () => {
  post.mockResolvedValue({});
  page();
  const dlg = await open(/Anthropic/);
  expect((dlg.getByRole("textbox", { name: /^Address/ }) as HTMLInputElement).value).toBe("https://api.anthropic.com");
  fireEvent.click(dlg.getByRole("button", { name: "Add and check" }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/assistant/providers", expect.objectContaining({ local: false, on_network: false })));
});

it("Choose another kind goes back to the tiles", async () => {
  page();
  const dlg = await open(/Ollama/);
  fireEvent.click(dlg.getByRole("button", { name: "Choose another kind" }));
  expect(await screen.findByRole("button", { name: /LM Studio/ })).toBeTruthy();
});

it("the subscription link closes the drawer first, then moves to Connect your own agent", async () => {
  page();
  fireEvent.click(await screen.findByRole("button", { name: "Add a provider" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Connect your own agent" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("someone who is not an administrator is told who to ask about the team's providers", async () => {
  can.mockImplementation((_g, _a, role) => role !== "admin");
  page();
  expect(await screen.findByText(/Ask an administrator to change the team's providers/)).toBeTruthy();
});

it("someone who is not an administrator is told who can add a server on your own network", async () => {
  can.mockImplementation((_g, _a, role) => role !== "admin");
  broken.personal = true;
  page();
  fireEvent.click(await screen.findByRole("button", { name: "Add a provider" }));
  expect(await screen.findByText(/only an administrator can add one on your own network/)).toBeTruthy();
});

it("an admin adding Ollama for only me still sends where it runs", async () => {
  broken.personal = true;
  post.mockResolvedValue({});
  page();
  const dlg = await open(/Ollama/);
  fireEvent.change(dlg.getByRole("combobox", { name: /^For/ }), { target: { value: "personal" } });
  expect(dlg.getByRole("radio", { name: /On this machine/ })).toBeTruthy();
  fireEvent.click(dlg.getByRole("button", { name: "Add and check" }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/assistant/providers", expect.objectContaining({ scope: "personal", local: true, on_network: true })));
});

it("a member who is not an admin is told an administrator is needed and sends no network reach", async () => {
  can.mockReturnValue(false); broken.personal = true;
  post.mockResolvedValue({});
  page();
  const dlg = await open(/Ollama/);
  expect(dlg.getByText(/has to be added by an administrator/)).toBeTruthy();
  expect(dlg.queryByRole("radio", { name: /On this machine/ })).toBeNull();
  fireEvent.click(dlg.getByRole("button", { name: "Add and check" }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/assistant/providers", expect.objectContaining({ local: false, on_network: false })));
});

it("an admin sets where an existing provider runs from its menu, and a web service has no machine entry", async () => {
  patch.mockResolvedValue({});
  page();
  fireEvent.click(await screen.findByRole("button", { name: /More for Acme AI/ }));
  expect(screen.queryByRole("menuitem", { name: "Runs on this machine" })).toBeNull();
  fireEvent.click(await screen.findByRole("menuitem", { name: "Runs on your own network" }));
  await waitFor(() => expect(patch).toHaveBeenCalledWith(expect.stringContaining("/providers/p1"), { local: false, on_network: true }));
});

it("offers to open the agent terminal when it runs, and shows the command to turn it on when it does not", async () => {
  page();
  expect(await screen.findByText("docker compose --profile agents up -d")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Open" })).toBeNull();
  cleanup();
  hubFixture.current!.apps.push(hubApp("agents"));
  page();
  fireEvent.click(await screen.findByRole("button", { name: "Open" }));
  expect(location.hash).toBe("#/agents");
});

it("shows the agent terminal card to a hub administrator only", async () => {
  const admin = grants.splice(0, grants.length, { role: "admin", app: "assistant", scope: null });
  try {
    page();
    await screen.findByText("Connect your own agent");
    expect(screen.queryByText("Run it inside OmniKrux")).toBeNull();
  } finally { grants.splice(0, grants.length, ...admin); }
});

it("asks before applying until the person turns that off, and confirms each time asking goes off", async () => {
  agent(); put.mockResolvedValue({});
  page();
  const group = await screen.findByRole("group", { name: "What Laptop may do" });
  const applying = within(group).getByRole("checkbox", { name: "Ask me before applying changes" }) as HTMLInputElement;
  expect(applying.checked).toBe(true); // on for an existing connection
  expect(within(group).queryByRole("checkbox", { name: "Ask me before deleting" })).toBeNull();
  fireEvent.click(applying);
  let dlg = await screen.findByRole("alertdialog");
  expect(within(dlg).getByText("This agent will change things in OmniKrux as you, without asking. You find every change in the audit log.")).toBeTruthy();
  fireEvent.click(within(dlg).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(put).not.toHaveBeenCalled();

  fireEvent.click(applying);
  dlg = await screen.findByRole("alertdialog");
  (tokenRows[0] as Record<string, unknown>).asks_apply = false; // what the hub answers next
  fireEvent.click(within(dlg).getByRole("button", { name: "Turn off asking" }));
  await waitFor(() => expect(put).toHaveBeenCalledWith("/api/hub/my-tokens/t1/asks", { apply: false, delete: true }));
  const deleting = await within(group).findByRole("checkbox", { name: "Ask me before deleting" }) as HTMLInputElement;
  expect(deleting.checked).toBe(true);
  fireEvent.click(deleting);
  dlg = await screen.findByRole("alertdialog");
  (tokenRows[0] as Record<string, unknown>).asks_delete = false;
  fireEvent.click(within(dlg).getByRole("button", { name: "Turn off asking" }));
  await waitFor(() => expect(put).toHaveBeenLastCalledWith("/api/hub/my-tokens/t1/asks", { apply: false, delete: false }));
  await waitFor(() => expect(deleting.checked).toBe(false));

  put.mockClear(); // turning asking back on needs no confirmation
  fireEvent.click(within(group).getByRole("checkbox", { name: /^Ask me before applying changes/ }));
  await waitFor(() => expect(put).toHaveBeenCalledWith("/api/hub/my-tokens/t1/asks", { apply: true, delete: false }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
});

it("says why a model's tool setting was not saved", async () => {
  (provider.models as unknown[]).push({ id: "m-1", tools: "native", context: null, overridden: false });
  put.mockRejectedValueOnce(new Error("The provider is not reachable."));
  page();
  fireEvent.change(await screen.findByRole("combobox", { name: "Tools for m-1" }), { target: { value: "none" } });
  expect((await screen.findByRole("alert")).textContent).toBe("The provider is not reachable.");
  (provider.models as unknown[]).length = 0;
});

it("saves a model's price in dollars per million tokens, and an empty box as no price", async () => {
  (provider.models as unknown[]).push({ id: "m-1", tools: "native", context: null, overridden: false, price_in: 2, price_out: null });
  put.mockResolvedValue({});
  page();
  expect(await screen.findByText(/No price, so its cost is not counted/)).toBeTruthy();
  const out = screen.getByRole("spinbutton", { name: "Price out, US dollars per million tokens, for m-1" });
  const save = screen.getByRole("button", { name: "Save price" }) as HTMLButtonElement;
  expect(save.disabled).toBe(true);
  fireEvent.change(out, { target: { value: "0" } });
  fireEvent.change(screen.getByRole("spinbutton", { name: "Price in, US dollars per million tokens, for m-1" }), { target: { value: "" } });
  fireEvent.click(save);
  await waitFor(() => expect(put).toHaveBeenCalledWith("/api/assistant/providers/p1/models/m-1/price", { price_in: null, price_out: 0 }));
  (provider.models as unknown[]).length = 0;
});
