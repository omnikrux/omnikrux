import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { WhenPicker } from "./WhenPicker";

afterEach(cleanup);

it("a quick choice stays pressed when the picker renders again", () => {
  const props = { kind: "later" as const, address: "a@x.test", onPick: async () => {}, onCancel: () => {} };
  const { rerender } = render(<WhenPicker {...props} />);
  fireEvent.click(screen.getByRole("button", { name: /In one hour/ }));
  expect(screen.getByRole("button", { name: /In one hour/ }).getAttribute("aria-pressed")).toBe("true");
  rerender(<WhenPicker {...props} now={new Date(Date.now() + 5000)} />);
  expect(screen.getByRole("button", { name: /In one hour/ }).getAttribute("aria-pressed")).toBe("true");
});
