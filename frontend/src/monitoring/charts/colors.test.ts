import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { SERIES_COLORS, seriesColors, thresholdColor } from "./colors";

const s = (key: string, labels: Record<string, string>, queryRef = "A", projectName: string | null = null) => ({ key, labels, queryRef, projectName });

describe("series colours", () => {
  it("come from the Territories tokens, never the Good, Warning or Bad ones", () => {
    expect(SERIES_COLORS).toEqual(["--series-a", "--series-b", "--series-c", "--series-d", "--series-e", "--series-f", "--series-g", "--series-h"]);
    for (const status of ["--ok", "--warn", "--bad"]) expect(SERIES_COLORS).not.toContain(status);
    expect(new Set(SERIES_COLORS).size).toBe(SERIES_COLORS.length);
  });

  it("never repeat within a panel until all eight are used", () => {
    const five = Array.from({ length: 5 }, (_, i) => s(`k${i}`, { node: `n${i}` }));
    const colors = seriesColors(five);
    expect(new Set(colors.values()).size).toBe(5);
    // No series ever borrows the threshold colours.
    const eight = seriesColors(Array.from({ length: 8 }, (_, i) => s(`k${i}`, { node: `n${i}` })));
    for (const status of ["--ok", "--warn", "--bad"]) expect([...eight.values()]).not.toContain(status);
    const nine = seriesColors(Array.from({ length: 9 }, (_, i) => s(`k${i}`, { node: `n${i}` })));
    expect(new Set([...nine.values()].slice(0, 8)).size).toBe(8);
    expect([...nine.values()][8]).toBe(SERIES_COLORS[0]);
  });

  it("follow the panel's queries, then each one's labels, so the same series keep their colours", () => {
    const a = s("ka", { job: "api" });
    const b = s("kb", { job: "web" });
    const c = s("kc", { job: "api" }, "B");
    const first = seriesColors([a, b, c]);
    expect([first.get("ka"), first.get("kb"), first.get("kc")]).toEqual(["--series-a", "--series-b", "--series-c"]);
    // A refresh where the source listed them in another order: the same colours.
    expect(seriesColors([b, a, c])).toEqual(first);
    // Label order inside a series doesn't matter either.
    expect(seriesColors([s("kb", { job: "web" }), s("ka", { job: "api" }), c])).toEqual(first);
  });

  it("on a group, each project's series follow their project", () => {
    const colors = seriesColors([s("p1", { job: "api" }, "A", "Shop"), s("p2", { job: "api" }, "A", "Blog")]);
    expect(colors.get("p1")).toBe("--series-a");
    expect(colors.get("p2")).toBe("--series-b");
  });
});

describe("thresholdColor", () => {
  const th = [{ value: 70, color: "warn" as const }, { value: 90, color: "bad" as const }];
  it("takes the highest threshold at or below the value", () => {
    expect(thresholdColor(50, th)).toBeNull();
    expect(thresholdColor(70, th)).toBe("warn");
    expect(thresholdColor(89.9, th)).toBe("warn");
    expect(thresholdColor(90, th)).toBe("bad");
    expect(thresholdColor(5, [])).toBeNull();
  });
  it("does not depend on the order given", () => {
    expect(thresholdColor(95, [...th].reverse())).toBe("bad");
  });
});

// OKLab distance (x100) between two sRGB hex colours.
const lab = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
};
const delta = (a: string, b: string) => Math.hypot(...lab(a).map((v, i) => v - lab(b)[i])) * 100;

describe("the palette", () => {
  it("the first eight colours are told apart", () => {
    const css = readFileSync(resolve(process.cwd(), "src/design/tokens.css"), "utf8");
    // A token is a hex in tokens.css, or an alias of the brand theme (the first match there is the dark block).
    const theme = readFileSync(resolve(process.cwd(), "src/design/okx-theme.css"), "utf8");
    const resolveHex = (token: string): string => {
      const v = (new RegExp(`${token}:\\s*([^;]+);`).exec(css)?.[1] ?? new RegExp(`${token}:\\s*([^;]+);`).exec(theme)?.[1] ?? "").trim();
      const ref = /^var\((--[\w-]+)\)$/.exec(v);
      return ref ? resolveHex(ref[1]) : /^#[0-9A-Fa-f]{6}$/.test(v) ? v : "";
    };
    const hex = SERIES_COLORS.map(resolveHex);
    expect(hex.every(Boolean)).toBe(true);
    // The validator's floor: neighbours (the ones a legend puts side by side) 15 apart in OKLab x100,
    // and no two of the eight, neighbours or not, under 8.
    for (let i = 0; i < hex.length; i++) {
      if (i > 0) expect(delta(hex[i - 1], hex[i]), `${SERIES_COLORS[i - 1]} / ${SERIES_COLORS[i]}`).toBeGreaterThan(15);
      for (let j = i + 1; j < hex.length; j++) expect(delta(hex[i], hex[j]), `${SERIES_COLORS[i]} / ${SERIES_COLORS[j]}`).toBeGreaterThan(8);
    }
    // The provider colour Kubernetes badges use is untouched.
    expect(css).toMatch(/--onprem:\s*#A3A0B8/i);
  });
});

// The palette rule, measured per theme with CIEDE2000: neighbours in order at least 25 apart, any two
// at least 15, none within 15 of ok, warn or bad, and 3:1 against the chart background.
const rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
const lin = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const toXyz = (h: string) => {
  const [r, g, b] = rgb(h).map(lin);
  return [0.4124564 * r + 0.3575761 * g + 0.1804375 * b, 0.2126729 * r + 0.7151522 * g + 0.0721750 * b, 0.0193339 * r + 0.119192 * g + 0.9503041 * b];
};
const toLab = (h: string) => {
  const [x, y, z] = toXyz(h);
  const f = (t: number) => (t > 216 / 24389 ? Math.cbrt(t) : ((24389 / 27) * t + 16) / 116);
  const [fx, fy, fz] = [f(x / 0.95047), f(y), f(z / 1.08883)];
  return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
};
function deltaE2000(a: string, b: string): number {
  const [L1, a1, b1] = toLab(a);
  const [L2, a2, b2] = toLab(b);
  const rad = Math.PI / 180;
  const Cb = (Math.hypot(a1, b1) + Math.hypot(a2, b2)) / 2;
  const G = 0.5 * (1 - Math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7)));
  const a1p = (1 + G) * a1;
  const a2p = (1 + G) * a2;
  const C1 = Math.hypot(a1p, b1);
  const C2 = Math.hypot(a2p, b2);
  const hue = (y: number, x: number) => (y === 0 && x === 0 ? 0 : ((Math.atan2(y, x) / rad) + 360) % 360);
  const h1 = hue(b1, a1p);
  const h2 = hue(b2, a2p);
  let dh = 0;
  if (C1 * C2 !== 0) { dh = h2 - h1; if (dh > 180) dh -= 360; else if (dh < -180) dh += 360; }
  const dL = L2 - L1;
  const dC = C2 - C1;
  const dH = 2 * Math.sqrt(C1 * C2) * Math.sin((dh * rad) / 2);
  const Lb = (L1 + L2) / 2;
  const Cp = (C1 + C2) / 2;
  let hb = h1 + h2;
  if (C1 * C2 !== 0) hb = Math.abs(h1 - h2) <= 180 ? (h1 + h2) / 2 : h1 + h2 < 360 ? (h1 + h2 + 360) / 2 : (h1 + h2 - 360) / 2;
  const T = 1 - 0.17 * Math.cos((hb - 30) * rad) + 0.24 * Math.cos(2 * hb * rad) + 0.32 * Math.cos((3 * hb + 6) * rad) - 0.2 * Math.cos((4 * hb - 63) * rad);
  const Rc = 2 * Math.sqrt(Cp ** 7 / (Cp ** 7 + 25 ** 7));
  const Sl = 1 + (0.015 * (Lb - 50) ** 2) / Math.sqrt(20 + (Lb - 50) ** 2);
  const Sc = 1 + 0.045 * Cp;
  const Sh = 1 + 0.015 * Cp * T;
  const Rt = -Math.sin(2 * 30 * Math.exp(-(((hb - 275) / 25) ** 2)) * rad) * Rc;
  return Math.sqrt((dL / Sl) ** 2 + (dC / Sc) ** 2 + (dH / Sh) ** 2 + Rt * (dC / Sc) * (dH / Sh));
}
const contrastOf = (a: string, b: string) => {
  const [x, y] = [toXyz(a)[1], toXyz(b)[1]];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
};

describe("series palette per theme", () => {
  const tokens = readFileSync(resolve(process.cwd(), "src/design/tokens.css"), "utf8");
  const themes = readFileSync(resolve(process.cwd(), "src/design/themes.css"), "utf8");
  const block = (css: string, open: RegExp) => { const m = open.exec(css); return m ? css.slice(m.index, css.indexOf("}", m.index)) : ""; };
  const pick = (css: string, name: string) => /#[0-9a-fA-F]{6}/.exec(new RegExp(name + ":\\s*(#[0-9a-fA-F]{6})").exec(css)?.[0] ?? "")?.[0] ?? "";
  it.each(["dark", "dim", "hc", "light"])("%s: far apart, clear of ok, warn and bad, readable", (theme) => {
    const own = block(themes, new RegExp("\\[data-theme=\"" + theme + "\"\\]\\s*{"));
    const bg = pick(own, "--okx-surface-1");
    const status = ["--okx-success", "--okx-warning", "--okx-danger"].map((n) => pick(own, n));
    const base = block(tokens, /:root\s*{/);
    const light = block(tokens, /\[data-theme="light"\]\s*{/);
    const hex = SERIES_COLORS.map((c) => (theme === "light" ? pick(light, c) : "") || pick(base, c));
    expect([bg, ...status, ...hex].every(Boolean)).toBe(true);
    for (let i = 0; i < hex.length; i++) {
      if (i > 0) expect(deltaE2000(hex[i - 1], hex[i]), `${theme} ${i - 1}/${i}`).toBeGreaterThanOrEqual(25);
      for (let j = i + 1; j < hex.length; j++) expect(deltaE2000(hex[i], hex[j]), `${theme} ${i}/${j}`).toBeGreaterThanOrEqual(15);
      for (const s of status) expect(deltaE2000(hex[i], s), `${theme} ${i} / status`).toBeGreaterThanOrEqual(15);
      expect(contrastOf(hex[i], bg), `${theme} ${i} on the chart`).toBeGreaterThanOrEqual(3);
    }
  });
});
