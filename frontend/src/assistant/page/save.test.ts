import { expect, it } from "vitest";
import { entry } from "../chat";
import { asText } from "./save";

it("writes the title, the date and who said what, and leaves out lines that are not talk", () => {
  const log = [{ ...entry("user", "Why does it restart?") }, entry("tool", "Read Monitoring"), { ...entry("assistant", "It has no setting.") }, entry("applied", "Gave it an address")];
  const t = asText("Why it restarts", log, new Date("2026-12-24T10:00:00Z"));
  expect(t.startsWith("# Why it restarts\n\n")).toBe(true);
  expect(t).toContain("**You:**\n\nWhy does it restart?");
  expect(t).toContain("**OmniKrux assistant:**\n\nIt has no setting.");
  expect(t).toContain("*Applied: Gave it an address*");
  expect(t).not.toContain("Read Monitoring");
});
