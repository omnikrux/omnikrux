import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { HowToGet } from "./HowToGet";

const steps = [{ text: "Open the page.", link: ["Maker page", "https://example.com/x"] as [string, string] }, { text: "Run this.", command: "kubectl get pods" }];

describe("HowToGet", () => {
  beforeEach(() => localStorage.clear());
  afterEach(cleanup);
  it("is open the first time and stays as it was left", async () => {
    render(<HowToGet id="t" steps={steps} docs="https://omnikrux.com/docs/user/kubernetes" />);
    expect(screen.getByLabelText("How to get this").hasAttribute("open")).toBe(true);
    expect(screen.getByRole("link", { name: "Maker page" }).getAttribute("href")).toBe("https://example.com/x");
    expect(screen.getByRole("button", { name: "Copy command 2" })).toBeTruthy();
    const box = screen.getByLabelText("How to get this") as HTMLDetailsElement;
    box.open = false;
    fireEvent(box, new Event("toggle"));
    await waitFor(() => expect(localStorage.getItem("okx-howto-t")).toBe("folded"));
    cleanup();
    render(<HowToGet id="t" steps={steps} />);
    expect(screen.getByLabelText("How to get this").hasAttribute("open")).toBe(false);
  });
});
