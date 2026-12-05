/** The Theme and Accent settings, kept per browser. They set data-theme and data-accent on <html> (themes.css reads them).
 *  index.html repeats the read-and-apply below in a tiny inline script so the first paint is already right: keep the two in step. */
export const THEMES = ["dark", "light", "dim", "hc"] as const;
export const ACCENTS = ["green", "blue", "violet", "amber"] as const;
export type ThemeId = (typeof THEMES)[number];
export type ThemeChoice = ThemeId | "system";
export type AccentId = (typeof ACCENTS)[number];
export const THEME_KEY = "omnikrux.theme";
export const ACCENT_KEY = "omnikrux.accent";
/** The page background of each theme, for the browser's own chrome. */
const BG: Record<ThemeId, string> = { dark: "#0b0e17", light: "#f5f7fb", dim: "#1b2030", hc: "#000000" };
const dark = () => typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)").matches : true;

// What this page chose, for a browser that refuses storage: the other setting must not fall back to the default.
let chosenTheme: ThemeChoice | undefined, chosenAccent: AccentId | undefined;

export function savedTheme(): ThemeChoice {
  try { const v = localStorage.getItem(THEME_KEY); return (THEMES as readonly string[]).includes(v ?? "") || v === "system" ? (v as ThemeChoice) : "dark"; } catch { return chosenTheme ?? "dark"; }
}
export function savedAccent(): AccentId {
  try { const v = localStorage.getItem(ACCENT_KEY); return (ACCENTS as readonly string[]).includes(v ?? "") ? (v as AccentId) : "green"; } catch { return chosenAccent ?? "green"; }
}

export function applyTheme(choice: ThemeChoice = savedTheme(), accent: AccentId = savedAccent()): void {
  const id: ThemeId = choice === "system" ? (dark() ? "dark" : "light") : choice;
  const root = document.documentElement;
  root.setAttribute("data-theme", id);
  root.setAttribute("data-accent", accent);
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", BG[id]);
}

// shortcut: a browser that refuses storage keeps the choice until reload, when the unsaved setting returns to the default.
function save(key: string, value: string, fallback: string): void {
  try { if (value === fallback) localStorage.removeItem(key); else localStorage.setItem(key, value); } catch { /* not saved */ }
}
export function setTheme(choice: ThemeChoice): void { chosenTheme = choice; save(THEME_KEY, choice, "dark"); applyTheme(choice); }
export function setAccent(accent: AccentId): void { chosenAccent = accent; save(ACCENT_KEY, accent, "green"); applyTheme(savedTheme(), accent); }

/** Applies the saved choice now and follows the system while "System" is chosen. */
export function startTheme(): void {
  applyTheme();
  if (typeof matchMedia === "function") matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (savedTheme() === "system") applyTheme(); });
}
