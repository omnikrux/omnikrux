import { describe, expect, it } from "vitest";
import { madeBy } from "./OwnerPicker";

describe("madeBy", () => {
  it("names the person and never an address, local or system", () => {
    expect(madeBy("ana@example.com")).toBe("ana");
    expect(madeBy("Ana Pop (password)")).toBe("Ana Pop");
    expect(madeBy("system")).toBe("OmniKrux itself");
    expect(madeBy(null)).toBe("OmniKrux itself");
  });
});
