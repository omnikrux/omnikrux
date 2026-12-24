// @vitest-environment node
import { describe, expect, it } from "vitest";

// One app's screens never import another app's. The shell (features/shell, settings, ...) loads them.
const APPS = ["monitoring", "infra", "email", "calendar", "compliance", "secops", "assistant", "agents"];
const KUBERNETES = /^features\/(actions|dock|home|inspector|kubernetes|logs|metrics|navigation|palette|portforward|tables|territories)\//;
// Components every app uses, kept beside the Kubernetes ones.
const SHARED = /^features\/(actions\/(ActionDialog|ReasonField|lazyCodeMirror|useActions)|dock\/ConfirmDialog|inspector\/CopyButton)/;

function owner(path: string): string | undefined {
  const [top, app] = path.split("/");
  if (top === "apps") return app === "kubernetes" ? "kubernetes" : APPS.find((a) => a === app);
  if (APPS.includes(top)) return top;
  return KUBERNETES.test(path) && !SHARED.test(path) ? "kubernetes" : undefined;
}

const sources = import.meta.glob<string>(["./**/*.{ts,tsx}", "!./**/*.test.*", "!./test/**"], {
  query: "?raw",
  import: "default",
  eager: true,
});

describe("apps on their own", () => {
  it("imports no other app", () => {
    const wrong: string[] = [];
    for (const [file, code] of Object.entries(sources)) {
      const from = owner(file.slice(2));
      if (!from) continue;
      for (const [, spec] of code.matchAll(/(?:from\s*|import\s*\(?\s*)["'](\.[^"']+)["']/g)) {
        const target = new URL(spec, `file:///src/${file.slice(2)}`).pathname.slice("/src/".length);
        const to = owner(target);
        if (to && to !== from) wrong.push(`${file} imports ${spec}`);
      }
    }
    expect(Object.keys(sources).length).toBeGreaterThan(100);
    expect(wrong).toEqual([]);
  });
});
