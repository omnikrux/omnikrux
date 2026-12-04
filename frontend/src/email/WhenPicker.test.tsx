import { afterEach, expect, it, vi } from "vitest";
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

it("a past date is refused and cannot be confirmed", () => {
  const onPick = vi.fn(async () => {});
  const { container } = render(<WhenPicker kind="snooze" onPick={onPick} onCancel={() => {}} />);
  fireEvent.change(container.querySelector('input[type="date"]')!, { target: { value: "2020-01-02" } });
  expect(screen.getByText("Pick a time in the future.")).toBeTruthy();
  const go = screen.getByRole("button", { name: /^Snooze until/ }) as HTMLButtonElement;
  expect(go.disabled).toBe(true);
  fireEvent.click(go);
  expect(onPick).not.toHaveBeenCalled();
});
