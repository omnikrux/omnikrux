import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { AccountAlerts } from "./AccountAlerts";
import { account } from "./test/fakeEmailApi";

afterEach(cleanup);

it("the stale alert text does not change with the minute count", () => {
  const a = account({ status: { phase: "done", updated_at: new Date(Date.now() - 600000).toISOString(), stale: true, problem: null } });
  const at = (ms: number) => render(<AccountAlerts accounts={[a]} now={new Date(Date.now() + ms)} onTry={() => {}} onSettings={() => {}} />);
  const first = at(0);
  const text1 = screen.getByRole("alert").textContent;
  first.unmount();
  at(120000);
  expect(screen.getByRole("alert").textContent).toBe(text1);
  expect(screen.getByRole("status").textContent).toMatch(/minutes/);
});

describe("accountsEvery", () => {
  it("is fast only while an account is on its first pass, else a slow fallback", async () => {
    const { accountsEvery, ACCOUNTS_FAST_MS, ACCOUNTS_SLOW_MS } = await import("./AccountAlerts");
    const { account } = await import("./test/fakeEmailApi");
    const fresh = account({ status: { updated_at: null, problem: null } as never });
    const done = account({ status: { updated_at: "2026-12-04T10:00:00Z", problem: null } as never });
    expect(accountsEvery([fresh])).toBe(ACCOUNTS_FAST_MS);
    expect(accountsEvery([done])).toBe(ACCOUNTS_SLOW_MS);
    expect(accountsEvery(undefined)).toBe(ACCOUNTS_SLOW_MS);
    expect(ACCOUNTS_SLOW_MS).toBeGreaterThanOrEqual(60000);
  });
});

it("says a long wait in hours and days, not minutes", async () => {
  const { howLong, updatedText } = await import("./AccountAlerts");
  expect([1, 5, 59, 60, 419, 1439, 1440, 3000].map((m) => howLong(m))).toEqual(["1 minute", "5 minutes", "59 minutes", "1 hour", "7 hours", "24 hours", "1 day", "2 days"]);
  const a = account({ status: { phase: "done", updated_at: new Date(Date.now() - 419 * 60000).toISOString(), stale: false, problem: null } });
  expect(updatedText(a, new Date())).toBe("Updated 7 hours ago");
});
