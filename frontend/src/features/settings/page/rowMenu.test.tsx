import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RowMenu } from "./RowMenu";

afterEach(cleanup);

it("a second press on the dots closes the row menu", async () => {
  const u = userEvent.setup(); render(<RowMenu name="Ann" items={[{ id: "r", label: "Remove", onSelect: () => {} }]} />);
  const dots = screen.getByRole("button", { name: "More for Ann" });
  await u.click(dots); expect(screen.getByRole("menu")).toBeTruthy();
  await u.click(dots); expect(screen.queryByRole("menu")).toBeNull();
});
