import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ThemeSection } from "./ThemeSection";
import { ACCENT_KEY, applyTheme, savedAccent, savedTheme, THEME_KEY } from "../../design/theme";

const root = document.documentElement;
afterEach(() => { cleanup(); localStorage.clear(); root.removeAttribute("data-theme"); root.removeAttribute("data-accent"); });

it("offers five themes and four accents, Dark and Green by default", () => {
  render(<ThemeSection />);
  expect(screen.getAllByRole("radio").map(r => r.textContent)).toEqual(["Dark", "Light", "Dim", "High contrast", "System", "Green", "Blue", "Violet", "Amber"]);
  expect(screen.getByRole("radio", { name: "Dark" }).getAttribute("aria-checked")).toBe("true");
  expect(screen.getByRole("radio", { name: "Green" }).getAttribute("aria-checked")).toBe("true");
});

it.each(["light", "dim", "hc"])("sets data-theme=%s on the page and remembers it in this browser", id => {
  render(<ThemeSection />);
  fireEvent.click(screen.getByRole("radio", { name: { light: "Light", dim: "Dim", hc: "High contrast" }[id]! }));
  expect(root.getAttribute("data-theme")).toBe(id);
  expect(localStorage.getItem(THEME_KEY)).toBe(id);
  expect(savedTheme()).toBe(id);
  fireEvent.click(screen.getByRole("radio", { name: "Dark" }));
  expect(root.getAttribute("data-theme")).toBe("dark");
  expect(localStorage.getItem(THEME_KEY)).toBeNull();
});

it("sets and remembers the accent, and it works with every theme", () => {
  render(<ThemeSection />);
  fireEvent.click(screen.getByRole("radio", { name: "Violet" }));
  fireEvent.click(screen.getByRole("radio", { name: "Dim" }));
  expect(root.getAttribute("data-accent")).toBe("violet");
  expect(root.getAttribute("data-theme")).toBe("dim");
  expect(localStorage.getItem(ACCENT_KEY)).toBe("violet");
  expect(savedAccent()).toBe("violet");
  fireEvent.click(screen.getByRole("radio", { name: "Green" }));
  expect(localStorage.getItem(ACCENT_KEY)).toBeNull();
});

it("ignores a stored value it does not know", () => {
  localStorage.setItem(THEME_KEY, "neon"); localStorage.setItem(ACCENT_KEY, "pink");
  expect(savedTheme()).toBe("dark"); expect(savedAccent()).toBe("green");
});

it("System follows the device", () => {
  const was = window.matchMedia;
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof matchMedia;
  try { applyTheme("system"); expect(root.getAttribute("data-theme")).toBe("light"); } finally { window.matchMedia = was; }
});

it("arrow keys move the choice, and only the chosen radio is in the tab order", () => {
  render(<ThemeSection />);
  const dark = screen.getByRole("radio", { name: "Dark" });
  expect(dark.tabIndex).toBe(0);
  expect(screen.getByRole("radio", { name: "Light" }).tabIndex).toBe(-1);
  fireEvent.keyDown(dark, { key: "ArrowRight" });
  expect(screen.getByRole("radio", { name: "Light" }).getAttribute("aria-checked")).toBe("true");
  expect(root.getAttribute("data-theme")).toBe("light");
});
