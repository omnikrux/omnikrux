import { lazy } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

afterEach(cleanup);
import { ViewBoundary } from "./lazyView";

it("keeps an import failure in the destination and explains how to recover", async () => {
  let reject!: (error: Error) => void;
  const gate = new Promise<{ default: () => null }>((_, fail) => { reject = fail; });
  const View = lazy(() => gate);
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  try {
    render(<ViewBoundary label="settings"><View /></ViewBoundary>);
    expect(screen.getByRole("status").textContent).toBe("Loading settings…");
    await act(async () => reject(new Error("chunk missing")));
    expect(screen.getByRole("alert").textContent).toBe("Couldn't load settings. Reload the page.");
  } finally { log.mockRestore(); }
});

it("an overlay that cannot load says so where it sits, can be dismissed, and shows nothing while loading", async () => {
  let reject!: (error: Error) => void;
  const View = lazy(() => new Promise<{ default: () => null }>((_, fail) => { reject = fail; }));
  const onClose = vi.fn();
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  try {
    render(<ViewBoundary label="the commands" overlay={{ className: "x", onClose }}><View /></ViewBoundary>);
    expect(screen.queryByRole("status")).toBeNull();
    await act(async () => reject(new Error("chunk missing")));
    expect(screen.getByRole("alert").textContent).toBe("Couldn't load the commands. Reload the page. Dismiss");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onClose).toHaveBeenCalled();
  } finally { log.mockRestore(); }
});
