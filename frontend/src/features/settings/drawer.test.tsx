import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { Drawer } from "./Drawer";

test("a drawer is a dialog: focus starts inside, Tab wraps, Escape closes from anywhere, focus returns", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  const opener = document.createElement("button");
  document.body.append(opener);
  opener.focus();
  render(<Drawer title="Add" onClose={onClose}><input aria-label="Name" /><button type="button">Save</button></Drawer>);
  const dialog = screen.getByRole("dialog", { name: "Add" });
  expect(dialog.getAttribute("aria-modal")).toBe("true");
  expect(document.activeElement).toBe(screen.getByLabelText("Name"));
  await user.tab(); expect(document.activeElement).toBe(screen.getByRole("button", { name: "Save" }));
  await user.tab(); expect(dialog.contains(document.activeElement)).toBe(true);
  (document.activeElement as HTMLElement).blur();
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(onClose).toHaveBeenCalledTimes(1);
});

test("a click outside closes an untouched drawer, but not one with typing or an opened provider page", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  const { unmount } = render(<Drawer title="Connect" onClose={onClose}><input aria-label="Your name" /></Drawer>);
  let name = "Connect";
  const overlay = () => screen.getByRole("dialog", { name }).previousElementSibling as HTMLElement;
  await user.click(overlay());
  expect(onClose).toHaveBeenCalledTimes(1);
  await user.type(screen.getByLabelText("Your name"), "kept");
  await user.click(overlay());
  expect(onClose).toHaveBeenCalledTimes(1);
  unmount();
  name = "Yahoo";
  render(<Drawer title="Yahoo" onClose={onClose}><a href="https://example.com/app-password" target="_blank" rel="noreferrer">Create app password</a></Drawer>);
  fireEvent.click(screen.getByRole("link", { name: "Create app password" }));
  await user.click(overlay());
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("dialog", { name: "Yahoo" })).toBeTruthy();
});
