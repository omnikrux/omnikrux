import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ThemeSection } from "./ThemeSection";
import { applyTheme, savedTheme, THEME_KEY } from "../../design/theme";

afterEach(() => { cleanup(); localStorage.clear(); document.documentElement.removeAttribute("data-theme"); });

it("is dark by default, with no attribute", () => {
  render(<ThemeSection />);
  expect(screen.getByRole("radio", { name: "Dark" }).getAttribute("aria-checked")).toBe("true");
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
});

it("sets data-theme on the page and remembers Light in this browser", () => {
  render(<ThemeSection />);
  fireEvent.click(screen.getByRole("radio", { name: "Light" }));
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  expect(localStorage.getItem(THEME_KEY)).toBe("light");
  expect(savedTheme()).toBe("light");
  fireEvent.click(screen.getByRole("radio", { name: "Dark" }));
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  expect(localStorage.getItem(THEME_KEY)).toBeNull();
});

it("System follows the device", () => {
  const was = window.matchMedia;
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof matchMedia;
  try { applyTheme("system"); expect(document.documentElement.getAttribute("data-theme")).toBe("light"); } finally { window.matchMedia = was; }
});

it("arrow keys move the choice, and only the chosen radio is in the tab order", () => {
  render(<ThemeSection />);
  const dark = screen.getByRole("radio", { name: "Dark" });
  expect(dark.tabIndex).toBe(0);
  expect(screen.getByRole("radio", { name: "Light" }).tabIndex).toBe(-1);
  fireEvent.keyDown(dark, { key: "ArrowRight" });
  expect(screen.getByRole("radio", { name: "Light" }).getAttribute("aria-checked")).toBe("true");
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
});
