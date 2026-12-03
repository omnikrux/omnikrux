import { afterEach, expect, it } from "vitest";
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
