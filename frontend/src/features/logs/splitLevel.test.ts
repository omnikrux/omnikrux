import { expect, it } from "vitest";
import { splitLevel } from "./LogPane";

it.each([
  ["2026-12-22 11:10:15 ERROR boom", "ERROR"],
  ["2026/12/22 11:10:15 [error] 1#1: boom", "error"],
  ["ts=2026-12-22T11:10:15Z caller=x level=error msg=boom", "error"],
  ["11:10:15.051 WARN slow", "WARN"],
  ["ERROR at the start", "ERROR"],
  ["[warn] careful", "warn"],
])("marks the level in %s", (line, word) => {
  expect(splitLevel(line)?.word).toBe(word);
});

it.each(["Found ERROR in the file", "the error was fixed", "Connection ERROR x", "a b c ERROR late"])("leaves %s plain", (line) => {
  expect(splitLevel(line)).toBeNull();
});
