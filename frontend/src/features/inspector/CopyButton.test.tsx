import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CopyButton } from "./CopyButton";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("CopyButton", () => {
  it("only carries the failed face after a failed copy, so the button at rest is no wider than Copied", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockRejectedValue(new Error("no")) } });
    const { container } = render(<CopyButton text="x" />);
    expect(container.textContent).not.toMatch(/Couldn't copy/);
    fireEvent.click(screen.getByRole("button"));
    await waitFor(() => expect(container.textContent).toMatch(/Couldn't copy/));
  });
});
