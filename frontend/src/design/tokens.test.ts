// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, it, expect } from "vitest";
import { ACCENTS, THEMES } from "./theme";
const css = readFileSync(new URL("./tokens.css", import.meta.url), "utf8");
const theme = readFileSync(new URL("./okx-theme.css", import.meta.url), "utf8");
describe("tokens", () => {
  // The old short names are aliases of the brand theme (the --okx- names are the source of truth).
  it.each([["--bg", "--okx-bg"], ["--surf", "--okx-surface-1"], ["--surf-2", "--okx-surface-2"], ["--surf-3", "--okx-surface-3"],
           ["--rule", "--okx-border"], ["--ink", "--okx-text"], ["--ink-2", "--okx-text-muted"], ["--ink-3", "--okx-text-faint"],
           ["--focus", "--okx-focus"], ["--ok", "--okx-success"], ["--warn", "--okx-warning"], ["--bad", "--okx-danger"]])(
    "%s is an alias of %s", (name, target) => expect(css).toMatch(new RegExp(String.raw`${name}:\s*var\(${target}\)`)));
  it.each([["--aks", "#2F8BFF"], ["--eks", "#FF9A1F"], ["--gke", "#2FBF71"], ["--oke", "#E2543E"],
           ["--kind", "#7DD3FC"], ["--onprem", "#A3A0B8"], ["--series-7", "#A858C8"], ["--series-8", "#E0F800"]])(
    "%s stays %s (provider and chart colours are data)", (name, hex) => expect(css).toMatch(new RegExp(String.raw`${name}:\s*${hex}`, "i")));
  it("the brand theme has the dark base and the light block", () => {
    expect(theme).toMatch(/--okx-bg:\s*#0b0e17/);
    expect(theme).toMatch(/--okx-danger:\s*#ff5f6d/);
    expect(theme).toMatch(/\[data-theme="light"\]/);
  });
});
const themes = readFileSync(new URL("./themes.css", import.meta.url), "utf8");
describe("themes", () => {
  it.each(["dark", "light", "dim", "hc"])("%s has a base block and an accent block for each accent", t => {
    expect(themes).toMatch(new RegExp(String.raw`\[data-theme="${t}"\]\s*{`));
    for (const a of ["green", "blue", "violet", "amber"]) expect(themes).toContain(`[data-theme="${t}"][data-accent="${a}"]`);
  });
});

const page = readFileSync(new URL("../../index.html", import.meta.url), "utf8");
const lum = (h: string) => { const c = [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255).map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
const ratio = (a: string, b: string) => { const [x, y] = [lum(a), lum(b)]; return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
describe("theme pieces stay in step", () => {
  it("the inline script in index.html knows every theme and accent that theme.ts does", () => {
    for (const id of [...THEMES, ...ACCENTS].filter(i => i !== "dark" && i !== "green")) expect(page).toContain(`"${id}"`);
  });
  it.each(THEMES.flatMap(t => ACCENTS.map(a => [t, a])))("%s with %s: text on the accent fill and accent text are readable", (t, a) => {
    const block = themes.match(new RegExp(String.raw`\[data-theme="${t}"\]\[data-accent="${a}"\]\s*{([^}]*)}`))![1];
    const v = (n: string) => block.match(new RegExp(String.raw`${n}:\s*(#[0-9a-f]{6})`))![1];
    const min = t === "hc" ? 7 : 4.5;
    expect(ratio(v("--okx-accent"), v("--okx-text-on-accent"))).toBeGreaterThanOrEqual(min);
    const surface = themes.match(new RegExp(String.raw`\[data-theme="${t}"\]\s*{[^}]*--okx-surface-1:\s*(#[0-9a-f]{6})`)) ?? themes.match(/:root, \[data-theme="dark"\] {[^}]*--okx-surface-1:\s*(#[0-9a-f]{6})/);
    expect(ratio(v("--okx-accent-text"), surface![1])).toBeGreaterThanOrEqual(min);
  });
});

// A primary button keeps readable text at rest and on hover, in every theme and accent (4.5 to 1).
const lum = (hex: string) => {
  const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(x => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
};
const ratio = (a: string, b: string) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
describe("primary button contrast", () => {
  const blocks = [...themes.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(m => ({ sel: m[1].trim(), body: m[2] }))
    .filter(b => /--okx-accent-hover/.test(b.body) && /--okx-text-on-accent/.test(b.body));
  it("finds the accent blocks", () => expect(blocks.length).toBeGreaterThanOrEqual(16));
  it.each(blocks.map(b => [b.sel, b.body]))("%s", (_sel, body) => {
    const v = (n: string) => new RegExp(`${n}:\\s*(#[0-9a-fA-F]{6})`).exec(body)![1];
    expect(ratio(v("--okx-text-on-accent"), v("--okx-accent"))).toBeGreaterThanOrEqual(4.5);
    expect(ratio(v("--okx-text-on-accent"), v("--okx-accent-hover"))).toBeGreaterThanOrEqual(4.5);
  });
});
