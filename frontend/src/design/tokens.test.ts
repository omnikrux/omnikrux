// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, it, expect } from "vitest";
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
