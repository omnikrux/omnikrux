import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ActionsMenu } from "./DashboardHeader";

afterEach(cleanup);
const actions = [{ label: "Edit", onSelect: () => {} }, { label: "Move", onSelect: undefined }, { label: "Delete", onSelect: undefined }];

it("a second press on the dots closes the menu", async () => {
  const u = userEvent.setup(); render(<ActionsMenu actions={actions} />);
  const dots = screen.getByRole("button", { name: "More actions" });
  await u.click(dots); expect(screen.getByRole("menu")).toBeTruthy();
  await u.click(dots); expect(screen.queryByRole("menu")).toBeNull();
});

it("every off item, the first too, is described by the reason", async () => {
  const u = userEvent.setup(); render(<ActionsMenu actions={actions} note="Needs the operator role" />);
  await u.click(screen.getByRole("button", { name: "More actions" }));
  for (const name of ["Move", "Delete"]) {
    const id = screen.getByRole("menuitem", { name }).getAttribute("aria-describedby");
    expect(document.getElementById(id!)?.textContent).toBe("Needs the operator role");
  }
});
