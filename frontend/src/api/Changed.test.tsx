import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";
import { ChangedNotice } from "./Changed";
import { HttpError } from "./http";

afterEach(cleanup);

function Form() {
  const [error, setError] = useState<unknown>(new HttpError(409, "changed", "changed"));
  return (
    <form>
      <ChangedNotice error={error} onLoad={() => setError(null)} />
      <select aria-label="Type" disabled><option>email</option></select>
      <input aria-label="Name" />
    </form>
  );
}

describe("ChangedNotice, where the keyboard lands after Load", () => {
  it("skips a disabled field and lands on the first one that can be typed in", async () => {
    const user = userEvent.setup();
    render(<Form />);
    await user.click(screen.getByRole("button", { name: "Load the saved one" }));
    await user.click(await screen.findByRole("button", { name: "Load it" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Name")));
  });
});
