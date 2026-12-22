import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { PanelFailure } from "./PanelState";

afterEach(cleanup);

it("says the panel can't be read when the service itself did not answer", () => {
  render(<PanelFailure kind="error" reason="Monitoring is not responding." />);
  expect(screen.getByRole("heading", { name: "Can't read this panel" })).toBeTruthy();
});

it("keeps Query error when the source refused the query", () => {
  render(<PanelFailure kind="error" reason="parse error at line 1" />);
  expect(screen.getByRole("heading", { name: "Query error" })).toBeTruthy();
});
