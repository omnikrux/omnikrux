import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BackupsCard, nextBackup } from "./BackupsCard";
import { calls, fakeHub, refusal } from "../../test/fakeHub";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const wrap = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><BackupsCard /></QueryClientProvider>);
const app = (id: string, extra = {}) => ({ app: id, last_backup: null, last_restore_test: null, failed_at: null, message: null, ...extra });
const body = (plan = { every: "off", hour: 3, keep: 3 }, apps = [app("hub")], version = "v1") => ({ plan, version, apps });

it("says plainly that the copies are on the same disk and hold no secret key", async () => {
  fakeHub({ "GET /backups": body() });
  wrap();
  expect(await screen.findByText(/same disk as the data/)).toBeTruthy();
  expect(screen.getByText(/secret key is not in them/)).toBeTruthy();
});

it("off: turning it on saves the plan with the version it started from", async () => {
  let now: unknown = body();
  const f = fakeHub({ "GET /backups": () => now, "PUT /backups": () => (now = body({ every: "day", hour: 3, keep: 3 }, [app("hub", { last_backup: "2026-12-25T03:00:00Z" })], "v2")) });
  wrap();
  await userEvent.selectOptions(await screen.findByLabelText(/^Back up/), "day");
  await userEvent.click(screen.getByRole("button", { name: "Save backups" }));
  expect(await screen.findByText(/last backup/)).toBeTruthy();
  expect(calls(f, "PUT /backups")[0][1]).toMatchObject({ body: JSON.stringify({ every: "day", hour: 3, keep: 3, version: "v1" }) });
});

it("an app that never ran says so, and one that failed shows why until a run works", async () => {
  fakeHub({ "GET /backups": body({ every: "day", hour: 3, keep: 3 }, [app("hub"), app("email", { failed_at: "2026-12-25T03:00:00Z", message: "Not enough free space for a backup: it needs about 120 MB." })]) });
  wrap();
  expect((await screen.findAllByText(/no backup yet, no restore test yet/)).length).toBe(2);
  expect(screen.getByRole("alert").textContent).toContain("Not enough free space");
});

it("shows the hub's reason when somebody else changed the plan", async () => {
  fakeHub({ "GET /backups": body(), "PUT /backups": refusal(409, "changed", "This was changed by someone else since you opened it.") });
  wrap();
  await userEvent.selectOptions(await screen.findByLabelText(/^Back up/), "week");
  await userEvent.click(screen.getByRole("button", { name: "Save backups" }));
  expect(await screen.findByText(/changed by someone else/)).toBeTruthy();
});

it("shows an error when the plan cannot be read, with a retry", async () => {
  fakeHub({ "GET /backups": refusal(500, "x", "The hub did not answer.") });
  wrap();
  await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
});

it("next backup: the coming run in UTC, Sunday for weekly, nothing while off", () => {
  const wed = new Date("2026-12-23T10:00:00Z");
  expect(nextBackup({ every: "off", hour: 3, keep: 3 }, wed)).toBeNull();
  expect(nextBackup({ every: "day", hour: 3, keep: 3 }, wed)?.toISOString()).toBe("2026-12-24T03:00:00.000Z");
  expect(nextBackup({ every: "day", hour: 12, keep: 3 }, wed)?.toISOString()).toBe("2026-12-23T12:00:00.000Z");
  expect(nextBackup({ every: "week", hour: 3, keep: 3 }, wed)?.toISOString()).toBe("2026-12-27T03:00:00.000Z");
  expect(nextBackup({ every: "week", hour: 3, keep: 3 }, new Date("2026-12-27T04:00:00Z"))?.toISOString()).toBe("2027-01-03T03:00:00.000Z");
});

it("shows the next backup after saving, and hides the time while off", async () => {
  fakeHub({ "GET /backups": body() });
  wrap();
  await screen.findByLabelText(/^Back up/);
  expect(screen.queryByLabelText("At")).toBeNull();
  expect(screen.queryByText(/Next planned backup/)).toBeNull();
  cleanup();
  fakeHub({ "GET /backups": body({ every: "day", hour: 3, keep: 3 }) });
  wrap();
  expect(await screen.findByText(/Next planned backup:/)).toBeTruthy();
  expect(screen.getByLabelText("At")).toBeTruthy();
});
