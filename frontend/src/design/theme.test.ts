import { afterEach, expect, it, vi } from "vitest";
import { savedTheme, setAccent, setTheme } from "./theme";

afterEach(() => vi.restoreAllMocks());

it("an accent change keeps the theme this page chose when storage is blocked", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  setTheme("light");
  setAccent("blue");
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  expect(document.documentElement.getAttribute("data-accent")).toBe("blue");
  expect(savedTheme()).toBe("light");
});
