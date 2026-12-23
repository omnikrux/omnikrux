import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Coverage } from "./Coverage";

afterEach(cleanup);

describe("Coverage", () => {
  it("counts what was read and says what was not, with a link to each", () => {
    const open = vi.fn();
    render(<Coverage total={5} noun="source" when="2 min ago" gaps={[
      { name: "loki", kind: "unreachable", href: "#/loki" }, { name: "prom", kind: "unreachable", onOpen: open }, { name: "tempo", kind: "never" },
    ]} />);
    expect(screen.getByRole("status").textContent).toContain("2 of 5 sources read, 2 unreachable, 1 not read yet");
    expect(screen.getByText("Last read 2 min ago")).toBeTruthy();
    expect(screen.getByRole("link", { name: "loki" }).getAttribute("href")).toBe("#/loki");
    fireEvent.click(screen.getByRole("button", { name: "prom" }), { ctrlKey: true });
    expect(open).toHaveBeenCalledWith(true);
  });

  it("draws no marks for one or two sources: the words already say it", () => {
    const { container, rerender } = render(<Coverage total={2} noun="app" gaps={[]} />);
    expect(container.querySelector("i")).toBeNull();
    rerender(<Coverage total={3} noun="app" gaps={[]} />);
    expect(container.querySelectorAll("i").length).toBe(3);
  });

  it("counts a partly read source as read, but says so", () => {
    render(<Coverage total={2} noun="place" gaps={[{ name: "azure", kind: "partly", why: "no MFA licence" }]} />);
    expect(screen.getByRole("status").textContent).toContain("2 of 2 places read, 1 partly read");
    expect(screen.getByText(/no MFA licence/)).toBeTruthy();
  });

  it("shows nothing when there is nothing to read", () => {
    const { container } = render(<Coverage total={0} noun="source" gaps={[]} />);
    expect(container.textContent).toBe("");
  });
});

it("a line that stands for several sources counts all of them", () => {
  render(<Coverage total={9} noun="source" gaps={[{ name: "2 clusters", kind: "failed", n: 2 }, { name: "prod", kind: "unreachable" }]} />);
  expect(screen.getByRole("status").textContent).toBe("6 of 9 sources read, 1 unreachable, 2 could not be read");
});
