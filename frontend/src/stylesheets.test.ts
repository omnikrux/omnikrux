// @vitest-environment node
import { describe, expect, it } from "vitest";
import { cssOf } from "../vite.config";

const chunk = (imports: string[], css: string[] = []) => ({ type: "chunk", imports, viteMetadata: { importedCss: new Set(css) } });

describe("the stylesheets a chunk links for itself", () => {
  it("holds its own and those of every chunk it imports, once each, cycles included", () => {
    const bundle = {
      "dialog.js": chunk(["button.js", "react"], ["assets/dialog.css"]),
      "button.js": chunk(["dialog.js"], ["assets/button.css", "assets/dialog.css"]),
    };
    expect(cssOf(bundle, "dialog.js")).toEqual(["assets/dialog.css", "assets/button.css"]);
  });
});
