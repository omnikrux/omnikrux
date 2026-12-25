import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ChannelsSection, clock } from "./ChannelsSection";
import type { Channel } from "./api/hubAccounts";
import { calls, fakeHub, refusal } from "../../test/fakeHub";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const wrap = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ChannelsSection /></QueryClientProvider>);
const ch = (over: Partial<Channel>): Channel => ({ id: "ch_x", kind: "slack", name: "#it-alerts", builtin: false, is_default: false, settings: {}, secret_set: { webhook_url: true }, last_ok: null, last_message: null, last_sent_at: null, ...over });
const base = [ch({ id: "ch_omnikrux", kind: "omnikrux", name: "OmniKrux", builtin: true, is_default: true, secret_set: {} }), ch({ id: "ch_slack" })];

it("lists channels as rows, marks the default and keeps the built in one fixed", async () => {
  fakeHub({ "GET /channels": { channels: base, default_id: "ch_omnikrux" } });
  wrap();
  const builtin = await screen.findByText("OmniKrux (always on)");
  const row = within(builtin.closest<HTMLElement>("[role=listitem]")!);
  expect(row.getByText("Default")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Make #it-alerts the default" })).toBeTruthy();
  expect(row.queryByRole("button", { name: /More for|Remove|Edit/ })).toBeNull();
  expect(row.getByText("Not tested yet")).toBeTruthy();
});

it("makes another channel the default", async () => {
  const f = fakeHub({ "GET /channels": { channels: base, default_id: "ch_omnikrux" }, "POST /channels/ch_slack/default": { default_id: "ch_slack" } });
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "Make #it-alerts the default" }));
  await waitFor(() => expect(calls(f, "POST /channels/ch_slack/default")).toHaveLength(1));
});

it("Send test shows the result with its time, and a failure with its reason", async () => {
  fakeHub({ "GET /channels": { channels: base, default_id: "ch_omnikrux" }, "POST /channels/ch_slack/test": { ok: false, message: "Slack answered 404", sent_at: "2026-12-02T09:12:00Z" } });
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "Send test to #it-alerts" }));
  const row = within((await screen.findByText("Failed")).closest<HTMLElement>("[role=listitem]")!);
  expect(row.getByText(/\d\d:\d\d.*Slack answered 404/)).toBeTruthy();
});

it("a test answer older than the refetched list gives way to the list", async () => {
  const newer = [base[0], ch({ id: "ch_slack", last_ok: true, last_sent_at: "2026-12-02T10:00:00Z" })];
  fakeHub({ "GET /channels": { channels: newer, default_id: "ch_omnikrux" }, "POST /channels/ch_slack/test": { ok: false, message: "old", sent_at: "2026-12-02T09:12:00Z" } });
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "Send test to #it-alerts" }));
  await waitFor(() => expect(screen.getAllByText("Delivered").length).toBe(1));
  expect(screen.queryByText("Failed")).toBeNull();
});

it("clock shows the date when the day is not today", () => {
  expect(clock(new Date().toISOString())).toMatch(/^\d\d:\d\d$/);
  expect(clock("2020-03-04T09:12:00Z")).toMatch(/Mar.*\d\d:\d\d|\d.*\d\d:\d\d/);
  expect(clock("2020-03-04T09:12:00Z").length).toBeGreaterThan(5);
});

it("adds a Slack channel with the secret in secrets, and shows a refusal", async () => {
  const f = fakeHub({
    "GET /channels": { channels: base, default_id: "ch_omnikrux" },
    "POST /channels": refusal(422, "bad_webhook_url", "Use a Slack webhook address that starts with https://hooks.slack.com/."),
  });
  wrap();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Add a channel" }));
  const form = within(await screen.findByRole("dialog", { name: "Add a channel" }));
  await user.type(form.getByLabelText("Name"), "#ops");
  await user.type(form.getByLabelText("Slack webhook URL"), "https://example.org/x");
  await user.click(form.getByRole("button", { name: "Add channel" }));
  expect((await form.findByRole("alert")).textContent).toContain("hooks.slack.com");
  expect(JSON.parse(String(calls(f, "POST /channels")[0][1]!.body))).toEqual({ kind: "slack", name: "#ops", settings: {}, secrets: { webhook_url: "https://example.org/x" } });
});

it("a stored optional token can be removed, and an empty optional field is not sent", async () => {
  const ntfy = ch({ id: "ch_ntfy", kind: "ntfy", name: "phone", settings: { topic: "ops" }, secret_set: { token: true } });
  const f = fakeHub({ "GET /channels": { channels: [base[0], ntfy], default_id: "ch_omnikrux" }, "PATCH /channels/ch_ntfy": ntfy });
  wrap();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "More for phone" }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const form = within(await screen.findByRole("dialog", { name: "Edit phone" }));
  await user.click(form.getByLabelText("Remove the stored value"));
  await user.click(form.getByRole("button", { name: "Save channel" }));
  await waitFor(() => expect(calls(f, "PATCH /channels/ch_ntfy")).toHaveLength(1));
  expect(JSON.parse(String(calls(f, "PATCH /channels/ch_ntfy")[0][1]!.body))).toEqual({ settings: {}, secrets: { token: "" } });
});

it("remove asks first with focus on Cancel", async () => {
  const f = fakeHub({ "GET /channels": { channels: base, default_id: "ch_omnikrux" }, "DELETE /channels/ch_slack": { status: 204 } });
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "More for #it-alerts" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Remove" }));
  const dialog = within(await screen.findByRole("alertdialog"));
  await waitFor(() => expect(document.activeElement).toBe(dialog.getByRole("button", { name: "Cancel" })));
  expect(calls(f, "DELETE /channels/ch_slack")).toHaveLength(0);
  await userEvent.click(dialog.getByRole("button", { name: "Remove channel" }));
  await waitFor(() => expect(calls(f, "DELETE /channels/ch_slack")).toHaveLength(1));
});

it("ntfy starts with the default server, not required, and switching kind clears an old error", async () => {
  fakeHub({
    "GET /channels": { channels: base, default_id: "ch_omnikrux" },
    "POST /channels": refusal(422, "bad_webhook_url", "Use a Slack webhook address."),
  });
  wrap();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Add a channel" }));
  const form = within(await screen.findByRole("dialog", { name: "Add a channel" }));
  await user.type(form.getByLabelText("Name"), "#ops");
  await user.type(form.getByLabelText("Slack webhook URL"), "https://example.org/x");
  await user.click(form.getByRole("button", { name: "Add channel" }));
  await form.findByRole("alert");
  await user.selectOptions(form.getByLabelText("Kind"), "ntfy");
  expect(form.queryByRole("alert")).toBeNull();
  const server = form.getByLabelText("ntfy server") as HTMLInputElement;
  expect(server.value).toBe("https://ntfy.sh");
  expect(server.required).toBe(false);
});

it("gives focus back to the Remove button after Escape and after Cancel", async () => {
  fakeHub({ "GET /channels": { channels: base, default_id: "ch_omnikrux" } });
  wrap();
  const open = async () => { const b = await screen.findByRole("button", { name: "More for #it-alerts" }); await userEvent.click(b); await userEvent.click(await screen.findByRole("menuitem", { name: "Remove" })); return b; };
  let trigger = await open();
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(document.activeElement).toBe(trigger));
  trigger = await open();
  await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(document.activeElement).toBe(trigger));
});

it("each new kind shows its own fields and sends the shape the hub wants", async () => {
  const f = fakeHub({ "GET /channels": { channels: base, default_id: "ch_omnikrux" }, "POST /channels": ch({ id: "ch_new" }) });
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: "Add a channel" }));
  const kind = screen.getByLabelText("Kind");
  await userEvent.selectOptions(kind, "telegram");
  await userEvent.type(screen.getByLabelText("Name"), "Phone");
  await userEvent.type(screen.getByLabelText("Chat id"), "-100123");
  await userEvent.type(screen.getByLabelText("Bot token"), "123456:abc");
  await userEvent.click(screen.getByRole("button", { name: "Add channel" }));
  await waitFor(() => expect(calls(f, "POST /channels")).toHaveLength(1));
  expect(JSON.parse(String((calls(f, "POST /channels")[0][1] as RequestInit).body))).toEqual({ kind: "telegram", name: "Phone", settings: { chat_id: "-100123" }, secrets: { token: "123456:abc" } });
});

it("editing a Matrix channel never shows the saved token", async () => {
  const matrix = ch({ id: "ch_mx", kind: "matrix", name: "Room", settings: { server: "https://m.example.com", room: "!r:x" }, secret_set: { token: true } });
  fakeHub({ "GET /channels": { channels: [...base, matrix], default_id: "ch_omnikrux" } });
  wrap();
  await userEvent.click(await screen.findByRole("button", { name: /More for Room/ }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const token = screen.getByLabelText(/Access token/) as HTMLInputElement;
  expect(token.value).toBe("");
  expect(token.placeholder).toMatch(/Set/);
  expect((screen.getByLabelText("Room id") as HTMLInputElement).value).toBe("!r:x");
});
