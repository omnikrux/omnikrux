import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { Swap } from "./Swap";

afterEach(cleanup);

it("reads out only the shown face and keeps both in place", () => {
  render(<button><Swap face="on" faces={{ off: "Copy", on: "Copied" }} /></button>);
  expect(screen.getByRole("button", { name: "Copied" })).toBeTruthy();
  expect(screen.getByText("Copy").getAttribute("aria-hidden")).toBe("true");
});
