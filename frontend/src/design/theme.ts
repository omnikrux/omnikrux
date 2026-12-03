/** The Theme setting: Dark, Light or System, kept per browser. It sets data-theme="light" on <html> (dark has no attribute). */
export type ThemeChoice = "dark" | "light" | "system";
export const THEME_KEY = "omnikrux.theme";
const dark = () => typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)").matches : true;

export function savedTheme(): ThemeChoice {
  try { const v = localStorage.getItem(THEME_KEY); return v === "light" || v === "system" ? v : "dark"; } catch { return "dark"; }
}

export function applyTheme(choice: ThemeChoice = savedTheme()): void {
  const light = choice === "light" || (choice === "system" && !dark());
  if (light) document.documentElement.setAttribute("data-theme", "light"); else document.documentElement.removeAttribute("data-theme");
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", light ? "#f5f7fb" : "#0b0e17");
}

export function setTheme(choice: ThemeChoice): void {
  // shortcut: a browser that refuses storage keeps the choice until reload, when the unsaved setting returns to dark.
  try { if (choice === "dark") localStorage.removeItem(THEME_KEY); else localStorage.setItem(THEME_KEY, choice); } catch { /* not saved */ }
  applyTheme(choice);
}

/** Applies the saved choice now and follows the system while "System" is chosen. */
export function startTheme(): void {
  applyTheme();
  if (typeof matchMedia === "function") matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (savedTheme() === "system") applyTheme("system"); });
}
